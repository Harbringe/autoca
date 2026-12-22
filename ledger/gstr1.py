"""The working a GSTR-1 return is filled from, for one month, taken from the booked sales invoices and credit notes.

For a GSTIN that files by the quarter (QRMP), the quarter's last month holds the whole quarter, as its return does.

Tables: 4 (B2B, to registered parties, with reverse charge, SEZ and deemed exports marked), 5 (B2C large: unregistered, inter-state,
invoice over the limit), 6A (exports), 7 (B2C other, by rate and inter/intra-state), 8 (nil-rated, exempt and non-GST), 9B (credit and
debit notes, registered and unregistered), 12 (HSN summary, from the item lines of the invoices that have them), 13 (documents issued),
14 (sales through e-commerce operators) and 15 (sales on which the client, as the operator, pays the tax).

Which table a sale is in follows from what a person said it is (``ledger.gst_supply_types``); a sale with tax that nobody said anything
about is an ordinary one. An invoice with goods at several rates is split by its item lines, when they add up to what was booked. The
HSN summary covers only invoices with item lines. It writes nothing.
"""

from __future__ import annotations

import re
from collections import defaultdict

from gst.models import QUARTER_END_MONTHS, FilingFrequency, add_months
from ledger import gst_supply_types as supply
from ledger import gstr1_checks, gstr3b
from ledger.gst_scope import scope_for
from ledger.gst_states import STATES
from ledger.gst_supply import conflict, places_of_supply
from ledger.gst_uqc import uqc
from ledger.models import Bill, BillKind, ECommerceRole, SupplyType

HEADS = ("igst", "cgst", "sgst", "cess")
RUPEE = 100


def b2cl_limit_paise(month: str) -> int:
    """The invoice value above which an inter-state sale to an unregistered buyer is reported invoice by invoice: it fell from
    2.5 lakh to 1 lakh for periods from August 2024 (notification 12/2024-Central Tax)."""
    return (1_00_000 if month >= "2024-08" else 2_50_000) * 100


def _rate(bill: Bill) -> str:
    return _rate_of(bill.taxable_paise, bill.igst_paise + bill.cgst_paise + bill.sgst_paise)


def _rate_of(taxable_paise: int, tax_paise: int) -> str:
    """The GST rate, as a plain number of percent: the slab the tax fits to within a rupee of rounding, else what it works out to."""
    if not taxable_paise:
        return "0"
    pct = tax_paise * 100 / taxable_paise
    near = min(gstr1_checks.SLABS, key=lambda slab: abs(slab - pct))
    pct = near if abs(taxable_paise * near / 100 - tax_paise) <= 100 else round(pct, 2)
    return f"{pct:g}"


def _shared(total: int, weights: list[int]) -> list[int]:
    """``total`` split in proportion, the last taking what rounding leaves."""
    whole = sum(weights) or 1
    out = [round(total * w / whole) for w in weights[:-1]]
    return [*out, total - sum(out)]


def _line_rate(line: dict) -> str:
    return f"{float(line['gst_rate']):g}" if line.get("gst_rate") is not None else ""


def _lines_agree(bill: Bill, lines: list[dict]) -> bool:
    """Whether the item lines' own rates explain the value and the tax booked, to within rounding."""
    if not lines or not all(_line_rate(line) for line in lines):
        return False
    value = sum(line["amount_paise"] for line in lines)
    tax = sum(line["amount_paise"] * float(line["gst_rate"]) / 100 for line in lines)
    booked = bill.igst_paise + bill.cgst_paise + bill.sgst_paise
    return abs(value - bill.taxable_paise) <= RUPEE and abs(tax - booked) <= RUPEE * 2


def _parts(bill: Bill, lines: list[dict]) -> list[dict]:
    """The bill by rate: one part, or one for each rate on its item lines when those explain what was booked."""
    heads = {f"{h}_paise": getattr(bill, f"{h}_paise") for h in HEADS}
    by_rate: dict[str, int] = defaultdict(int)
    for line in lines:
        by_rate[_line_rate(line)] += line["amount_paise"]
    if len(by_rate) < 2 or not _lines_agree(bill, lines):
        return [{"rate": _rate(bill), "taxable_paise": bill.taxable_paise, **heads}]
    rates = sorted(by_rate, key=float)
    values = _shared(bill.taxable_paise, [by_rate[r] for r in rates])
    taxes = {
        key: _shared(amount, values if key == "cess_paise" else [round(v * float(r)) for v, r in zip(values, rates, strict=True)])
        for key, amount in heads.items()
    }
    return [{"rate": r, "taxable_paise": values[i], **{key: split[i] for key, split in taxes.items()}} for i, r in enumerate(rates)]


