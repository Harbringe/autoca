"""The working a GSTR-3B return is filled from, for one month.

What the invoices give: outward taxable supplies (3.1(a), sales and credit notes that carry tax), reverse-charge inward supplies
(3.1(d)), input tax credit (4(A)(5), 4(A)(3)) and the tax liability; and, for sales a person has said are such, zero-rated, nil-rated or
exempt, and non-GST supplies (3.1(b), (c), (e)) and sales through e-commerce operators (3.1.1). What no invoice holds is entered per month
on the client (``read_entries``) and added: more of 3.1(b), (c), (e) and 5, credit reversed (4(B)), interest and late fee (5.1), and an
opening credit where the month's carried-forward credit is to be put right.

Credit carries forward from April of the year, month by month. Within a month it is applied as the law orders (``gst_credit``): all
the IGST credit first, then CGST and SGST credit. Reverse-charge tax, tax owed as an e-commerce operator, interest and late fee are paid in cash, never from credit. It writes nothing.
"""

from __future__ import annotations

import datetime
import re

from ledger import gst_credit
from ledger import gst_supply_types as supply
from ledger.gst_scope import Scope, scope_for
from ledger.gst_supply import places_of_supply
from ledger.models import Bill, BillKind

HEADS = ("igst", "cgst", "sgst", "cess")
_AMOUNTS = (
    "zero_rated_paise", "exempt_paise", "non_gst_paise", "inward_exempt_paise", "late_fee_paise",
    *(f"{kind}_{h}_paise" for kind in ("itc_reversed", "interest", "opening_credit") for h in HEADS),
)
MONTH = re.compile(r"^\d{4}-(0[1-9]|1[0-2])$")


def _amount(value) -> int:
    if value is None or isinstance(value, bool):
        return 0
    try:
        return max(int(value), 0)
    except (TypeError, ValueError):
        return 0


def read_entries(client, month: str, scope: Scope | None = None) -> dict:
    """The month's entered figures, always in full shape; ``opening_credit_*`` is None where nothing was entered."""
    saved = client.gst_return_entries if isinstance(client.gst_return_entries, dict) else {}
    keys = (scope or scope_for(client)).entry_keys(month)
    stored = next((saved[k] for k in keys if k in saved), None)
    stored = stored if isinstance(stored, dict) else {}
    out = {key: _amount(stored.get(key)) for key in _AMOUNTS if not key.startswith("opening_credit")}
    for h in HEADS:
        key = f"opening_credit_{h}_paise"
        out[key] = _amount(stored[key]) if stored.get(key) is not None else None
    return out


def normalise_entries(body: dict) -> dict:
    out = {key: _amount(body.get(key)) for key in _AMOUNTS if not key.startswith("opening_credit")}
    for h in HEADS:
        key = f"opening_credit_{h}_paise"
        if body.get(key) is not None:
            out[key] = _amount(body.get(key))
    return out


def _zero() -> dict:
    return {"taxable_paise": 0, **{f"{h}_paise": 0 for h in HEADS}}


def _add(row: dict, bill: Bill, factor: int) -> None:
    row["taxable_paise"] += factor * bill.taxable_paise
    for head in HEADS:
        row[f"{head}_paise"] += factor * getattr(bill, f"{head}_paise")


def _bounds(month: str) -> tuple[datetime.date, datetime.date]:
    year, mon = (int(part) for part in month.split("-"))
    start = datetime.date(year, mon, 1)
    return start, (start.replace(day=28) + datetime.timedelta(days=4)).replace(day=1) - datetime.timedelta(days=1)


