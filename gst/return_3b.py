"""The GSTR-3B on the portal: save, compare, pay the tax, file; or, with nothing to report, a nil return.

The figures are ``ledger.gstr3b``'s (a quarterly filer's, the three months added up). What a person types here only says which part of a figure
is which (credit on imports, of credit reversed, and so on) or fills a row the books cannot know, so the totals stay the books' own.

Paying is its own step and a person's decision: the exact split between credit and cash is worked out from what the portal says is due and
what its ledgers hold, shown, and sent only when that very split is approved. The portal then locks the return. AutoCA cannot deposit money: where
the cash ledger is short, a challan has to be paid on the portal first.

A month can come to less than nothing (credit notes above sales). What is below zero is not paid or refunded: paying the return puts it in the
portal's negative liability statement, and the portal takes it off the same tax in a later return. Both ways are in the split shown.

From the February 2026 period the portal files a GSTR-3B only after its tax is broken up by the period it belongs to; that is confirmed here too.
"""

from __future__ import annotations

import datetime
import hashlib
import json
import re

from django.utils import timezone

from core.access import require_sign_off
from gst import filing
from gst.models import GstPortalReturn, ReturnForm, ReturnStatus
from gst.portal_return import COLUMNS, FULL, TAXES, PortalReturn, about, paise, rupees
from gst.services import GstError
from ledger import gst_credit, gstr3b
from ledger.gst_scope import scope_for
from ledger.gst_states import STATES
from ledger.gstr1 import covers

NORMAL, REVERSE = 30002, 30003
_DUE = {"igst": ("tx", "intr"), "cgst": ("tx", "intr", "fee"), "sgst": ("tx", "intr", "fee"), "cess": ("tx", "intr")}
#: The portal's names for an amount paid in cash, and for one tax paid with another's credit.
_CASH = {
    ("igst", "tx"): "ipd", ("cgst", "tx"): "cpd", ("sgst", "tx"): "spd", ("cess", "tx"): "cspd", ("igst", "intr"): "i_intrpd", ("cgst", "intr"): "c_intrpd",
    ("sgst", "intr"): "s_intrpd", ("cess", "intr"): "cs_intrpd", ("cgst", "fee"): "c_lfeepd", ("sgst", "fee"): "s_lfeepd",
}
_CREDIT = {
    ("igst", "igst"): "i_pdi", ("igst", "cgst"): "i_pdc", ("igst", "sgst"): "i_pds", ("cgst", "igst"): "c_pdi", ("cgst", "cgst"): "c_pdc",
    ("sgst", "igst"): "s_pdi", ("sgst", "sgst"): "s_pds", ("cess", "cess"): "cs_pdcs",
}
_MINOR = {"tx": "tax", "intr": "interest", "fee": "late fee"}
#: The first period whose tax has to be broken up by the period it belongs to before filing.
BREAKUP_FROM = datetime.date(2026, 2, 1)
#: Above this taxable value in a month, rule 86B may have a hundredth of the tax paid in cash.
RULE_86B_PAISE = 50_00_000_00

#: The rows a person may fill: ``key: (table, label, columns)``.
TYPED = {
    "impg": ("4(A)(1)", "Credit on import of goods, out of all other credit", ("iamt", "csamt")),
    "imps": ("4(A)(2)", "Credit on import of services, out of reverse-charge credit", ("iamt", "csamt")),
    "isd": ("4(A)(4)", "Credit from an input service distributor, out of all other credit", TAXES),
    "rul": ("4(B)(1)", "Reversed for good (rules 38, 42, 43 and section 17(5)), out of credit reversed", TAXES),
    "reclaimed": ("4(D)(1)", "Credit taken back that was reversed under 4(B)(2) earlier", TAXES),
    "ineligible": ("4(D)(2)", "Ineligible credit (section 16(4) and place of supply)", TAXES),
    "exempt_inter": ("5", "Exempt, nil-rated and composition purchases from other states, out of all", ("txval",)),
    "nongst": ("5", "Non-GST purchases: from other states, and within the state", ("inter", "intra")),
}
_BY_STATE = re.compile(r"^(comp|uin):(\d\d)$")
_3_2 = {"comp": "Sold to composition dealers", "uin": "Sold to UIN holders"}


