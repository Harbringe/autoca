"""The GSTR-9C: the year's audited accounts against its GSTR-9. Self-certified, for an aggregate turnover above 5 crore.

No provider sends a GSTR-9C. It is made ready here from the books and the GSTR-9 working, completed and explained by a person, taken away as Excel and
entered in the GST portal's own offline tool; what the portal then gives is written down here.

Table numbers and wording are the form's (rule 80(3)); 7D1 is there for years from 2024-25. Every figure can be typed over, since the audited accounts
and not these books have the last word. What is worked out from other rows cannot.
"""

from __future__ import annotations

import datetime
import re
from collections import defaultdict

from django.utils import timezone

from classify.models import LedgerGroup
from core.access import require_sign_off
from gst import filing
from gst.models import GstPortalReturn, ReturnForm, ReturnStatus
from gst.portal_return import COLUMNS, FULL, TAXES
from gst.return_9 import Nine
from gst.services import GstError
from ledger import gstr1, gstr3b, reports
from ledger.audit import record_master_change
from ledger.gst_scope import scope_for
from ledger.models import Bill, BillKind, JournalLine

_V = ("txval",)
_FIVE_CRORE = 5_00_00_000_00
#: Table 5: the row, how it counts, and its words.
_FIVE = (
    ("A", 1, "Turnover, exports included, as per the audited financial statements"), ("B", 1, "Unbilled revenue at the beginning of the year"),
    ("C", 1, "Unadjusted advances at the end of the year"), ("D", 1, "Deemed supply under Schedule I"),
    ("E", -1, "Credit notes issued after the year end but reflected in the annual return"), ("F", 1, "Trade discounts in the accounts that GST does not permit"),
    ("G", -1, "Turnover from April 2017 to June 2017"), ("H", -1, "Unbilled revenue at the end of the year"), ("I", -1, "Unadjusted advances at the beginning of the year"),
    ("J", 1, "Credit notes in the accounts that GST does not permit"), ("K", -1, "Goods supplied by SEZ units to DTA units"), ("L", -1, "Turnover while under the composition scheme"),
    ("M", 1, "Adjustments under section 15 and its rules (plus or minus)"), ("N", 1, "Foreign exchange fluctuations (plus or minus)"), ("O", 1, "Reasons not listed above (plus or minus)"),
)
_SEVEN = {
    "7B": "Exempted, nil-rated, non-GST and no-supply turnover (less)", "7C": "Zero-rated supplies without payment of tax (less)",
    "7D": "Supplies on which the recipient pays the tax (less)", "7D1": "Supplies on which an e-commerce operator pays the tax (less)",
}
#: Table 9: the row, the rate, and whether it is tax paid under reverse charge.
_RATES = (
    ("A", "5", False), ("B", "5", True), ("C", "12", False), ("D", "12", True), ("E", "18", False), ("F", "18", True), ("G", "28", False), ("H", "28", True),
    ("I", "3", False), ("J", "0.25", False), ("K", "0.1", False),
)
_PLAIN_RATES = ("5", "12", "18", "28", "3", "0.25", "0.1", "other")
_TWELVE = (
    ("A", "Credit availed as per the audited financial statements"), ("B", "Booked in earlier years, claimed this year"), ("C", "Booked this year, to be claimed in later years (less)"),
    ("D", "Credit as per the accounts"), ("E", "Credit claimed in the GSTR-9"), ("F", "Un-reconciled credit (E less D)"),
)
_COST = ("value", "itc", "eligible")
#: Table 14: the row, its words, and how a ledger's name gives it away.
_FOURTEEN = (
    ("A", "Purchases", None), ("B", "Freight / Carriage", r"freight|carriage|cartage|transport|courier|logistic"), ("C", "Power and Fuel", r"power|fuel|electric|diesel|petrol"),
    ("D", "Imported goods (including received from SEZs)", r"\bimport"), ("E", "Rent and Insurance", r"\brent|insurance"),
    ("F", "Goods lost, stolen, destroyed, written off, or given as gifts or free samples", r"sample|written off|\bgift"), ("G", "Royalties", r"royalt"),
    ("H", "Employees' cost (salaries, wages, bonus etc.)", r"salar|wages|bonus|staff|employee"), ("I", "Conveyance charges", r"convey|travel"), ("J", "Bank charges", r"\bbank"),
    ("K", "Entertainment charges", r"entertain"), ("L", "Stationery expenses (including postage etc.)", r"station[ae]ry|postage|printing"),
    ("M", "Repair and maintenance", r"repair|mainten"), ("N", "Other miscellaneous expenses", None), ("O", "Capital goods", None),
    ("P", "Any other expense 1", None), ("Q", "Any other expense 2", None),
)
_LAST_ROWS = {
    "interest": "Interest", "fee": "Late fee", "penalty": "Penalty", "others": "Others", "itc": "Input tax credit", "left_out": "Other amount paid for supplies not in the GSTR-9",
    "refund": "Erroneous refund to be paid back", "demand": "Outstanding demands to be settled", **{h: h.upper() for h in gstr3b.HEADS},
}
_NUMBER = {"11": "11", "16": "16", "V": "Part V"}
REASONS = {"6": "the turnover (table 5)", "8": "the taxable turnover (table 7)", "10": "the tax (table 9)", "13": "the credit (table 12)", "15": "the credit on expenses (table 14)"}