def _figures(client, month: str, scope: Scope) -> dict:
    """The invoices' figures for one month, before any credit is applied."""
    start, end = _bounds(month)
    in_month = Bill.objects.filter(
        firm_id=client.firm_id, client=client, bill_date__range=(start, end),
        kind__in=(BillKind.SALES, BillKind.CREDIT_NOTE, BillKind.PURCHASE, BillKind.DEBIT_NOTE),
    )
    bills = list(scope.bills(in_month).select_related("party"))
    said = supply.details_for(client, [b for b in bills if b.kind in (BillKind.SALES, BillKind.CREDIT_NOTE)])
    outward, reverse, itc, itc_reverse = _zero(), _zero(), _zero(), _zero()
    other = {name: _zero() for name in (supply.ZERO_RATED, supply.NIL_EXEMPT, supply.NON_GST, supply.REVERSE, supply.BY_OPERATOR, supply.AS_OPERATOR)}
    untaxed, inter = 0, []
    counts = {"sales": 0, "purchases": 0, "reverse_charge": 0}
    for bill in bills:
        if bill.kind in (BillKind.SALES, BillKind.CREDIT_NOTE):
            factor = 1 if bill.kind == BillKind.SALES else -1
            row = supply.row_of(bill, said.get(bill.pk))
            if row == supply.UNTOLD:
                untaxed += factor * bill.taxable_paise
            else:
                _add(outward if row == supply.TAXED else other[row], bill, factor)
            if row == supply.TAXED and bill.igst_paise and not bill.party.gstin:
                inter.append((factor, bill))
            counts["sales"] += 1
        elif bill.rcm:
            factor = 1 if bill.kind == BillKind.PURCHASE else -1
            _add(reverse, bill, factor)
            _add(itc_reverse, bill, factor)
            counts["reverse_charge"] += 1
        else:
            _add(itc, bill, 1 if bill.kind == BillKind.PURCHASE else -1)
            counts["purchases"] += 1
    # A sale booked with no invoice behind it (a day's or a month's cash sales, as Tally keeps them) is still an outward supply: it is
    # read from its own lines, the sales ledgers giving the value and the GST ledgers the tax, so the return holds what the books hold.
    counts["sales_without_invoice"] = 0
    # An entry with no invoice names no GSTIN: with several registrations it is counted as unassigned, not guessed.
    without = list(_sales_without_invoice(client, start, end))
    unassigned = scope.unassigned_bills(in_month) + (0 if scope.sole else len(without))
    for factor, value, tax in without if scope.sole else ():
        row = outward if any(tax.values()) else None
        if row is None:
            untaxed += factor * value
        else:
            row["taxable_paise"] += factor * value
            for head in HEADS:
                row[f"{head}_paise"] += factor * tax[head]
        counts["sales_without_invoice"] += 1
    # Table 3.2: the inter-state part of 3.1(a) sold to unregistered buyers, by state.
    places = places_of_supply(client, [b for _, b in inter], scope.registration.state_code if scope.registration else "") if inter else {}
    to_unregistered: dict[str, dict] = {}
    for factor, bill in inter:
        _add(to_unregistered.setdefault(places[bill.pk], _zero()), bill, factor)
    return {
        "outward": outward, **other, "to_unregistered": to_unregistered, "reverse": reverse, "itc": itc, "itc_reverse": itc_reverse, "untaxed": untaxed,
        "counts": counts, "unassigned": unassigned,
    }


_HEAD_IN_NAME = (("igst", re.compile(r"\bigst\b", re.I)), ("cgst", re.compile(r"\bcgst\b", re.I)), ("sgst", re.compile(r"\b(sgst|utgst)\b", re.I)), ("cess", re.compile(r"\bcess\b", re.I)))


