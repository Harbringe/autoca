"""The GSTR-9, the annual return: bring the portal's own figures, complete them, save, compare, make ready, file.

Most of it is what the year's GSTR-1s and GSTR-3Bs already said, which the portal works out (tables 4, 5, 6A, 8A, 9 and the HSN summary).
What AutoCA adds from the books is how table 6's credit divides and the HSN summary of purchases. Everything else (credit by kind of purchase,
reversals by rule, next year's corrections, demands and refunds) only a person can say, so every such row can be typed, and what is typed
stands in place of the figure shown. A filed GSTR-9 can never be revised.

A late fee is the portal's own figure, told once the return is made ready. It is paid from the cash ledger in the act of filing, so filing needs the
very amounts approved. A year with nothing in it is filed as a nil return, unless the portal asks a late fee: then it goes as an ordinary one.
"""

from __future__ import annotations

import datetime
import hashlib
import json
import re
from concurrent.futures import ThreadPoolExecutor

from django.utils import timezone

from gst import filing
from gst.models import FilingFrequency, GstPortalReturn, ReturnForm, ReturnStatus
from gst.portal_return import COLUMNS, FULL, TAXES, PortalReturn, about, paise, rupees
from gst.return_3b import ThreeB
from gst.services import GstError, _end_session, _live_token
from integrations.gstportal.base import PortalError, PortalSessionExpired
from ledger import gstr1
from ledger.gst_scope import scope_for
from ledger.gst_uqc import HSN
from ledger.models import Bill, BillKind

_MINORS = ("tx", "intr", "fee", "pen", "oth")
_YEAR = re.compile(r"^(20\d\d)-(\d\d)$")
_VALUE, _IGST_CESS, _OUT_ZERO, _STATE = ("txval",), ("iamt", "csamt"), ("txval", "iamt", "csamt"), ("camt", "samt")
_PAY, _PAID, _DEMAND = ("txpyble",), ("txpyble", "txpaid"), (*TAXES, "intr", "fee", "pen")
_IN_WORDS = {
    "txval": "taxable value", "txpyble": "payable", "txpaid": "paid", "intr": "interest", "fee": "late fee", "pen": "penalty", **{c: COLUMNS[c].upper() for c in TAXES},
}