def _rate_name(rate: str) -> str:
    return "Others" if rate == "other" else f"{rate}%"


def _values_of(nine: dict, *parts: str) -> int:
    return sum(nine[f"table5.{p}"]["txval"] for p in parts)


class NineC(Nine):
    """Only the record and the year's start are shared with the GSTR-9; none of its steps on the portal exist for this one."""

    form, title = ReturnForm.GSTR9C, "GSTR-9C"

    def __init__(self, reg, period: str):
        super().__init__(reg, period)
        self.nine = Nine(reg, period)

    # -- from the books

    def _bills(self, scope, kinds: tuple[str, ...]) -> list[Bill]:
        return list(scope.bills(Bill.objects.filter(
            firm_id=self.reg.firm_id, client=self.reg.client, kind__in=kinds, bill_date__gte=self.start, bill_date__lt=filing.add_months(self.start, 12),
        )).select_related("party"))

    def _books(self) -> dict:
        client, scope = self.reg.client, scope_for(self.reg.client, str(self.reg.pk))
        income = [r for r in reports.profit_and_loss(client, self.start.year).income if r.name != reports.STOCK_CHANGE]
        turnover = sum(-r.net_paise for r in income if r.group != LedgerGroup.INDIRECT_INCOME)
        sales, bought = self._bills(scope, (BillKind.SALES, BillKind.CREDIT_NOTE)), self._bills(scope, (BillKind.PURCHASE, BillKind.DEBIT_NOTE))
        rates: dict[tuple[str, bool], dict[str, int]] = defaultdict(lambda: dict.fromkeys(FULL, 0))
        for bills, plus in (([b for b in sales if not b.rcm], BillKind.SALES), ([b for b in bought if b.rcm], BillKind.PURCHASE)):
            lines = gstr1._item_lines(client, bills)
            for bill in bills:
                for part in gstr1._parts(bill, lines.get(bill.pk, [])):
                    if any(part[f"{COLUMNS[c]}_paise"] for c in TAXES):
                        into = rates[part["rate"], bill.rcm]
                        for c in FULL:
                            into[c] += (1 if bill.kind == plus else -1) * part[f"{COLUMNS[c]}_paise"]
        reversed_ = 0
        for n in range(12):
            entries = gstr3b.read_entries(client, f"{filing.add_months(self.start, n):%Y-%m}", scope)
            reversed_ += sum(entries[f"itc_reversed_{h}_paise"] for h in gstr3b.HEADS)
        costs, credit = self._expenses(bought)
        return {
            "turnover": turnover if scope.sole else None, "other_income": sum(-r.net_paise for r in income if r.group == LedgerGroup.INDIRECT_INCOME),
            "rates": rates, "credit": credit - reversed_, "costs": costs,
        }

    @staticmethod
    def _expenses(bought: list[Bill]) -> tuple[dict[str, dict[str, int]], int]:
        """The year's purchase bills by kind of expense, each bill's credit shared over the ledgers it was booked to; and all the credit."""
        costs: dict[str, dict[str, int]] = defaultdict(lambda: dict.fromkeys(_COST, 0))
        booked = defaultdict(list)
        skip = (LedgerGroup.DUTIES_AND_TAXES, LedgerGroup.CREDITOR, LedgerGroup.BANK, LedgerGroup.CASH)
        lines = JournalLine.objects.filter(entry_id__in=[b.entry_id for b in bought]).order_by("pk")
        for entry, name, group, amount in lines.values_list("entry_id", "ledger_account__name", "ledger_account__group", "signed_paise"):
            if group not in skip and not re.search(r"\bround", name, re.I):
                booked[entry].append((name, group, abs(amount)))
        total = 0
        for bill in bought:
            sign, tax = 1 if bill.kind == BillKind.PURCHASE else -1, bill.igst_paise + bill.cgst_paise + bill.sgst_paise + bill.cess_paise
            total += sign * tax
            heads = booked.get(bill.entry_id) or [("", LedgerGroup.PURCHASE, 1)]
            weights = [w for *_, w in heads]
            for (name, group, _), value, itc in zip(heads, gstr1._shared(bill.taxable_paise, weights), gstr1._shared(tax, weights), strict=True):
                named = next((k for k, _, words in _FOURTEEN if words and re.search(words, name, re.I)), None)
                row = costs["O" if group == LedgerGroup.FIXED_ASSET else named or ("A" if group == LedgerGroup.PURCHASE else "N")]
                for column, amount in (("value", value), ("itc", itc), ("eligible", itc)):
                    row[column] += sign * amount
        return costs, total

    # -- the sheet

    def _worked_out(self) -> dict[str, dict[str, int]]:
        """Each row a person may type over, before anything is typed."""
        if hasattr(self, "_built"):
            return self._built
        books, nine = self._books(), self.nine._values()
        self._other_income, self._no_turnover = books["other_income"], books["turnover"] is None
        out = {f"5{k}": {"txval": (books["turnover"] or 0) if k == "A" else 0} for k, _, _ in _FIVE}
        out |= {"7B": {"txval": _values_of(nine, "exmt", "nil", "non_gst")}, "7C": {"txval": _values_of(nine, "zero_rtd", "sez")}, "7D": {"txval": _values_of(nine, "rchrg")}}
        if self.start.year >= 2024:
            out["7D1"] = {"txval": _values_of(nine, "ecom_14")}
        rates, other = books["rates"], dict.fromkeys(FULL, 0)
        for key, rate, rcm in _RATES:
            out[f"9{key}"] = dict(rates.pop((rate, rcm), None) or dict.fromkeys(FULL, 0))
        for row in rates.values():
            other = {c: other[c] + row[c] for c in FULL}
        out["9K-1"] = other
        out |= {f"9{key}": dict.fromkeys(TAXES, 0) for key in "LMNO"}
        out |= {"12A": {"itc": books["credit"]}, "12B": {"itc": 0}, "12C": {"itc": 0}}
        out |= {f"14{key}": dict(books["costs"].get(key) or dict.fromkeys(_COST, 0)) for key, _, _ in _FOURTEEN}
        for table, extra in (("11", ("interest", "fee", "penalty", "others")), ("V", ("itc", "interest", "fee", "penalty", "left_out", "refund", "demand", "others"))):
            out |= {f"{table}:{r}": dict.fromkeys(FULL, 0) for r in _PLAIN_RATES}
            out |= {f"{table}:{r}": dict.fromkeys(TAXES, 0) for r in extra}
        out |= {f"16:{r}": {"amount": 0} for r in ("cgst", "sgst", "igst", "cess", "interest", "penalty")}
        self._built = out
        return out

    def _told(self) -> dict[str, dict[str, int]]:
        """What the other rows, and the GSTR-9, work out to."""
        v, nine = self._values(), self.nine._values()
        # 4N less 4G and 4G1, the supplies on which the taxpayer only pays the tax.
        taxable = sum(nine[f"table4.{p}"]["txval"] for p in ("b2c", "b2b", "exp", "sez", "deemed", "at", "dr_nt", "amd_pos")) - sum(nine[f"table4.{p}"]["txval"] for p in ("cr_nt", "amd_neg"))
        untaxed = _values_of(nine, "zero_rtd", "sez", "rchrg", "ecom_14", "exmt", "nil", "non_gst", "dr_nt", "amd_pos") - _values_of(nine, "cr_nt", "amd_neg")
        later = nine["table10.dbn_amd"]["txval"] - nine["table10.cdn_amd"]["txval"]
        p5 = sum(sign * v[f"5{k}"]["txval"] for k, sign, _ in _FIVE)
        e7 = p5 - sum(v[k]["txval"] for k in _SEVEN if k in v)
        p9 = {c: sum(row.get(c, 0) for key, row in v.items() if key.startswith("9")) for c in TAXES}
        # Tax only: the GSTR-9 has interest, late fee and penalty by kind and not by head.
        q9 = {c: nine[f"table9.{c}"]["txpyble"] + nine[f"table14.{c}"]["txpyble"] for c in TAXES}
        # 7J. Row 6A1 only divides 6A, so it is not added again.
        taken = sum(a for key, row in nine.items() if key.startswith("table6.") and key != "table6.itc_otr" for a in row.values())
        taken -= sum(a for key, row in nine.items() if key.startswith("table7.") for a in row.values())
        d12, r14 = v["12A"]["itc"] + v["12B"]["itc"] - v["12C"]["itc"], sum(v[f"14{k}"]["eligible"] for k, _, _ in _FOURTEEN)
        return {
            "5P": {"txval": p5}, "5Q": {"txval": taxable + untaxed + later}, "5R": {"txval": taxable + untaxed + later - p5},
            "7A": {"txval": p5}, "7E": {"txval": e7}, "7F": {"txval": taxable + later}, "7G": {"txval": taxable + later - e7},
            "9P": p9, "9Q": q9, "9R": {c: q9[c] - p9[c] for c in TAXES}, "12D": {"itc": d12}, "12E": {"itc": taken}, "12F": {"itc": taken - d12},
            "14R": {"eligible": r14}, "14S": {"eligible": taken}, "14T": {"eligible": taken - r14},
        }

    def _may_type(self, key: str) -> tuple[str, ...]:
        return tuple(self._worked_out().get(key, ()))

    def sheet(self) -> list[dict]:
        values, told, out = self._values(), self._told(), []

        def put(key: str, label: str, columns: tuple[str, ...], table: str = "") -> None:
            typed = key not in told
            row = values[key] if typed else told[key]
            out.append({"key": key, "table": table or key, "label": label, "values": {c: row.get(c, 0) for c in columns}, "editable": list(columns) if typed else []})

        for key, sign, label in _FIVE:
            put(f"5{key}", f"{label} (less)" if sign < 0 else label, _V)
        put("5P", "Annual turnover after adjustments", _V)
        put("5Q", "Turnover as declared in the GSTR-9", _V)
        put("5R", "Un-reconciled turnover (Q less P)", _V)
        put("7A", "Annual turnover after adjustments, from 5P", _V)
        for key, label in _SEVEN.items():
            if key in values:
                put(key, label, _V)
        put("7E", "Taxable turnover as per the adjustments above", _V)
        put("7F", "Taxable turnover as per liability declared in the GSTR-9", _V)
        put("7G", "Unreconciled taxable turnover (F less E)", _V)
        for key, rate, rcm in _RATES:
            put(f"9{key}", f"{_rate_name(rate)}{', reverse charge' if rcm else ''}", FULL)
        for key, label in (("K-1", "Other rates"), ("L", "Interest"), ("M", "Late fee"), ("N", "Penalty"), ("O", "Others")):
            put(f"9{key}", label, FULL if key == "K-1" else TAXES)
        for key, label in (("P", "Total to be paid as per the rows above"), ("Q", "Total tax as declared in the GSTR-9"), ("R", "Un-reconciled payment (Q less P)")):
            put(f"9{key}", label, TAXES)
        last = [key for key in values if ":" in key]

        def put_last(which: str) -> None:
            for key in last:
                table, _, what = key.partition(":")
                if table == which:
                    put(key, _LAST_ROWS.get(what) or _rate_name(what), tuple(values[key]), _NUMBER[table])

        put_last("11")
        for key, label in _TWELVE:
            put(f"12{key}", label, ("itc",))
        for key, label, _ in _FOURTEEN:
            put(f"14{key}", label, _COST)
        for key, label in (("R", "Total eligible credit availed"), ("S", "Credit claimed in the GSTR-9"), ("T", "Un-reconciled credit (S less R)")):
            put(f"14{key}", label, ("eligible",))
        put_last("16")
        put_last("V")
        return out

    def reasons(self) -> dict[str, list[str]]:
        return {n: (self.kept().get("reasons") or {}).get(n) or [] for n in REASONS}

    def problems(self) -> list[str]:
        """What is still to be done before it can be filed. Nothing here stops the Excel."""
        out, told, reasons = [], self._told(), self.reasons()
        if not self.nine.kept().get("fetched_at"):
            out.append("Bring the GSTR-9's figures first. Until then its side is empty here.")
        if self._no_turnover and not self._values()["5A"]["txval"]:
            out.append("This client has more than one GSTIN, so the accounts do not say which turnover is this one's. Type 5A.")
        for number, key in (("6", "5R"), ("8", "7G"), ("10", "9R"), ("13", "12F")):
            if any(told[key].values()) and not reasons[number]:
                out.append(f"Give a reason for the difference in {REASONS[number]}.")
        return out

    def remarks(self) -> list[str]:
        out = ["A GSTR-9C is filed on the GST portal: make the file there with its GSTR-9C offline tool, from the Excel. No provider sends it."]
        if self._told()["5Q"]["txval"] <= _FIVE_CRORE:
            out.append("It is asked for above 5 crore of turnover for all GSTINs of the PAN together. This GSTIN's own turnover is not above that.")
        if self._other_income:
            out.append(f"Other income of {self._other_income / 100:,.2f} in the books is not in 5A. Add it there if the accounts count it as turnover.")
        out.append("Table 9 is filled from the year's bills. Interest, late fee and penalty are typed in 9L to 9N, and the GSTR-9 side has the tax alone.")
        out.append("Table 14 is shared out by the names of the ledgers the bills were booked to, with all the credit shown as eligible. Look through it.")
        return out

    def state(self) -> dict:
        row = self.record()
        nine = GstPortalReturn.objects.filter(registration=self.reg, form=ReturnForm.GSTR9, period_start=self.start).first()
        return {
            "period": self.period, "rows": self.sheet(), "typed": self.typed(), "reasons": self.reasons(), "problems": self.problems(), "remarks": self.remarks(),
            "gstr9_filed": bool(nine and nine.status == ReturnStatus.FILED), "filed_at": row.filed_at if row else None, "ack_num": row.ack_num if row else "",
        }

    # -- what a person does

    def _not_filed(self) -> GstPortalReturn:
        row = self._row()
        if row.status == ReturnStatus.FILED:
            raise GstError(f"This GSTR-9C is filed (acknowledgement {row.ack_num}).")
        return row

    def complete(self, *, rows: dict, reasons: dict, user) -> dict:
        """Replace what was typed, and the reasons."""
        row = self._not_filed()
        for key, values in rows.items():
            if wrong := set(values) - set(self._may_type(key)):
                raise GstError(f"There is nothing to type under {', '.join(sorted(wrong))} in {key}.")
        if wrong := set(reasons) - set(REASONS):
            raise GstError(f"There are no reasons in table {', '.join(sorted(wrong))}.")
        said = {k: [t.strip() for t in v if t.strip()] for k, v in reasons.items()}
        before = {"typed": self.typed(), "reasons": self.reasons()}
        self._keep(row, {**self.kept(), "typed": rows, "reasons": said})
        record_master_change(
            self.reg.client, "SETTING", row.pk, "EDITED", label=f"{self.title} {self.period} figures", before=before, after={"typed": rows, "reasons": said}, actor=user,
        )
        return self.state()

    def filed(self, *, ack_num: str, filed_on: datetime.date, user, membership) -> dict:
        """Write down that it was filed on the portal. It is a person's word: no provider can say."""
        require_sign_off(membership, self.reg.client)
        row = self._not_filed()
        if filed_on > timezone.localdate() or filed_on < filing.add_months(self.start, 12):
            raise GstError("It is filed after the year is over, and not on a day to come.")
        if not self.state()["gstr9_filed"]:
            raise GstError("The GSTR-9 is filed first. Open it and compare with the portal, so that it is found filed.")
        row.status, row.ack_num, row.filed_by = ReturnStatus.FILED, ack_num.strip().upper(), user
        row.filed_at = timezone.make_aware(datetime.datetime.combine(filed_on, datetime.time(12)))
        row.save()
        self._audit(row, "filed on the portal, written down here", user)
        return self.state()