def _sales_without_invoice(client, start: datetime.date, end: datetime.date):
    """``(factor, taxable paise, {head: tax paise})`` for each sales voucher and credit note in the period that has no invoice (bill)."""
    from classify.models import LedgerGroup
    from ledger.models import JournalEntry, VoucherType

    entries = (
        JournalEntry.objects.filter(
            firm_id=client.firm_id, client=client, entry_date__range=(start, end),
            voucher_type__in=(VoucherType.SALES, VoucherType.CREDIT_NOTE), bill__isnull=True,
        )
        .prefetch_related("lines__ledger_account")
    )
    for entry in entries:
        factor = 1 if entry.voucher_type == VoucherType.SALES else -1
        value, tax = 0, dict.fromkeys(HEADS, 0)
        for line in entry.lines.all():
            ledger = line.ledger_account
            # A sale credits its sales and tax ledgers; a credit note debits them. Either way, read in the voucher's own direction.
            amount = -line.signed_paise * factor
            if ledger.group == LedgerGroup.SALES:
                value += amount
            elif ledger.group == LedgerGroup.DUTIES_AND_TAXES:
                head = next((h for h, pattern in _HEAD_IN_NAME if pattern.search(ledger.name)), None)
                if head:
                    tax[head] += amount
        if value or any(tax.values()):
            yield factor, value, tax


def _apply_credit(liability: dict, credit: dict) -> tuple[dict, dict, dict]:
    """``(paid by credit, still to pay, credit left)`` per head, in the order section 49A sets (``gst_credit``)."""
    paid, owed, left = dict.fromkeys(HEADS, 0), dict(liability), dict(credit)
    for (head, source), amount in gst_credit.use(liability, credit).items():
        paid[head] += amount
        owed[head] -= amount
        left[source] -= amount
    return paid, owed, left


def _less_earlier(amounts: dict, carried: dict) -> tuple[dict, dict, dict]:
    """``(to pay, taken from what earlier months came below nothing by, still below)`` per head. It never crosses heads and is not credit."""
    used = {h: min(carried[h], max(amounts[h], 0)) for h in HEADS}
    return {h: max(amounts[h], 0) - used[h] for h in HEADS}, used, {h: carried[h] - used[h] + max(-amounts[h], 0) for h in HEADS}


def _month_result(client, month: str, carry_in: dict, scope: Scope, below: dict, *, live: bool = False) -> dict:
    """``live`` for the month asked about: what its GSTR-1 would amend now counts. For the months before it, what was filed counts."""
    from gst import gstr1_return

    f = _figures(client, month, scope)
    # Tax on advances, and what the month's GSTR-1 amends of earlier months, are in this month's 3.1.
    changes = [("outward", _advances(scope, month))]
    changes += [({"a": "outward", "b": supply.ZERO_RATED}[row], amounts) for row, amounts in gstr1_return.effect_on_3b(scope.registration, month, live=live).items()]
    f["adjustments"] = _zero()
    for row, amounts in changes:
        for key, amount in amounts.items():
            f[row][key] += amount
            f["adjustments"][key] += amount
    e = read_entries(client, month, scope)
    opening = {h: (e[f"opening_credit_{h}_paise"] if e[f"opening_credit_{h}_paise"] is not None else carry_in[h]) for h in HEADS}
    credit = {h: opening[h] + f["itc"][f"{h}_paise"] + f["itc_reverse"][f"{h}_paise"] - e[f"itc_reversed_{h}_paise"] for h in HEADS}
    # A reversal can exceed what there is: the shortfall is not negative credit, it is tax to pay.
    short = {h: max(-credit[h], 0) for h in HEADS}
    credit = {h: max(credit[h], 0) for h in HEADS}
    liability, used, still = _less_earlier({h: f["outward"][f"{h}_paise"] + f[supply.ZERO_RATED][f"{h}_paise"] for h in HEADS}, below["outward"])
    paid, left_to_pay, credit_left = _apply_credit(liability, credit)
    # Reverse charge and an operator's tax share a balance of their own on the portal.
    in_cash, used_reverse, still_reverse = _less_earlier({h: f["reverse"][f"{h}_paise"] + f[supply.AS_OPERATOR][f"{h}_paise"] for h in HEADS}, below["reverse"])
    cash = {h: left_to_pay[h] + in_cash[h] + short[h] + e[f"interest_{h}_paise"] for h in HEADS}
    return {
        "figures": f, "entries": e, "opening_credit": opening, "credit_available": credit,
        "liability": liability, "paid_by_credit": paid, "paid_in_cash": cash, "carry_forward": credit_left,
        "below_used": {h: used[h] + used_reverse[h] for h in HEADS}, "below": {"outward": still, "reverse": still_reverse},
    }