def _row(bill: Bill, parts: list[dict], factor: int = 1) -> dict:
    return {
        "number": bill.reference, "date": bill.bill_date.isoformat(), "party": bill.party.canonical_name, "gstin": bill.party.gstin,
        "value_paise": factor * bill.total_paise, "taxable_paise": factor * bill.taxable_paise,
        "rate": " + ".join(p["rate"] for p in parts), "parts": [{k: (v if k == "rate" else factor * v) for k, v in p.items()} for p in parts],
        **{f"{h}_paise": factor * getattr(bill, f"{h}_paise") for h in HEADS},
    }


def _sum(rows: list[dict]) -> dict:
    return {key: sum(r[key] for r in rows) for key in ("value_paise", "taxable_paise", *(f"{h}_paise" for h in HEADS))}


def _item_lines(client, bills: list[Bill]) -> dict:
    """``{bill id: its item lines that carry a value}``."""
    from ledger.bill_records import lines_for

    return {pk: kept for pk, lines in lines_for(client, bills).items() if (kept := [line for line in lines if line.get("amount_paise")])}


def _hsn(bills: list[Bill], lines_by_bill: dict) -> tuple[list[dict], int]:
    from ledger.inventory import parse_quantity

    by_hsn: dict[tuple[str, str, str], dict] = defaultdict(lambda: {"quantity": 0, "taxable_paise": 0, **{f"{h}_paise": 0 for h in HEADS}})
    without = 0
    for bill in bills:
        lines = lines_by_bill.get(bill.pk, [])
        if not lines or not sum(line["amount_paise"] for line in lines):
            without += 1
            continue
        factor = 1 if bill.kind in (BillKind.SALES, BillKind.PURCHASE) else -1
        own_rates = _lines_agree(bill, lines)
        values = _shared(bill.taxable_paise, [line["amount_paise"] for line in lines])
        weights = [round(v * float(line["gst_rate"])) for v, line in zip(values, lines, strict=True)] if own_rates else values
        taxes = {h: _shared(getattr(bill, f"{h}_paise"), values if h == "cess" else weights) for h in HEADS}
        for i, line in enumerate(lines):
            hsn = str(line.get("hsn_sac") or "").strip() or "—"
            unit = uqc(str(line.get("unit") or ""), hsn)
            row = by_hsn[(hsn, unit, _line_rate(line) if own_rates else _rate(bill))]
            # A service has no quantity on the portal.
            row["quantity"] += 0 if unit == "NA" else factor * float(parse_quantity(line.get("quantity")) or 0)
            row["taxable_paise"] += factor * values[i]
            for h in HEADS:
                row[f"{h}_paise"] += factor * taxes[h][i]
    out = [{"hsn": hsn, "unit": unit, "rate": rate, **{k: (round(v, 3) if k == "quantity" else v) for k, v in row.items()}} for (hsn, unit, rate), row in sorted(by_hsn.items())]
    return out, without


def _documents(bills: list[Bill], note: str, label: str, notes: dict) -> list[dict]:
    """The numbers used, a row for each series ("A-1" to "A-9" and "B-1" to "B-4" are two), in number order."""
    series: dict[str, list[tuple[int, str]]] = defaultdict(list)
    for bill in bills:
        if notes[bill.pk] == note:
            prefix, number = re.match(r"^(.*?)(\d*)$", bill.reference, re.S).groups()
            series[prefix].append((int(number or 0), bill.reference))
    return [
        {"label": label, "note": note, "from": min(used)[1], "to": max(used)[1], "count": len(used)} for _, used in sorted(series.items())
    ]


def _buyer_rate(said) -> str:
    return f"{said.buyer_rate.normalize():f}" if said and said.buyer_rate is not None else ""