_TITLES = {
    "5": "5. Gross turnover", "7": "7. Taxable turnover", "9": "9. Tax, rate by rate", "11": "11. Additional amount payable but not paid", "12": "12. Net input tax credit",
    "14": "14. Credit by expense", "16": "16. Tax payable on the un-reconciled credit", "Part V": "Part V. Additional liability due to non-reconciliation",
}
_WORDS = {"txval": "Value", "iamt": "IGST", "camt": "CGST", "samt": "SGST", "csamt": "Cess", "itc": "Credit", "value": "Value", "eligible": "Eligible credit", "amount": "Amount"}


def workbook(client_name: str, gstin: str, state: dict) -> bytes:
    """The whole statement on one sheet, in the form's order, with the reasons after each table."""
    from openpyxl import Workbook

    from gst.report import _safe_cell as safe
    from gst.sales_workbook import _bytes
    from gst.workbook import _BOLD, _TITLE, _head, _put, _rupees, _widths

    book = Workbook()
    sheet = book.active
    sheet.title = "GSTR-9C"
    sheet["A1"], sheet["A2"] = safe(f"{client_name}: GSTR-9C working for {state['period']}"), f"GSTIN {gstin}. To be entered in the GST portal's GSTR-9C offline tool."
    sheet["A1"].font = _TITLE
    at = 4
    for table, title in _TITLES.items():
        rows = [r for r in state["rows"] if (r["table"] if table == "Part V" else re.match(r"\d*", r["table"])[0]) == table]
        columns = max((list(r["values"]) for r in rows), key=len)
        sheet.cell(at, 1, title).font = _BOLD
        _head(sheet, at + 1, ["Row", "Description", *(_WORDS[c] for c in columns)])
        at += 2
        for r in rows:
            amounts = [_rupees(r["values"][c]) if c in r["values"] else None for c in columns]
            _put(sheet, at, [r["table"], safe(r["label"]), *amounts], money=range(3, 3 + len(columns)), bold=not r["editable"])
            at += 1
        if number := {"5": "6", "7": "8", "9": "10", "12": "13", "14": "15"}.get(table):
            for n, reason in enumerate([*state["reasons"][number], "", "", ""][:3]):
                _put(sheet, at, [f"{number}{'ABC'[n]}", f"Reason {n + 1}: {reason}"])
                at += 1
        at += 1
    _widths(sheet, [9, 70, 18, 16, 16, 16, 14])
    return _bytes(book)