def _advances(scope: Scope, month: str) -> dict:
    from ledger import gst_advances

    return gst_advances.effect(scope.registration, month) if scope.registration else {}


def build(client, month: str, registration_id: str | None = None, *, live: bool = True) -> dict:
    """``month`` is ``YYYY-MM``. Credit is carried from April of that year, for one GSTIN. ``live``: see ``_month_result``."""
    scope = scope_for(client, registration_id)
    year, mon = (int(part) for part in month.split("-"))
    fy_start = year if mon >= 4 else year - 1
    carry = dict.fromkeys(HEADS, 0)
    below = {"outward": dict(carry), "reverse": dict(carry)}
    result = None
    for m in (4, 5, 6, 7, 8, 9, 10, 11, 12, 1, 2, 3):
        label = f"{fy_start if m >= 4 else fy_start + 1}-{m:02d}"
        result = _month_result(client, label, carry, scope, below, live=live and label == month)
        carry, below = result["carry_forward"], result["below"]
        if label == month:
            break
    assert result is not None
    f, e = result["figures"], result["entries"]
    untaxed_entered = e["zero_rated_paise"] + e["exempt_paise"] + e["non_gst_paise"]
    return {
        "month": month,
        "outward_taxable": f["outward"],
        "zero_rated_paise": e["zero_rated_paise"] + f[supply.ZERO_RATED]["taxable_paise"],
        "zero_rated_tax": {f"{h}_paise": f[supply.ZERO_RATED][f"{h}_paise"] for h in HEADS},
        "exempt_nil_paise": e["exempt_paise"] + f[supply.NIL_EXEMPT]["taxable_paise"],
        "non_gst_outward_paise": e["non_gst_paise"] + f[supply.NON_GST]["taxable_paise"],
        "adjustments": f["adjustments"],
        "buyer_pays_paise": f[supply.REVERSE]["taxable_paise"],
        "as_operator": f[supply.AS_OPERATOR],
        "by_operator_paise": f[supply.BY_OPERATOR]["taxable_paise"],
        "to_unregistered": [{"pos": pos, **row} for pos, row in sorted(f["to_unregistered"].items())],
        "inward_reverse_charge": f["reverse"],
        "inward_exempt_paise": e["inward_exempt_paise"],
        "itc_all_other": f["itc"],
        "itc_reverse_charge": f["itc_reverse"],
        "itc_reversed": {f"{h}_paise": e[f"itc_reversed_{h}_paise"] for h in HEADS},
        "opening_credit": {f"{h}_paise": result["opening_credit"][h] for h in HEADS},
        "liability": {f"{h}_paise": result["liability"][h] for h in HEADS},
        "paid_by_credit": {f"{h}_paise": result["paid_by_credit"][h] for h in HEADS},
        "paid_in_cash": {f"{h}_paise": result["paid_in_cash"][h] for h in HEADS},
        "interest": {f"{h}_paise": e[f"interest_{h}_paise"] for h in HEADS},
        "late_fee_paise": e["late_fee_paise"],
        "carry_forward": {f"{h}_paise": result["carry_forward"][h] for h in HEADS},
        "negative_used": {f"{h}_paise": result["below_used"][h] for h in HEADS},
        "negative_carried": {f"{h}_paise": sum(kind[h] for kind in result["below"].values()) for h in HEADS},
        "untaxed_sales_paise": f["untaxed"],
        "untaxed_unexplained_paise": max(f["untaxed"] - untaxed_entered, 0),
        "counts": f["counts"],
        "entries": e,
        "unassigned": f["unassigned"],
        **scope.as_dict(),
    }