def _nil_table(rows: list[dict], seller_state: str) -> list[dict]:
    """Table 8: by who bought and where. A sale to an unregistered buyer whose state nobody recorded is in the seller's own state, as the
    law places it when no address is taken (IGST Act, section 10(1)(ca))."""
    out: dict[tuple[bool, bool], dict] = defaultdict(lambda: {"nil_paise": 0, "exempt_paise": 0, "non_gst_paise": 0})
    column = {SupplyType.NIL_RATED: "nil_paise", SupplyType.EXEMPT: "exempt_paise", SupplyType.NON_GST: "non_gst_paise"}
    for row in rows:
        inter = bool(row["pos"]) and bool(seller_state) and row["pos"] != seller_state
        out[(inter, bool(row["gstin"]))][column[row["supply_type"]]] += row["taxable_paise"]
    return [{"inter": inter, "registered": registered, **amounts} for (inter, registered), amounts in sorted(out.items(), reverse=True)]


def covers(scope, month: str) -> list[str]:
    """The months the return made in ``month`` holds: that one, or the whole quarter in the last month of a quarterly filer's."""
    reg, (start, _) = scope.registration, gstr3b._bounds(month)
    if reg and reg.filing_frequency == FilingFrequency.QUARTERLY and start.month in QUARTER_END_MONTHS:
        return [f"{add_months(start, back):%Y-%m}" for back in (-2, -1, 0)]
    return [month]


def _through_operators(bills: list[Bill], said: dict, role: str) -> list[dict]:
    """Table 14: net of returns, what was sold through each operator."""
    by_operator: dict[str, dict] = defaultdict(lambda: {"taxable_paise": 0, **{f"{h}_paise": 0 for h in HEADS}})
    for bill in bills:
        if (d := said.get(bill.pk)) and d.ecommerce == role:
            factor = -1 if bill.kind == BillKind.CREDIT_NOTE else 1
            for key in ("taxable_paise", *(f"{h}_paise" for h in HEADS)):
                by_operator[d.ecommerce_gstin][key] += factor * getattr(bill, key)
    return [{"gstin": gstin, **row} for gstin, row in sorted(by_operator.items())]