#: Every row a GSTR-9 has that is sent: ``(table, part, kind of purchase, number, label, columns)``.
ROWS = [
    *(("table4", part, "", number, label, columns) for part, number, label, columns in (
        ("b2c", "4A", "Sales to unregistered buyers", FULL), ("b2b", "4B", "Sales to registered buyers", FULL), ("exp", "4C", "Exports with payment of tax", _OUT_ZERO),
        ("sez", "4D", "Sales to SEZs with payment of tax", _OUT_ZERO), ("deemed", "4E", "Deemed exports", FULL), ("at", "4F", "Advances taxed, invoice not yet issued", FULL),
        ("rchrg", "4G", "Purchases under reverse charge", FULL), ("ecom", "4G1", "Sales on which you pay the tax as an e-commerce operator", FULL),
        ("cr_nt", "4I", "Credit notes (reduce)", FULL), ("dr_nt", "4J", "Debit notes (add)", FULL),
        ("amd_pos", "4K", "Amendments that add", FULL), ("amd_neg", "4L", "Amendments that reduce", FULL),
    )),
    *(("table5", part, "", number, label, _VALUE) for part, number, label in (
        ("zero_rtd", "5A", "Exports without payment of tax"), ("sez", "5B", "Sales to SEZs without payment of tax"), ("rchrg", "5C", "Sales on which the buyer pays the tax"),
        ("ecom_14", "5C1", "Sales through an e-commerce operator who pays the tax"), ("exmt", "5D", "Exempt sales"), ("nil", "5E", "Nil-rated sales"), ("non_gst", "5F", "Non-GST sales"),
        ("cr_nt", "5H", "Credit notes (reduce)"), ("dr_nt", "5I", "Debit notes (add)"), ("amd_pos", "5J", "Amendments that add"), ("amd_neg", "5K", "Amendments that reduce"),
    )),
    *(("table6", part, ty, number, f"{label}: {what}", columns) for part, number, label, kinds, columns in (
        ("supp_non_rchrg", "6B", "Credit on purchases", ("ip", "cg", "is"), TAXES), ("supp_rchrg_unreg", "6C", "Reverse charge, unregistered sellers", ("ip", "cg", "is"), TAXES),
        ("supp_rchrg_reg", "6D", "Reverse charge, registered sellers", ("ip", "cg", "is"), TAXES), ("iog", "6E", "Import of goods", ("ip", "cg"), _IGST_CESS),
    ) for ty, what in (("ip", "inputs"), ("cg", "capital goods"), ("is", "input services")) if ty in kinds),
    *(("table6", part, "", number, label, columns) for part, number, label, columns in (
        ("ios", "6F", "Import of services", _IGST_CESS), ("isd", "6G", "From an input service distributor", TAXES), ("itc_clmd", "6H", "Credit taken back after a reversal", TAXES),
        ("itc_otr", "6A1", "Credit of an earlier year taken this year, inside 6A", TAXES), ("tran1", "6K", "TRAN-1 credit", _STATE), ("tran2", "6L", "TRAN-2 credit", _STATE),
        ("other", "6M", "Any other credit", TAXES),
    )),
    *(("table7", part, "", number, label, columns) for part, number, label, columns in (
        ("rule37", "7A", "Reversed under rule 37", TAXES), ("rule37A", "7A1", "Reversed under rule 37A", TAXES), ("rule38", "7A2", "Reversed under rule 38", TAXES),
        ("rule39", "7B", "Reversed under rule 39", TAXES), ("rule42", "7C", "Reversed under rule 42", TAXES), ("rule43", "7D", "Reversed under rule 43", TAXES),
        ("sec17", "7E", "Blocked credit, section 17(5)", TAXES), ("revsl_tran1", "7F", "TRAN-1 credit reversed", _STATE), ("revsl_tran2", "7G", "TRAN-2 credit reversed", _STATE),
        ("other", "7H", "Other credit reversed", TAXES),
    )),
    *(("table8", part, "", number, label, TAXES) for part, number, label in (
        ("itc_inwd_supp", "8C", "Credit on this year's purchases, taken next year"), ("itc_nt_availd", "8E", "Available and not taken"), ("itc_nt_eleg", "8F", "Available but not eligible"),
        ("iog_taxpaid", "8G", "IGST paid on import of goods"), ("iog_nxt_yr", "8H1", "Credit on import of goods, taken next year"),
    )),
    *(("table9", part, "", "9", f"Tax payable: {label}", _PAY) for part, label in (
        ("iamt", "IGST"), ("camt", "CGST"), ("samt", "SGST"), ("csamt", "cess"), ("intr", "interest"), ("fee", "late fee"), ("pen", "penalty"), ("other", "other"),
    )),
    *(("table10", part, "", number, label, columns) for part, number, label, columns in (
        ("dbn_amd", "10", "This year's sales added in next year's returns", FULL), ("cdn_amd", "11", "This year's sales reduced in next year's returns", FULL),
        ("itc_rvsl", "12", "This year's credit reversed next year", TAXES), ("itc_availd", "13", "This year's credit taken next year", TAXES),
    )),
    *(("table14", part, "", "14", f"Tax on 10 and 11: {label}", _PAID) for part, label in (
        ("iamt", "IGST"), ("camt", "CGST"), ("samt", "SGST"), ("csamt", "cess"), ("intr", "interest"),
    )),
    *(("table15", part, "", number, label, columns) for part, number, label, columns in (
        ("rfd_clmd", "15A", "Refund claimed", TAXES), ("rfd_sanc", "15B", "Refund sanctioned", TAXES), ("rfd_rejt", "15C", "Refund rejected", TAXES), ("rfd_pend", "15D", "Refund pending", TAXES),
        ("tax_dmnd", "15E", "Tax demanded", _DEMAND), ("tax_paid", "15F", "Tax paid on the demand", _DEMAND), ("dmnd_pend", "15G", "Demand pending", _DEMAND),
    )),
    *(("table16", part, "", number, label, columns) for part, number, label, columns in (
        ("comp_supp", "16A", "Purchases from composition dealers", _VALUE), ("deemed_supp", "16B", "Deemed supply, section 143", FULL), ("not_returned", "16C", "Goods sent on approval, not returned", FULL),
    )),
]
_BY_KEY = {f"{table}.{part}{'.' + ty if ty else ''}": (table, part, ty, number, label, columns) for table, part, ty, number, label, columns in ROWS}