class ThreeB(PortalReturn):
    form, title, flag, kind = ReturnForm.GSTR3B, "GSTR-3B", "GST_3B_FILING_ENABLED", "gstr-3b"

    def _start(self, period: str):
        return filing._period(period)

    def _where(self) -> tuple[int, int]:
        return self.start.year, self.start.month

    # -- the figures

    def _books(self) -> dict:
        if not hasattr(self, "_built"):
            months = covers(scope_for(self.reg.client, str(self.reg.pk)), self.period)
            # What the period's GSTR-1 amends is counted once, with its last month.
            each = [gstr3b.build(self.reg.client, m, str(self.reg.pk), live=m == months[-1]) for m in months]
            self._built = self._added(each)
        return self._built

    @staticmethod
    def _added(each: list[dict]) -> dict:
        out: dict = {"to_unregistered": {}}
        for work in each:
            for key, value in work.items():
                if key == "to_unregistered":
                    for row in value:
                        mine = out[key].setdefault(row["pos"], {})
                        for name in row:
                            if name != "pos":
                                mine[name] = mine.get(name, 0) + row[name]
                elif isinstance(value, bool) or key == "counts":
                    continue
                elif isinstance(value, int):
                    out[key] = out.get(key, 0) + value
                elif isinstance(value, dict) and all(isinstance(v, int) for v in value.values()):
                    out[key] = {name: (out.get(key) or {}).get(name, 0) + v for name, v in value.items()}
        return out

    def _row_of(self, figures: dict, columns: tuple[str, ...] = FULL) -> dict[str, int]:
        return {c: figures.get(f"{COLUMNS[c]}_paise", 0) for c in columns}

    def _parts(self) -> dict[str, dict[str, int]]:
        """Every row of the return, in paise, under the key ``sheet`` gives it."""
        b, typed = self._books(), self.typed()

        def part(key: str) -> dict[str, int]:
            return {c: typed.get(key, {}).get(c, 0) for c in TAXES}

        def less(row: dict, *keys: str) -> dict[str, int]:
            return {c: row.get(c, 0) - sum(part(k)[c] for k in keys) for c in TAXES}

        reverse_credit, other_credit, reversed_ = (self._row_of(b[k], TAXES) for k in ("itc_reverse_charge", "itc_all_other", "itc_reversed"))
        exempt_inter = typed.get("exempt_inter", {}).get("txval", 0)
        non_gst = typed.get("nongst", {})
        return {
            "3.1a": self._row_of(b["outward_taxable"]),
            "3.1b": {"txval": b["zero_rated_paise"], **self._row_of(b["zero_rated_tax"], ("iamt", "csamt"))},
            "3.1c": {"txval": b["exempt_nil_paise"]},
            "3.1d": self._row_of(b["inward_reverse_charge"]),
            "3.1e": {"txval": b["non_gst_outward_paise"]},
            "3.1.1i": self._row_of(b["as_operator"]),
            "3.1.1ii": {"txval": b["by_operator_paise"]},
            "impg": part("impg"), "imps": part("imps"), "isrc": less(reverse_credit, "imps"), "isd": part("isd"),
            "oth": less(other_credit, "impg", "isd"), "rul": part("rul"), "rev_oth": less(reversed_, "rul"),
            "net": {c: reverse_credit[c] + other_credit[c] - reversed_[c] for c in TAXES},
            "reclaimed": part("reclaimed"), "ineligible": part("ineligible"),
            "exempt": {"inter": exempt_inter, "intra": b["inward_exempt_paise"] - exempt_inter},
            "nongst": {"inter": non_gst.get("inter", 0), "intra": non_gst.get("intra", 0)},
            "interest": self._row_of(b["interest"], TAXES),
        }

    def _by_state(self, which: str) -> list[tuple[str, dict]]:
        if which == "unreg":
            return [(pos, {"txval": r["taxable_paise"], "iamt": r["igst_paise"]}) for pos, r in sorted(self._books()["to_unregistered"].items())]
        return [(key[-2:], {c: v.get(c, 0) for c in ("txval", "iamt")}) for key, v in sorted(self.typed().items()) if key.startswith(f"{which}:")]

    def _may_type(self, key: str) -> tuple[str, ...]:
        if key in TYPED:
            return TYPED[key][2]
        found = _BY_STATE.match(key)
        return ("txval", "iamt") if found and found[2] in STATES else ()

    def sheet(self) -> list[dict]:
        parts = self._parts()
        listed = [
            ("3.1a", "3.1(a)", "Taxable sales"), ("3.1b", "3.1(b)", "Zero-rated sales (exports and SEZ)"), ("3.1c", "3.1(c)", "Nil-rated and exempt sales"),
            ("3.1d", "3.1(d)", "Purchases under reverse charge"), ("3.1e", "3.1(e)", "Non-GST sales"),
            ("3.1.1i", "3.1.1(i)", "Sales on which you pay the tax as an e-commerce operator"), ("3.1.1ii", "3.1.1(ii)", "Sales through an operator who pays the tax"),
            ("impg",), ("imps",), ("isrc", "4(A)(3)", "Other reverse-charge credit"), ("isd",), ("oth", "4(A)(5)", "All other credit"),
            ("rul",), ("rev_oth", "4(B)(2)", "Other credit reversed"), ("net", "4(C)", "Net credit"), ("reclaimed",), ("ineligible",),
            ("exempt", "5", "Exempt, nil-rated and composition purchases"), ("exempt_inter",), ("nongst",), ("interest", "5.1", "Interest"),
        ]
        out = []
        for key, *said in listed:
            table, label, columns = TYPED[key] if not said else (*said, ())
            values = parts.get(key) if key in parts else self.typed().get(key, {})
            shown = {c: values.get(c, 0) for c in columns or values}
            out.append({"key": key, "table": table, "label": label, "values": shown, "editable": list(columns)})
        at = next(i for i, row in enumerate(out) if row["key"] == "impg")
        for which, label in (("unreg", "Sold to unregistered buyers"), *_3_2.items()):
            for pos, values in self._by_state(which):
                editable = [] if which == "unreg" else ["txval", "iamt"]
                out.insert(at, {"key": f"{which}:{pos}", "table": "3.2", "label": f"{label}, {STATES.get(pos, pos)}", "values": values, "editable": editable})
                at += 1
        return out

    def payload(self) -> dict:
        p = self._parts()

        def row(key: str, columns: tuple[str, ...] = FULL) -> dict:
            return {c: rupees(p[key].get(c, 0)) for c in columns}

        def credit(**kinds: str) -> list[dict]:
            return [{"ty": ty, **row(key, TAXES)} for ty, key in kinds.items()]

        def states(which: str) -> list[dict]:
            return [{"pos": pos, "txval": rupees(v["txval"]), "iamt": rupees(v["iamt"])} for pos, v in self._by_state(which)]

        return {
            "gstin": self.reg.gstin, "ret_period": f"{self.start:%m%Y}",
            "sup_details": {
                "osup_det": row("3.1a"), "osup_zero": row("3.1b", ("txval", "iamt", "csamt")), "osup_nil_exmp": row("3.1c", ("txval",)),
                "isup_rev": row("3.1d"), "osup_nongst": row("3.1e", ("txval",)),
            },
            "inter_sup": {"unreg_details": states("unreg"), "comp_details": states("comp"), "uin_details": states("uin")},
            "eco_dtls": {"eco_sup": row("3.1.1i"), "eco_reg_sup": row("3.1.1ii", ("txval",))},
            "itc_elg": {
                "itc_avl": credit(IMPG="impg", IMPS="imps", ISRC="isrc", ISD="isd", OTH="oth"), "itc_rev": credit(RUL="rul", OTH="rev_oth"),
                "itc_net": row("net", TAXES), "itc_inelg": credit(RUL="reclaimed", OTH="ineligible"),
            },
            "inward_sup": {"isup_details": [{"ty": ty, "inter": rupees(p[key]["inter"]), "intra": rupees(p[key]["intra"])} for ty, key in (("GST", "exempt"), ("NONGST", "nongst"))]},
            "intr_ltfee": {"intr_details": row("interest", TAXES)},
        }

    def problems(self) -> list[str]:
        b, p = self._books(), self._parts()
        out = []
        if b["unassigned"]:
            out.append(f"{b['unassigned']} bill(s) or entries do not say which GSTIN they belong to.")
        if b["untaxed_unexplained_paise"]:
            out.append(f"Sales of {b['untaxed_unexplained_paise'] / 100:,.2f} carry no tax, and nothing says whether they are exempt, zero-rated or non-GST.")
        for key, what in (
            ("isrc", "Credit on import of services is more than the reverse-charge credit"), ("oth", "Credit on imports and from a distributor is more than all other credit"),
            ("rev_oth", "Credit reversed for good is more than the credit reversed"), ("exempt", "Exempt purchases from other states are more than all exempt purchases"),
        ):
            if any(v < 0 for v in p[key].values()) and not (key == "oth" and not any(self.typed().get(k) for k in ("impg", "isd"))):
                out.append(f"{what}.")
        inter = {c: sum(v[c] for which in ("unreg", "comp", "uin") for _, v in self._by_state(which)) for c in ("txval", "iamt")}
        if any(inter[c] > max(p["3.1a"][c] + p["3.1.1i"][c], 0) for c in inter) and any(self._by_state(w) for w in _3_2):
            out.append("The sales to other states in 3.2 come to more than all the sales in 3.1(a).")
        return out

    def remarks(self) -> list[str]:
        out = []
        if late := self._books()["late_fee_paise"]:
            out.append(f"The late fee entered ({late / 100:,.2f}) is not sent: the portal works out the late fee itself and it is paid with the tax.")
        return out

    def _nothing(self) -> bool:
        return not any(v for row in self._parts().values() for v in row.values()) and not self.problems() and not any(self._by_state(w) for w in _3_2)

    def _more(self, row: GstPortalReturn | None) -> dict:
        needed = bool(row) and row.status == ReturnStatus.PAID and not row.is_nil and self.start >= BREAKUP_FROM and not self.kept().get("breakup")
        return {"nil_possible": self._nothing(), "fetched_at": None, "breakup_needed": needed}

    # -- the portal

    def _found_filed(self, token: str) -> dict | None:
        return self.api.filed_gstr3b(token, *self._where())

    def _save(self, token: str, payload: dict) -> str:
        return self.api.save_gstr3b(token, *self._where(), payload)

    def _held(self, token: str) -> dict:
        return self.api.gstr3b(token, *self._where())

    def _before_save(self) -> None:
        filing._return_period(self.reg, self.period)
        filing._agrees_with_portal_profile(self.reg, self.start, {})
        if not self._portal(self.api.filed_gstr1, *self._where()):
            raise GstError("File the GSTR-1 for this period first. The portal takes no GSTR-3B before it.")

    def _cells(self, held: dict) -> dict[str, int]:
        out: dict[str, int] = {}

        def put(what: str, row: dict | None, columns: tuple[str, ...] = FULL) -> None:
            for c, amount in about(row or {}, columns).items():
                if amount:
                    name = {"txval": "taxable value", "inter": "from other states", "intra": "within the state"}.get(c) or COLUMNS[c].upper()
                    out[f"{what}, {name}"] = out.get(f"{what}, {name}", 0) + amount

        sup, eco, itc = held.get("sup_details") or {}, held.get("eco_dtls") or {}, held.get("itc_elg") or {}
        for key, table in (("osup_det", "3.1(a)"), ("osup_zero", "3.1(b)"), ("osup_nil_exmp", "3.1(c)"), ("isup_rev", "3.1(d)"), ("osup_nongst", "3.1(e)")):
            put(table, sup.get(key))
        put("3.1.1(i)", eco.get("eco_sup"))
        put("3.1.1(ii)", eco.get("eco_reg_sup"))
        for key, who in (("unreg_details", "unregistered buyers"), ("comp_details", "composition dealers"), ("uin_details", "UIN holders")):
            for row in (held.get("inter_sup") or {}).get(key) or []:
                put(f"3.2 {who} in {STATES.get(str(row.get('pos')), row.get('pos'))}", row, ("txval", "iamt"))
        for key, names in (
            ("itc_avl", {"IMPG": "4(A)(1)", "IMPS": "4(A)(2)", "ISRC": "4(A)(3)", "ISD": "4(A)(4)", "OTH": "4(A)(5)"}),
            ("itc_rev", {"RUL": "4(B)(1)", "OTH": "4(B)(2)"}), ("itc_inelg", {"RUL": "4(D)(1)", "OTH": "4(D)(2)"}),
        ):
            for row in itc.get(key) or []:
                put(names.get(str(row.get("ty")), f"4 {row.get('ty')}"), row, TAXES)
        put("4(C)", itc.get("itc_net"), TAXES)
        for row in (held.get("inward_sup") or {}).get("isup_details") or []:
            put("5 exempt purchases" if row.get("ty") == "GST" else "5 non-GST purchases", row, ("inter", "intra"))
        put("5.1 interest", (held.get("intr_ltfee") or {}).get("intr_details"), TAXES)
        return out

    def _compared(self, row: GstPortalReturn, *, user, rule_86b: bool = False) -> dict:
        held = self._portal(self._held)
        found, warned = self.differences(held), []
        if row.status != ReturnStatus.PAID and _paid(held):  # paid on the portal itself, or just before an answer was lost
            self._mark_paid(row, {}, user, "found paid on the portal")
        if row.status == ReturnStatus.PAID:
            return {"differences": found, "breakup": self._breakup(held)}
        said = self._portal(self.api.validate_gstr3b, *self._where(), self.payload())
        if str(said.get("isValid") or "Y").upper() == "N":
            places = sorted({name for part in ("sup_details", "inter_sup", "eco_dtls", "elgitc") for name in (said.get(part) or {})})
            warned.append(f"{said.get('error_message') or 'Some figures differ from what the portal worked out.'} {', '.join(_PLACES.get(p, p) for p in places)}".strip())
        plan = None if found else self._plan(held, rule_86b)
        return {"differences": found, "warnings": warned, "to_pay": plan and {k: v for k, v in plan.items() if k != "body"}, "nothing_to_pay": not found and plan is None}

    # -- paying

    def _plan(self, held: dict, rule_86b: bool) -> dict | None:
        """The split of what is due between credit and cash, and the request that would pay it; None when nothing is due."""
        net_due, earlier = _due(held)
        if not net_due and not any(earlier.values()):
            return None
        # What is below zero is carried, not paid.
        due = {kind: {h: {m: max(v, 0) for m, v in row[h].items()} for h in row} for kind, row in net_due.items()}
        ledgers = self._portal(self.api.ledger_balances, *self._where())
        credit_ledger, blocked = ledgers.get("itc_bal") or {}, ledgers.get("itc_blck_bal") or {}
        net = (held.get("itc_elg") or {}).get("itc_net") or {}
        # This return's own credit reaches the ledger when the tax is paid, so it counts beside the balance.
        credit = {
            h: max(paise(credit_ledger.get(f"{h}_bal")) - paise(blocked.get(f"{h}_blck_bal")) + paise(net.get(c)), 0) // 100 * 100
            for c, h in COLUMNS.items() if c != "txval"
        }
        normal = due.get(NORMAL) or {h: dict.fromkeys(_DUE[h], 0) for h in _DUE}
        tax = {h: normal[h]["tx"] for h in _DUE}
        used = gst_credit.use({h: v * 99 // 10000 * 100 for h, v in tax.items()} if rule_86b else tax, credit)
        cash = {kind: {h: dict(row[h]) for h in row} for kind, row in due.items()}
        for (head, _), amount in used.items():
            cash[NORMAL][head]["tx"] -= amount
        held_cash = ledgers.get("cash_bal") or {}
        short = []
        for head, minors in _DUE.items():
            for minor in minors:
                need, has = sum(row[head][minor] for row in cash.values()), paise((held_cash.get(head) or {}).get(minor))
                if need > has:
                    short.append({"head": head, "kind": _MINOR[minor], "short_paise": need - has})
        body = {
            "pdcash": [
                {"liab_ldg_id": 0, "trans_typ": kind, **{name: _number(row[h].get(m, 0)) for (h, m), name in _CASH.items()}}
                for kind, row in cash.items() if any(v for head in row.values() for v in head.values())
            ],
            "nettaxpay": [
                {
                    "liab_ldg_id": 0, "trans_typ": kind, "trans_desc": "Reverse charge" if kind == REVERSE else "Other than reverse charge",
                    **{h: {m: _number(v) for m, v in row[h].items()} for h in row},
                }
                for kind, row in net_due.items()
            ],
        }
        if any(earlier.values()):
            body["pdnls"] = [
                {"liab_ldg_id": 0, "trans_typ": kind, **{_CASH[h, "tx"]: _number(row[h]) for h in _DUE}} for kind, row in earlier.items() if any(row.values())
            ]
        if used:
            body["pditc"] = {"liab_ldg_id": 0, "trans_typ": NORMAL, **{name: _number(used.get(which, 0)) for which, name in _CREDIT.items()}}
        taxable = self._parts()["3.1a"]["txval"] / len(covers(scope_for(self.reg.client, str(self.reg.pk)), self.period))
        return {
            "approve": hashlib.sha256(json.dumps(body, sort_keys=True).encode()).hexdigest(),
            "due": [{"reverse_charge": kind == REVERSE, "head": h, "kind": _MINOR[m], "paise": v} for kind, row in due.items() for h in row for m, v in row[h].items() if v],
            "carried": [{"reverse_charge": kind == REVERSE, "head": h, "kind": _MINOR[m], "paise": -v} for kind, row in net_due.items() for h in row for m, v in row[h].items() if v < 0],
            "from_earlier": [{"reverse_charge": kind == REVERSE, "head": h, "kind": "tax", "paise": v} for kind, row in earlier.items() for h, v in row.items() if v],
            "credit": [{"head": h, "from": source, "paise": v} for (h, source), v in used.items()],
            "cash": [{"reverse_charge": kind == REVERSE, "head": h, "kind": _MINOR[m], "paise": v} for kind, row in cash.items() for h in row for m, v in row[h].items() if v],
            "credit_available": [{"head": h, "paise": v} for h, v in credit.items()],
            "short": short, "rule_86b": rule_86b, "rule_86b_may_apply": taxable > RULE_86B_PAISE, "body": body,
        }

    def pay(self, *, approve: str, rule_86b: bool, user, membership) -> dict:
        """Pay the return's tax from the portal's ledgers, as approved. It cannot be undone."""
        require_sign_off(membership, self.reg.client)
        filing._switched_on(self.flag)
        row = self._saved(lock=True)
        if row.status == ReturnStatus.PAID:
            raise GstError("The tax on this return is already paid.")
        if row.is_nil:
            raise GstError("A nil return has nothing to pay.")
        held = self._agreed(row)
        if _paid(held):
            return self._mark_paid(row, {}, user, "found paid on the portal")
        plan = self._plan(held, rule_86b)
        if plan is None:
            raise GstError("Nothing is due on this return. File it.")
        if plan["approve"] != approve:
            raise GstError("The amounts have changed since they were shown. Compare again and approve the new split.")
        if plan["short"]:
            raise GstError("The cash ledger does not hold enough. Deposit a challan on the portal first.")
        body = plan.pop("body")
        try:
            self._portal(self.api.offset_gstr3b, *self._where(), body)
        except GstError as refused:
            # Asked again before saying it failed: the portal may have paid it and the answer been lost.
            try:
                paid = _paid(self._portal(self._held))
            except GstError:
                raise GstError(f"{str(refused).rstrip('.')}. It is not known whether the tax was paid: compare again, or look on the portal, before trying again.") from refused
            if not paid:
                raise
        return self._mark_paid(row, plan, user, "tax paid")

    def _mark_paid(self, row: GstPortalReturn, plan: dict, user, what: str) -> dict:
        row.status, row.payment, row.paid_at, row.paid_by = ReturnStatus.PAID, plan, timezone.now(), user
        row.save(update_fields=["status", "payment", "paid_at", "paid_by"])
        self._audit(row, what, user, paid={k: plan.get(k) for k in ("credit", "cash", "carried", "from_earlier")})
        return self.state()

    def _breakup(self, held: dict) -> dict | None:
        """The return's tax by the period it belongs to, for a person to confirm: the portal's own where it has one, else all of it this period's."""
        if self.start < BREAKUP_FROM:
            return None
        if done := self.kept().get("breakup"):
            return {"confirmed_at": done["at"], "rows": done["rows"], "from_portal": done["from_portal"]}
        rows = [
            {"month": f"{str(r['ret_period'])[2:]}-{str(r['ret_period'])[:2]}", **_by_head(r.get("liability") or {})}
            for r in held.get("liab_breakup") or [] if r.get("ret_period")
        ]
        if rows:
            return {"confirmed_at": None, "rows": rows, "from_portal": True}
        parts = self._parts()
        whole = {c: sum(parts[key].get(c, 0) for key in ("3.1a", "3.1b", "3.1d", "3.1.1i")) for c in TAXES}
        return {"confirmed_at": None, "rows": [{"month": self.period, **{COLUMNS[c]: v for c, v in whole.items()}}], "from_portal": False}

    def breakup(self, *, rows: list[dict], user) -> dict:
        """Save the breakup of the tax by period. Interest on tax that was late is worked out from it."""
        filing._switched_on(self.flag)
        row = self._saved(lock=True)
        if self.start < BREAKUP_FROM or row.is_nil or row.status != ReturnStatus.PAID:
            raise GstError("The breakup by period is saved after the tax is paid, for periods from February 2026.")
        shown = self._breakup(self._portal(self._held))
        months = [r["month"] for r in rows]
        if len(set(months)) != len(months) or any(m > self.period or m < "2017-07" for m in months):
            raise GstError(f"Each period once, and none after {self.period}.")
        for head in _DUE:
            wanted, given = (sum(r.get(head, 0) for r in which) for which in (shown["rows"], rows))
            if wanted != given:
                raise GstError(f"{head.upper()}: the periods come to {given / 100:,.2f}, and the return's tax is {wanted / 100:,.2f}.")
        self._portal(self.api.save_breakup_3b, *self._where(), [
            {"ret_period": f"{r['month'][5:]}{r['month'][:4]}", "liability": {c: rupees(r.get(h, 0)) for c, h in COLUMNS.items() if c != "txval"}} for r in rows
        ])
        self._keep(row, {**self.kept(), "breakup": {"rows": rows, "at": timezone.now().isoformat(), "from_portal": shown["from_portal"]}})
        self._audit(row, "tax by period saved", user)
        return {**self.state(), "breakup": self._breakup({})}

    # -- filing

    def prepare_nil(self, user) -> dict:
        """Check that this is a nil return, here and on the portal, so that it can be filed as one."""
        filing._switched_on(self.flag)
        row = self._open()
        if self.filed_on_portal(user):
            return self.state()
        if not self._nothing():
            raise GstError("There are figures for this period, so it is not a nil return. Save it instead.")
        self._before_save()
        if self._cells(self._portal(self._held)):
            raise GstError("The portal already holds figures for this period that the books do not. Look at them there before filing a nil return.")
        row.status, row.is_nil, row.payload_hash, row.save_reference = ReturnStatus.SAVED, True, self.digest(), ""
        row.saved_at, row.saved_by = timezone.now(), user
        row.save()
        self._audit(row, "nil return made ready", user)
        return self.state()

    def _may_file(self, row: GstPortalReturn) -> None:
        if row.is_nil:
            if not self._nothing():
                raise GstError("There are figures for this period now, so it is not a nil return. Save it instead.")
        elif row.status != ReturnStatus.PAID:
            held = self._agreed(row)
            if _paid(held):
                raise GstError("The tax was paid on the portal. Compare again, then file.")
            if any(v > 0 for r in _due(held)[0].values() for h in r.values() for v in h.values()):
                raise GstError("Pay the tax before filing.")
        if not row.is_nil and self.start >= BREAKUP_FROM and row.status == ReturnStatus.PAID and not self.kept().get("breakup"):
            raise GstError("Confirm which periods the tax belongs to before filing: the portal asks for it from February 2026.")

    def _file(self, token: str, pan: str, otp: str, row: GstPortalReturn) -> str:
        named = {"gstin": self.reg.gstin, "ret_period": f"{self.start:%m%Y}"}
        return self.api.file_gstr3b(token, *self._where(), pan, otp, {**named, "isnil": "Y"} if row.is_nil else {**self._held(token), **named})


_PLACES = {
    "osup_3_1a": "3.1(a)", "osup_3_1b": "3.1(b)", "osup_3_1c": "3.1(c)", "isup_3_1d": "3.1(d)", "osup_3_1e": "3.1(e)", "osup_unreg_3_2": "3.2 unregistered",
    "osup_comp_3_2": "3.2 composition", "osup_uin_3_2": "3.2 UIN holders", "eco_sup": "3.1.1(i)", "eco_reg_sup": "3.1.1(ii)", "itc4a1": "4(A)(1)", "itc4a3": "4(A)(3)",
    "itc4a4": "4(A)(4)", "itc4a5": "4(A)(5)", "itc4b2": "4(B)(2)", "itc4d2": "4(D)(2)",
}


def _number(amount: int) -> float | int:
    return amount // 100 if amount % 100 == 0 else amount / 100


def _rows(held: dict, name: str) -> dict[int, dict]:
    return {int(row.get("trans_typ") or 0): row for row in (held.get("tx_pmt") or {}).get(name) or []}


def _by_head(amounts: dict) -> dict[str, int]:
    return {COLUMNS[c]: paise(amounts.get(c)) for c in TAXES}


def _due(held: dict) -> tuple[dict[int, dict], dict[int, dict[str, int]]]:
    """``(what is due by kind, head and minor head, tax met from an earlier return's negative balance)``, in paise; what is due can be below zero.

    The portal's table 6.1 is tax payable, less earlier negative liability, and what is left. The three are checked against each other, since
    the portal refuses a payment that is a rupee too much or too little."""
    def amounts(row: dict) -> dict:
        return {h: {m: paise((row.get(h) or {}).get(m)) for m in _DUE[h]} for h in _DUE}

    net, payable = ({kind: amounts(row) for kind, row in _rows(held, name).items()} for name in ("net_tax_pay", "tx_py"))
    earlier = {kind: {h: abs(v["tx"]) for h, v in amounts(row).items()} for kind, row in _rows(held, "adjnegliab").items()}
    for kind, row in net.items():
        for h in row:
            off, whole = earlier.get(kind, {}).get(h, 0), payable.get(kind, {}).get(h, {}).get("tx", 0)
            if off and row[h]["tx"] == whole:  # told before the earlier balance is taken off
                row[h]["tx"] -= off
            elif off and row[h]["tx"] != whole - off:
                raise GstError(f"The portal's payment table does not add up for {h.upper()}: an earlier negative balance is being used. Pay this return on the portal.")
    return {kind: row for kind, row in net.items() if any(v for head in row.values() for v in head.values())}, earlier


def _paid(held: dict) -> bool:
    """Whether the portal shows tax paid on the return, in cash or from credit."""
    tax = held.get("tx_pmt") or {}
    credit = tax.get("pditc") or {}
    rows = [*(tax.get("pdcash") or []), *(tax.get("pdnls") or []), *(credit if isinstance(credit, list) else [credit])]
    return any(paise(row.get(name)) for row in rows for name in (*_CASH.values(), *_CREDIT.values()))