def build(client, month: str, registration_id: str | None = None) -> dict:
    scope = scope_for(client, registration_id)
    months = covers(scope, month)
    start, end = gstr3b._bounds(months[0])[0], gstr3b._bounds(month)[1]
    in_month = Bill.objects.filter(
        firm_id=client.firm_id, client=client, bill_date__range=(start, end), kind__in=(BillKind.SALES, BillKind.CREDIT_NOTE),
    )
    bills = list(scope.bills(in_month).select_related("party").order_by("bill_date", "reference"))
    b2b, b2cl, b2cs_parts, cdn_reg, cdn_unreg, untaxed, exports, nil, as_operator = [], [], [], [], [], [], [], [], []
    limit = b2cl_limit_paise(month)
    seller_state = scope.registration.state_code if scope.registration else ""
    places = places_of_supply(client, bills, seller_state)
    needed, conflicts, to_set = [], [], []

    said = supply.details_for(client, bills)
    notes = {bill.pk: supply.note_of(bill, said.get(bill.pk)) for bill in bills}
    rows = {bill.pk: supply.row_of(bill, said.get(bill.pk)) for bill in bills}
    problems = [words for bill in bills if bill.pk in said and (words := supply.problem(bill, said[bill.pk]))]
    # The return lists the tax the buyer pays on a reverse-charge sale; the books hold none.
    bills = [supply.with_buyers_tax(b, said[b.pk], places[b.pk], seller_state) if rows[b.pk] == supply.REVERSE else b for b in bills]
    lines = _item_lines(client, bills)
    parts = {bill.pk: _parts(bill, lines.get(bill.pk, [])) for bill in bills}

    def placed(bill: Bill, factor: int = 1) -> dict:
        d = said.get(bill.pk)
        return {
            **_row(bill, parts[bill.pk], factor), "bill": str(bill.pk), "pos": places[bill.pk], "note": notes[bill.pk],
            "supply_type": d.supply_type if d else "", "reverse": rows[bill.pk] == supply.REVERSE,
            "shipping_bill_no": d.shipping_bill_no if d else "", "port_code": d.port_code if d else "",
            "shipping_bill_date": d.shipping_bill_date.isoformat() if d and d.shipping_bill_date else "",
            "ecommerce": d.ecommerce if d else "", "ecommerce_gstin": d.ecommerce_gstin if d else "",
        }

    for bill in bills:
        registered, row = bool(bill.party.gstin), rows[bill.pk]
        kind = said[bill.pk].supply_type if bill.pk in said else ""
        factor = -1 if bill.kind == BillKind.CREDIT_NOTE else 1
        if row == supply.UNTOLD:
            untaxed.append(bill)
            continue
        if row == supply.BY_OPERATOR:  # in table 14 alone: the operator reports the sale itself
            continue
        if row in (supply.NIL_EXEMPT, supply.NON_GST):
            nil.append(placed(bill, factor))
            continue
        if kind in supply.EXPORTS:  # the return asks no state of these
            (cdn_unreg if notes[bill.pk] else exports).append(placed(bill, factor))
            continue
        if bill.igst_paise and not places[bill.pk]:
            needed.append(placed(bill, factor))
        # A supply to an SEZ is inter-state by law, whichever state the SEZ is in.
        wrong = "" if kind in supply.SEZ else conflict(bill, places[bill.pk], seller_state)
        if wrong:
            conflicts.append(wrong)
        if wrong or (bill.igst_paise and not registered):
            to_set.append(placed(bill, factor))
        large = bool(bill.igst_paise) and bill.total_paise > limit
        if row == supply.AS_OPERATOR:
            as_operator.append(placed(bill, factor))
        elif registered:
            (cdn_reg if notes[bill.pk] else b2b).append(placed(bill, factor))
        elif large:
            (cdn_unreg if notes[bill.pk] else b2cl).append(placed(bill, factor))
        else:
            # A small sale to an unregistered buyer, or a credit or debit note against one: netted into the rate-wise figures.
            b2cs_parts += [(factor, p["taxable_paise"], {h: p[f"{h}_paise"] for h in HEADS}, places[bill.pk], p["rate"]) for p in parts[bill.pk]]
    untaxed_value = sum((1 if b.kind == BillKind.SALES else -1) * b.taxable_paise for b in untaxed)
    # Sales booked with no invoice (cash sales, as Tally keeps them) name no buyer and no GSTIN of the client's.
    without_invoice = list(gstr3b._sales_without_invoice(client, start, end))
    for factor, value, tax in without_invoice if scope.sole else ():
        if any(tax.values()):
            # With no invoice there is no buyer: in-state by its tax, or a state nobody recorded.
            b2cs_parts.append((factor, value, tax, "" if tax["igst"] else seller_state, _rate_of(value, tax["igst"] + tax["cgst"] + tax["sgst"])))
        else:
            untaxed_value += factor * value
    grouped: dict[tuple[str, str, str], dict] = {}
    for factor, taxable, tax, place, rate in b2cs_parts:
        key = ("Inter-state" if bool(tax["igst"]) or (not tax["cgst"] and bool(place) and place != seller_state) else "Intra-state", place, rate)
        row = grouped.setdefault(key, {"supply": key[0], "pos": place, "rate": key[2], "taxable_paise": 0, **{f"{h}_paise": 0 for h in HEADS}})
        row["taxable_paise"] += factor * taxable
        for h in HEADS:
            row[f"{h}_paise"] += factor * tax[h]
    b2cs = sorted(grouped.values(), key=lambda r: (r["supply"], r["pos"], float(r["rate"])))

    entered = [gstr3b.read_entries(client, m, scope) for m in months]
    entries = {key: sum(e[key] for e in entered) for key in ("zero_rated_paise", "exempt_paise", "non_gst_paise")}
    # Non-GST goods have no place in the HSN summary; what an operator pays the tax on is in its return, not this one.
    listed = [b for b in bills if rows[b.pk] not in (supply.UNTOLD, supply.NON_GST, supply.BY_OPERATOR)]
    hsn, without_items = _hsn(listed, lines)
    in_tables = sum(r["taxable_paise"] for r in [*b2b, *b2cl, *exports, *cdn_reg, *cdn_unreg] if not r["reverse"]) + sum(r["taxable_paise"] for r in b2cs)
    figures = [gstr3b._figures(client, m, scope) for m in months]
    three_b = sum(f[name]["taxable_paise"] for f in figures for name in ("outward", supply.ZERO_RATED))
    documents = [
        row for note, label in (("", "Invoices for outward supply"), ("D", "Debit notes"), ("C", "Credit notes")) for row in _documents(bills, note, label, notes)
    ]
    loose = scope.unassigned(in_month).select_related("party").order_by("bill_date", "reference")
    work = {
        "month": month,
        # The months this return holds: three for a quarterly filer's, else one.
        "covers": months,
        "quarterly": bool(scope.registration) and scope.registration.filing_frequency == FilingFrequency.QUARTERLY,
        **scope.as_dict(),
        # The sales side only: what names no GSTIN and so is in none of the client's GSTR-1s.
        "unassigned": len(loose) + (0 if scope.sole else len(without_invoice)),
        "unassigned_bills": [
            {"bill": str(b.pk), "number": b.reference, "date": b.bill_date.isoformat(), "party": b.party.canonical_name, "value_paise": b.total_paise, "kind": b.kind}
            for b in loose
        ],
        "needs_place_of_supply": needed,
        # Every sale whose state a person may set or change: inter-state to unregistered buyers, and any the tax contradicts.
        "place_of_supply_rows": to_set,
        "place_of_supply_conflicts": conflicts,
        "states": [{"code": code, "name": name} for code, name in STATES.items()],
        "b2b": {"rows": b2b, "total": _sum(b2b)},
        "b2cl": {"rows": b2cl, "total": _sum(b2cl)},
        "b2cs": {"rows": b2cs, "total": {key: sum(r[key] for r in b2cs) for key in ("taxable_paise", *(f"{h}_paise" for h in HEADS))}},
        "credit_notes_registered": {"rows": cdn_reg, "total": _sum(cdn_reg)},
        "credit_notes_unregistered": {"rows": cdn_unreg, "total": _sum(cdn_unreg)},
        "exports": {"rows": exports, "total": _sum(exports)},
        "nil_rated": {"rows": nil, "total": _sum(nil)},
        "nil_table": _nil_table(nil, seller_state),
        "through_operators": {
            "tcs": _through_operators(bills, said, ECommerceRole.TCS), "operator_pays": _through_operators(bills, said, ECommerceRole.OPERATOR_PAYS),
        },
        "as_operator": {"rows": as_operator, "total": _sum(as_operator)},
        "supply_type_problems": problems,
        # Every sale and note, with what a person said of it. ``told`` is False for one with no tax that nobody has said the reason for:
        # it is in no table until somebody does.
        "sales": [{**placed(b, -1 if b.kind == BillKind.CREDIT_NOTE else 1), "told": rows[b.pk] != supply.UNTOLD, "buyer_rate": _buyer_rate(said.get(b.pk))} for b in bills],
        "supply_types": [{"code": code, "name": str(label)} for code, label in SupplyType.choices],
        "ecommerce_roles": [{"code": code, "name": str(label)} for code, label in ECommerceRole.choices],
        "exempt_nil_non_gst": {
            "zero_rated_paise": entries["zero_rated_paise"], "exempt_paise": entries["exempt_paise"], "non_gst_paise": entries["non_gst_paise"],
            "untaxed_sales_paise": untaxed_value,
        },
        "hsn": hsn,
        # The portal takes the HSN summary twice over: supplies to registered buyers, and to the rest.
        "hsn_b2b": _hsn([b for b in listed if b.party.gstin], lines)[0],
        "hsn_b2c": _hsn([b for b in listed if not b.party.gstin], lines)[0],
        "sales_without_invoice": len(without_invoice) if scope.sole else 0,
        "bills": len(bills),
        "invoice_numbers": [b.reference for b in bills if not notes[b.pk]],
        "hsn_bills_without_items": without_items,
        "documents": documents,
        "agrees_with_3b": in_tables == three_b,
        "taxable_in_tables_paise": in_tables,
        "taxable_in_3b_paise": three_b,
    }
    work["checks"] = gstr1_checks.check(work)
    return work