class Nine(PortalReturn):
    form, title, flag, kind = ReturnForm.GSTR9, "GSTR-9", "GST_9_FILING_ENABLED", "gstr-9"

    def _start(self, period: str):
        found = _YEAR.match(period or "")
        if not found or (int(found[1]) + 1) % 100 != int(found[2]):
            raise GstError("A year as 2024-25.")
        return datetime.date(int(found[1]), 4, 1)

    def _where(self) -> tuple[int, int]:
        return self.start.year + 1, 3

    def _months(self) -> list[str]:
        """The month, or a quarterly filer's last month, of each GSTR-3B in the year."""
        quarterly = self.reg.filing_frequency == FilingFrequency.QUARTERLY
        return [f"{self.start.year + (m < 4)}-{m:02d}" for m in ((6, 9, 12, 3) if quarterly else (4, 5, 6, 7, 8, 9, 10, 11, 12, 1, 2, 3))]

    # -- bringing the portal's figures

    def fetch(self, user) -> dict:
        """What the portal worked out for the year, and whether all the year's returns are filed. Read only; filing need not be on."""
        row = self._open()
        if filing.add_months(self.start, 12) > timezone.localdate():
            raise GstError("That year is not over yet.")
        token, portal = _live_token(self.reg), self.api
        try:
            with ThreadPoolExecutor(4) as pool:
                asked = {
                    f"{name} for {month}": pool.submit(ask, token, int(month[:4]), int(month[5:]))
                    for month in self._months() for name, ask in (("GSTR-1", portal.filed_gstr1), ("GSTR-3B", portal.filed_gstr3b))
                }
                unfiled = [what for what, got in asked.items() if not got.result()]
            held = {"unfiled": unfiled, "auto": {}, "hsn": [], "books": {}}
            if not unfiled:
                held |= {"auto": portal.gstr9_auto(token, self.period), "hsn": portal.gstr9_hsn(token, self.period), "books": self._from_books()}
        except PortalSessionExpired as exc:
            _end_session(self.reg)
            raise GstError("The portal session has ended. Sign in again with a new OTP.") from exc
        except PortalError as exc:
            raise GstError(str(exc)) from exc
        self._keep(row, {**self.kept(), **held, "fetched_at": timezone.now().isoformat()})
        self._audit(row, "figures brought from the portal", user)
        return self.state()

    def _from_books(self) -> dict:
        """The credit the books put under each kind in the year's GSTR-3Bs, what they reversed, and the purchases by HSN."""
        each = [ThreeB(self.reg, month)._parts() for month in self._months()]
        credit = {key: {c: sum(parts[key].get(c, 0) for parts in each) for c in TAXES} for key in ("impg", "imps", "isrc", "isd", "rul", "rev_oth")}
        scope = scope_for(self.reg.client, str(self.reg.pk))
        purchases = list(scope.bills(Bill.objects.filter(
            firm_id=self.reg.firm_id, client=self.reg.client, kind__in=(BillKind.PURCHASE, BillKind.DEBIT_NOTE),
            bill_date__gte=self.start, bill_date__lt=filing.add_months(self.start, 12),
        )).select_related("party"))
        unregistered = {c: sum((1 if b.kind == BillKind.PURCHASE else -1) * getattr(b, f"{COLUMNS[c]}_paise") for b in purchases if b.rcm and not b.party.gstin) for c in TAXES}
        rows, without = gstr1._hsn(purchases, gstr1._item_lines(self.reg.client, purchases))
        return {"credit": credit, "unregistered": unregistered, "hsn": [r for r in rows if HSN.match(r["hsn"])], "without_items": without}

    # -- the figures

    def _auto(self, table: str, part: str) -> dict:
        return ((self.kept().get("auto") or {}).get(table) or {}).get(part) or {}

    def _worked_out(self) -> dict[str, dict[str, int]]:
        """Each row before anything is typed: the portal's figure, else what the books say."""
        if hasattr(self, "_built"):
            return self._built
        out = {key: about(self._auto(table, part) if not ty else {}, columns) for key, (table, part, ty, _, _, columns) in _BY_KEY.items()}
        if books := self.kept().get("books"):
            credit, unregistered = books["credit"], books["unregistered"]
            out["table6.iog.ip"] = {c: credit["impg"][c] for c in _IGST_CESS}
            out["table6.ios"] = {c: credit["imps"][c] for c in _IGST_CESS}
            out["table6.supp_rchrg_unreg.ip"] = dict(unregistered)
            out["table6.supp_rchrg_reg.ip"] = {c: credit["isrc"][c] - unregistered[c] for c in TAXES}
            # What is left of the credit taken is credit on ordinary purchases.
            taken = about(self._auto("table6", "itc_3b"), TAXES)
            apart = [credit["impg"], credit["imps"], credit["isrc"], out["table6.isd"]]
            out["table6.supp_non_rchrg.ip"] = {c: taken[c] - sum(row.get(c, 0) for row in apart) for c in TAXES}
            out["table7.other"] = {c: credit["rul"][c] + credit["rev_oth"][c] for c in TAXES}
        self._built = out
        return out

    def _values(self) -> dict[str, dict[str, int]]:
        typed = self.typed()
        return {key: {**row, **typed.get(key, {})} for key, row in self._worked_out().items()}

    def _may_type(self, key: str) -> tuple[str, ...]:
        return _BY_KEY[key][5] if key in _BY_KEY else ()

    def sheet(self) -> list[dict]:
        values, out = self._values(), []

        def told(key: str, number: str, label: str, row: dict, columns: tuple[str, ...]) -> None:
            out.append({"key": key, "table": number, "label": label, "values": about(row, columns), "editable": []})

        for key, (_table, _part, _ty, number, label, columns) in _BY_KEY.items():
            if key == "table6.supp_non_rchrg.ip":
                told("6A", "6A", "Credit taken in the year's GSTR-3Bs", self._auto("table6", "itc_3b"), TAXES)
            if number == "8C":
                for part, what in (("itc_2b", "Credit in the year's GSTR-2Bs"), ("itc_2a", "Credit in the year's GSTR-2As")):
                    if got := self._auto("table8", part):
                        told(f"8A:{part}", "8A", what, got, TAXES)
            out.append({"key": key, "table": number, "label": label, "values": values[key], "editable": list(columns)})
        for number, label, rows in (("17", "Sales", self._hsn_sales()), ("18", "Purchases", self._hsn_purchases())):
            for r in rows:
                told(f"{number}:{r['hsn_sc']}:{r['rt']}:{r['uqc']}", number, f"{label}, HSN {r['hsn_sc']} at {r['rt']:g}%", r, FULL)
        return out

    def _hsn_sales(self) -> list[dict]:
        """Table 17: the year's GSTR-1 HSN summaries, GSTR-1A's included, added up by code and rate."""
        added: dict[tuple, dict] = {}
        for r in self.kept().get("hsn") or []:
            key = (str(r.get("hsn_sc") or ""), float(r.get("rt") or 0), str(r.get("uqc") or "NA"))
            row = added.setdefault(key, {"qty": 0.0, **dict.fromkeys(FULL, 0)})
            row["qty"] += float(r.get("qty") or 0)
            for c in FULL:
                row[c] += paise(r.get(c))
        return [self._hsn_row(*key, row["qty"], row) for key, row in sorted(added.items()) if key[0]]

    def _hsn_purchases(self) -> list[dict]:
        rows = (self.kept().get("books") or {}).get("hsn") or []
        return [self._hsn_row(r["hsn"], float(r["rate"]), r["unit"], r["quantity"], {c: r[f"{COLUMNS[c]}_paise"] for c in FULL}) for r in rows]

    @staticmethod
    def _hsn_row(code: str, rate: float, unit: str, quantity: float, row: dict) -> dict:
        return {"hsn_sc": code, "rt": rate, "uqc": unit, "qty": round(quantity, 2), "isconcesstional": "N", **{c: rupees(row[c]) for c in FULL}}

    def payload(self) -> dict:
        out: dict = {"gstin": self.reg.gstin, "fp": f"03{self.start.year + 1}"}
        values = self._values()
        for key, (table, part, ty, _, _, columns) in _BY_KEY.items():
            row = {c: rupees(values[key].get(c, 0)) for c in columns}
            if not any(row.values()):
                continue
            into = out.setdefault(table, {"flag": "A"})
            if ty:
                into.setdefault(part, []).append({"itc_typ": ty, **row})
            elif (table, part) == ("table7", "other"):
                into[part] = [{"desc": "Reversed in GSTR-3B", **row}]
            else:
                into[part] = row
        if len(out) == 2:
            out["table4"] = {"flag": "A", "b2b": dict.fromkeys(FULL, 0)}
        for table, items in (("table17", self._hsn_sales()), ("table18", self._hsn_purchases())):
            if items:
                out[table] = {"flag": "A", "items": items}
        return out

    def problems(self) -> list[str]:
        kept = self.kept()
        if not kept.get("fetched_at"):
            return ["Bring the portal's figures for the year first."]
        if unfiled := kept.get("unfiled"):
            more = f" and {len(unfiled) - 6} more" if len(unfiled) > 6 else ""
            return [f"Not filed yet: {', '.join(unfiled[:6])}{more}. The portal takes a GSTR-9 only after all the year's returns."]
        values, out = self._values(), []
        if not any(v for row in values.values() for v in row.values()):
            return []  # a nil return, or with a late fee an ordinary one with nothing in it
        taken = about(self._auto("table6", "itc_3b"), TAXES)
        parts = [row for key, row in values.items() if _BY_KEY[key][3] in ("6B", "6C", "6D", "6E", "6F", "6G", "6H")]
        for c in TAXES:
            if apart := sum(row.get(c, 0) for row in parts) - taken[c]:
                out.append(f"Table 6, {COLUMNS[c].upper()}: 6B to 6H come to {abs(apart) / 100:,.2f} {'more' if apart > 0 else 'less'} than the credit taken in the GSTR-3Bs (6A).")
        out += [f"{_BY_KEY[key][3]} {_BY_KEY[key][4]} is below zero." for key, row in values.items() if key.startswith("table6") and any(v < 0 for v in row.values())]
        return out

    def remarks(self) -> list[str]:
        kept, out = self.kept(), []
        if not kept.get("fetched_at") or kept.get("unfiled"):
            return out
        if not any(key.startswith("table6.supp_non") for key in self.typed()):
            out.append("All credit on purchases is shown as inputs. Move what is for capital goods and services to its own row.")
        if without := (kept.get("books") or {}).get("without_items"):
            out.append(f"{without} purchase bill(s) have no items, so they are not in the HSN summary of purchases.")
        for c in TAXES:
            row = self._auto("table9", c)
            due, met = paise(row.get("txpyble")), sum(paise(v) for k, v in row.items() if "paid" in k and isinstance(v, int | float))
            if due > met:
                out.append(f"Table 9, {COLUMNS[c].upper()}: {(due - met) / 100:,.2f} payable was not paid in the year's GSTR-3Bs. It is paid by DRC-03 on the portal.")
        out.append("Above 5 crore of turnover a GSTR-9C goes with it, and the late fee runs until that is filed too. Once filed, a GSTR-9 cannot be revised.")
        return out

    def _nothing(self) -> bool:
        kept = self.kept()
        if not kept.get("fetched_at") or kept.get("unfiled"):
            return False
        return not (_amounts_in(kept.get("auto")) or any(v for row in self._values().values() for v in row.values()) or self._hsn_sales() or self._hsn_purchases())

    def _more(self, row: GstPortalReturn | None) -> dict:
        return {"nil_possible": self._nothing(), "fetched_at": self.kept().get("fetched_at")}

    # -- the portal

    def _found_filed(self, token: str) -> dict | None:
        return self.api.filed_gstr9(token, *self._where())

    def _save(self, token: str, payload: dict) -> str:
        return self.api.save_gstr9(token, self.period, payload)

    def _held(self, token: str) -> dict:
        return self.api.gstr9(token, self.period)

    def _cells(self, held: dict) -> dict[str, int]:
        out: dict[str, int] = {}
        for table, part, ty, number, label, columns in ROWS:
            rows = (held.get(table) or {}).get(part) or {}
            for c in columns:
                if amount := sum(paise(r.get(c)) for r in (rows if isinstance(rows, list) else [rows]) if not ty or r.get("itc_typ") == ty):
                    out[f"{number} {label}, {_IN_WORDS[c]}"] = amount
        for number, table in (("17", "table17"), ("18", "table18")):
            for r in (held.get(table) or {}).get("items") or []:
                for c in FULL:
                    if amount := paise(r.get(c)):
                        what = f"{number} HSN {r.get('hsn_sc')} at {float(r.get('rt') or 0):g}%, {_IN_WORDS[c]}"
                        out[what] = out.get(what, 0) + amount
        return out

    def _compared(self, row: GstPortalReturn, **_asked) -> dict:
        out = super()._compared(row)
        if row.status == ReturnStatus.PROCEEDED:
            out["portal_state"], out["errors"] = self._asked(row.proceed_reference)
            if out["portal_state"] == "processed":
                plan = self._fee(self._portal(self._held))
                out |= {"to_pay": plan and {k: v for k, v in plan.items() if k != "body"}, "nothing_to_pay": plan is None}
        return out

    def check(self, user, **asked) -> dict:
        out = super().check(user, **asked)
        row = self.record()
        if row.is_nil and row.status == ReturnStatus.PROCEEDED:
            out |= self._compared(row)
        return out

    def prepare_nil(self, user) -> dict:
        """Check that the year has nothing in it, here and on the portal, so that it can be filed as a nil return."""
        filing._switched_on(self.flag)
        row = self._open()
        if self.filed_on_portal(user):
            return self.state()
        if wrong := self.problems():
            raise GstError(wrong[0])
        if not self._nothing():
            raise GstError("There are figures for this year, so it is not a nil return. Save it instead.")
        if self._cells(self._portal(self._held)):
            raise GstError("The portal already holds figures for this year. Look at them there before filing a nil return.")
        row.status, row.is_nil, row.payload_hash, row.save_reference, row.proceed_reference = ReturnStatus.SAVED, True, self.digest(), "", ""
        row.saved_at, row.saved_by = timezone.now(), user
        row.save()
        self._audit(row, "nil return made ready", user)
        return self.state()

    def _fee(self, held: dict) -> dict | None:
        """The late fee the portal asks for, what the cash ledger has for it, and the part of the filing that pays it. None when there is none."""
        due = {h: dict.fromkeys(_MINORS, 0) for h in ("cgst", "sgst")}
        for row in held.get("tax_pay") or []:
            for h in due:
                for m in _MINORS:
                    due[h][m] += paise((row.get(h) or {}).get(m))
        if not any(v for row in due.values() for v in row.values()):
            return None
        if any(v for row in due.values() for m, v in row.items() if m != "fee"):
            raise GstError("The portal asks for more than a late fee with this return. Pay and file it on the portal.")
        cash = self._portal(self.api.ledger_balances, *self._where()).get("cash_bal") or {}
        short = [
            {"head": h, "kind": "late fee", "short_paise": row["fee"] - has} for h, row in due.items() if (has := paise((cash.get(h) or {}).get("fee"))) < row["fee"]
        ]
        body = [{"tran_cd": 30002, **{h: {"intr": 0, "tx": 0, "fee": rupees(row["fee"]), "tot": rupees(row["fee"])} for h, row in due.items()}}]
        asked = [{"reverse_charge": False, "head": h, "kind": "late fee", "paise": row["fee"]} for h, row in due.items() if row["fee"]]
        approve = hashlib.sha256(json.dumps(body, sort_keys=True).encode()).hexdigest()
        return {"approve": approve, "due": asked, "cash": asked, "credit": [], "short": short, "body": body}

    def proceed(self, user) -> dict:
        """Tell the portal the saved return is complete, so that it can be filed."""
        filing._switched_on(self.flag)
        row = self._saved(lock=True)
        self._agreed(row)
        row.proceed_reference = self._portal(self.api.proceed_gstr9, *self._where(), self.reg.gstin)
        row.status = ReturnStatus.PROCEEDED
        row.save(update_fields=["status", "proceed_reference"])
        self._audit(row, "made ready to file", user)
        return self.state()

    def _may_file(self, row: GstPortalReturn) -> None:
        if row.status != ReturnStatus.PROCEEDED:
            raise GstError("Make the return ready on the portal before filing.")
        state, errors = self._asked(row.proceed_reference)
        if state != "processed":
            raise GstError("The portal has not finished making it ready. " + (" ".join(errors[:5]) or "Try again in a minute."))
        self._going = self._agreed(row)
        self._paying = plan = self._fee(self._going)
        if plan is None:
            return
        if row.is_nil:
            raise GstError("The portal asks for a late fee, so it cannot be filed as a nil return. Save it as an ordinary one and make it ready again.")
        if plan["short"]:
            raise GstError("The cash ledger does not hold enough for the late fee. Deposit a challan on the portal first.")
        # Asking for the OTP pays nothing; filing does.
        if hasattr(self, "approved") and self.approved != plan["approve"]:
            raise GstError("Compare again and approve the late fee shown: filing takes it from the cash ledger.")

    def _file(self, token: str, pan: str, otp: str, row: GstPortalReturn) -> str:
        body = {**self._going, "gstin": self.reg.gstin, "fp": f"03{self.start.year + 1}", "isnil": "Y" if row.is_nil else "N"}
        if self._paying:
            body["offset"] = self._paying["body"]
        return self.api.file_gstr9(token, self.period, pan, otp, body)

    def file(self, **asked) -> dict:
        super().file(**asked)
        row = self.record()
        if getattr(self, "_paying", None) and row.status == ReturnStatus.FILED:
            row.payment, row.paid_at, row.paid_by = {k: v for k, v in self._paying.items() if k != "body"}, timezone.now(), asked["user"]
            row.save(update_fields=["payment", "paid_at", "paid_by"])
            self._audit(row, "late fee paid", asked["user"], paid=row.payment["cash"])
        return self.state()


def _amounts_in(held) -> bool:
    """Whether any amount in what the portal worked out is not nought."""
    if isinstance(held, dict):
        return any(_amounts_in(v) for v in held.values())
    if isinstance(held, list):
        return any(_amounts_in(v) for v in held)
    return isinstance(held, int | float) and not isinstance(held, bool) and held != 0
