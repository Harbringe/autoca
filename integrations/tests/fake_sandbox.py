"""A stand-in for Sandbox's GSTR-1 service, for the tests: it answers ``SandboxClient._send`` the way the published reference says.

Unlike the stub portal it sits under the real adapter, so the paths, headers, query and bodies sent are checked too. It keeps what is
saved (a save adds to or replaces invoice by invoice, it does not clear the rest), makes each request wait one look before it is done,
refuses what the portal is documented to refuse, and gives the documented error answers. ``fail`` makes one call go wrong.
"""

from __future__ import annotations

import re
import uuid

from integrations.sandbox_client import SandboxError
from integrations.tests.fake_nic import FakeNic
from ledger.gst_uqc import CODES

ROOT = "/gst/compliance/tax-payer"
OTP = "123456"
TOP_LEVEL = {"gstin", "fp", "gt", "cur_gt", "b2b", "b2cl", "b2cs", "cdnr", "cdnur", "hsn", "doc_issue"}
EXTRA = ("exp", "nil", "at", "txpd", "b2ba", "b2cla", "b2csa", "cdnra", "cdnura", "expa", "ata", "txpda", "supeco", "supecoa", "ecom", "ecoma")
TOP_LEVEL |= set(EXTRA)
OBJECTS = ("hsn", "doc_issue", "nil", "supeco", "supecoa", "ecom", "ecoma")
HEADS = {"igst": "iamt", "cgst": "camt", "sgst": "samt", "cess": "csamt"}
RATES = {0, 0.1, 0.25, 1, 1.5, 3, 5, 6, 7.5, 12, 18, 28, 40}


def ok(data: dict | None = None) -> dict:
    return {"code": 200, "data": {"status_cd": "1", **({"data": data} if data is not None else {})}}


def no(code: str, message: str) -> dict:
    return {"code": 200, "data": {"status_cd": "0", "error": {"error_cd": code, "message": message}}}


class FakeSandbox:
    def __init__(self):
        self.saved: dict[str, dict] = {}
        self.saved_1a: dict[str, dict] = {}  # period -> a GSTR-1A's tables
        self.requests: dict[str, dict] = {}
        self.filed: dict[str, dict] = {}
        self.three_b: dict[str, dict] = {}  # period -> sup_details, once filed
        self.worked_out: dict[str, dict] = {}  # period -> the portal's own table 3.1 from the GSTR-1
        self.saved_3b: dict[str, dict] = {}  # period -> a GSTR-3B saved and perhaps paid, not filed
        self.cash = {h: {"tx": 0, "intr": 0, "fee": 0, "pen": 0, "oth": 0} for h in HEADS}
        self.credit = dict.fromkeys(HEADS, 0)
        self.below: dict[str, dict] = {}  # head -> tax below nothing from earlier returns, for ordinary tax
        self.breakups: dict[str, list] = {}  # period -> the tax by period that was saved
        self.cash_lines: list[dict] = []
        self.not_valid: dict | None = None  # what validate says when it disagrees
        self.nine: dict[str, dict] = {}  # financial year -> {"auto", "hsn", "saved", "filed"}
        self.ready: set[str] = set()
        self.nic = FakeNic()
        self.preference, self.turnover = "M", 1_00_00_000
        self.pan = "ABCDE1234F"
        self.waits = 0  # how many looks at a request's status find it still being worked on
        self.fail: dict[str, object] = {}  # step -> an answer to give, or "lost": do it, but never answer
        self.calls: list[tuple] = []

    # -- in place of SandboxClient._send
    def send(self, method: str, path: str, *, headers: dict, body: dict | None = None, params: dict | None = None) -> dict:
        params = params or {}
        if path == "/authenticate":
            return {"code": 200, "data": {"access_token": "app"}}
        if path.startswith(("/gst/compliance/e-invoice", "/gst/compliance/e-way-bill")):
            return self.nic.send(method, path, headers=headers, body=body, params=params)
        assert path.startswith(ROOT), path
        if "x-source" not in headers:
            raise SandboxError("Missing required request parameters: [x-source]", status=400)
        rest = path[len(ROOT):]
        if rest in ("/otp", "/otp/verify"):
            return self._sign_in(rest, params)
        if headers["authorization"] != "taxpayer":
            raise SandboxError("Unauthorized", status=401)
        if (method, rest) == ("POST", "/session/refresh"):
            return self.fail.pop("refresh", None) or {"code": 200, "data": {"status_cd": "1", "access_token": "taxpayer"}}
        step, where = self._step(method, rest)
        self.calls.append((step, where, params, body))
        told = self.fail.pop(step, None)
        if isinstance(told, dict):
            return told
        if isinstance(told, Exception):
            raise told
        answer = getattr(self, f"_{step}")(where, params, body)
        if told == "lost":
            raise SandboxError("Could not reach Sandbox (TimeoutError).")
        return answer

    @staticmethod
    def _step(method: str, rest: str) -> tuple[str, str]:
        for verb, pattern, step in (
            ("POST", r"/evc/otp", "evc"), ("GET", r"/aato", "aato"), ("GET", r"/gstrs/preference", "pref"),
            ("GET", r"/gstrs/(\d{4})/(\d\d)/status", "status"), ("GET", r"/gstrs/(\d{4})/(\d\d)/track", "track"),
            ("POST", r"/gstrs/gstr-1/(\d{4})/(\d\d)", "save"), ("GET", r"/gstrs/gstr-1/(\d{4})/(\d\d)", "summary"),
            ("POST", r"/gstrs/gstr-1/(\d{4})/(\d\d)/new-proceed", "proceed"), ("POST", r"/gstrs/gstr-1/(\d{4})/(\d\d)/file", "file"),
            ("POST", r"/gstrs/gstr-1/(\d{4})/(\d\d)/reset", "reset"),
            ("POST", r"/gstrs/gstr-3b/(\d{4})/(\d\d)", "save_3b"), ("POST", r"/gstrs/gstr-3b/(\d{4})/(\d\d)/validate", "validate_3b"),
            ("POST", r"/gstrs/gstr-3b/(\d{4})/(\d\d)/offset-liability", "offset"), ("POST", r"/gstrs/gstr-3b/(\d{4})/(\d\d)/file", "file_3b"),
            ("POST", r"/gstrs/gstr-3b/(\d{4})/(\d\d)/past-liability-breakup", "breakup_3b"), ("GET", r"/ledgers/cash", "cash_ledger"),
            ("GET", r"/ledgers/bal/(\d{4})/(\d\d)", "balances"),
            ("GET", r"/gstrs/gstr-9/auto-calculated", "auto_9"), ("GET", r"/gstrs/gstr-9/hsn", "hsn_9"), ("GET", r"/gstrs/gstr-9", "held_9"),
            ("POST", r"/gstrs/gstr-9/save", "save_9"), ("POST", r"/gstrs/gstr-9/(\d{4})/(\d\d)/proceed", "proceed_9"), ("POST", r"/gstrs/gstr-9/file", "file_9"),
            ("GET", r"/gstrs/gstr-3b/(\d{4})/(\d\d)", "three_b"), ("GET", r"/gstrs/gstr-3b/(\d{4})/(\d\d)/auto-liability-calc", "worked_out"),
        ):
            if verb == method and (m := re.fullmatch(pattern, rest)):
                return step, "".join(reversed(m.groups()))  # the portal's MMYYYY
        m = re.fullmatch(r"/gstrs/gstr-1(a?)/([a-z0-9-]+)/(\d{4})/(\d\d)", rest)
        names = {"b2b", "b2cl", "b2cs", "cdnr", "cdnur", "hsn", "doc-issue", "txp", "txpa", *EXTRA} - {"txpd", "txpda"}
        if method == "GET" and m and m[2] in names:
            return "section_1a" if m[1] else "section", f"{m[2]}:{m[4]}{m[3]}"
        if method == "GET" and (m := re.fullmatch(r"/gstrs/gstr-1a/(\d{4})/(\d\d)", rest)):
            return "summary_1a", f"{m[2]}{m[1]}"
        if method == "GET" and (m := re.fullmatch(r"/e-invoice/([0-9a-f]{64})", rest)):
            return "einvoice", m[1]
        raise SandboxError("Not Found", status=404)

    def _einvoice(self, irn: str, _params, _body) -> dict:
        held = self.nic.invoices.get(irn)
        return ok({"status_cd": "1", "data": self.nic.told(held)}) if held else no("EINV30107", "No record found")

    def _sign_in(self, rest: str, params: dict) -> dict:
        if rest == "/otp":
            return ok()
        if params.get("otp") != OTP:
            return no("AUTH4033", "Invalid Session")
        return {"code": 200, "data": {"status_cd": "1", "access_token": "taxpayer"}}

    # -- the return
    def _ask(self, action: str, outcome: dict) -> dict:
        reference = str(uuid.uuid4())
        self.requests[reference] = {"action": action, "waits": self.waits, "outcome": outcome}
        return ok({"reference_id": reference})

    def _save(self, period: str, _params, body: dict) -> dict:
        if period in self.filed:
            return no("AUTH117", "GSTR1 is already filed for current period")
        if set(body) - TOP_LEVEL or body.get("fp") != period or not body.get("gstin"):
            return self._ask("SAVE", {"status_cd": "ER", "error_report": {"error_cd": "RET191106", "error_msg": "Error in Json structure validation."}})
        held = self.saved.setdefault(period, {"b2b": {}, "b2cl": {}, "cdnr": {}, "cdnur": {}, "b2cs": {}})
        bad: dict[str, list] = {}
        for section, parent, child, number in (("b2b", "ctin", "inv", "inum"), ("b2cl", "pos", "inv", "inum"), ("cdnr", "ctin", "nt", "nt_num")):
            for group in body.get(section, []):
                for doc in group[child]:
                    wrong = next((i for i in doc["itms"] if i["itm_det"]["rt"] not in RATES), None)
                    if wrong:
                        bad.setdefault(section, []).append({parent: group[parent], "error_cd": "RET191175", "error_msg": "Do enter the correct rate as per the rate list.", child: [doc]})
                    else:
                        held[section][doc[number].upper()] = (group[parent], {**doc, number: doc[number].upper()})
        for note in body.get("cdnur", []):
            held["cdnur"][note["nt_num"].upper()] = note
        for row in body.get("b2cs", []):
            held["b2cs"][(row["pos"], row["rt"])] = row
        rows = [row for side in (body.get("hsn") or {}).values() for row in side]
        for row in rows:
            service = row["hsn_sc"].startswith("99")
            said = None
            if len(row["hsn_sc"]) < (6 if self.turnover > 5_00_00_000 else 4):
                said = ("RET191350", "Length of entered HSN code is not valid as per AATO")
            elif (row["uqc"] != "NA") if service else (row["uqc"] not in CODES):
                said = ("RET191353", "The UQC entered is not valid")
            elif service and row["qty"]:
                said = ("RET191355", "The Quantity entered is not valid.")
            if said:
                bad.setdefault("hsn", []).append({"error_cd": said[0], "error_msg": said[1], "data": [row]})
        if "hsn" in body and "hsn" not in bad:
            held["hsn"] = body["hsn"]
        for name in EXTRA:
            if name in body:
                held[name] = body[name]
        if "doc_issue" in body:
            held["doc_issue"] = body["doc_issue"]
        self.ready.discard(period)
        return self._ask("SAVE", {"status_cd": "PE", "error_report": bad} if bad else {"status_cd": "P"})

    def _status(self, _period, params: dict, _body) -> dict:
        request = self.requests[params["reference_id"]]
        if request["waits"]:
            request["waits"] -= 1
            return ok({"action": request["action"], "form_typ": "R1", "status_cd": "REC"})
        return ok({"action": request["action"], "form_typ": "R1", **request["outcome"]})

    def _section(self, where: str, _params, _body) -> dict:
        path, period = where.split(":")
        name, held = {"txp": "txpd", "txpa": "txpda"}.get(path, path.replace("-", "_")), self.saved.get(period, {})
        rows = held.get(name)
        if not rows:
            return no("RET11416", "No document found in selected financial year.")
        if name in EXTRA and name not in OBJECTS:
            return ok({name: rows})
        if name in OBJECTS:
            return ok({name: {"flag": "N", "chksum": "x", **rows}})
        if name in ("b2cs", "cdnur"):
            return ok({name: list(rows.values())})
        parent, child = {"b2b": ("ctin", "inv"), "b2cl": ("pos", "inv"), "cdnr": ("ctin", "nt")}[name]
        groups: dict[str, list] = {}
        for key, doc in rows.values():
            groups.setdefault(key, []).append({**doc, "flag": "U", "chksum": "x"})
        return ok({name: [{parent: key, child: docs} for key, docs in groups.items()]})

    def _section_1a(self, where: str, _params, _body) -> dict:
        path, period = where.split(":")
        name = {"txp": "txpd", "txpa": "txpda"}.get(path, path.replace("-", "_"))
        rows = self.saved_1a.get(period, {}).get(name)
        return ok({name: rows}) if rows else no("RET11416", "No document found in selected financial year.")

    def _summary_1a(self, period: str, _params, _body) -> dict:
        return ok({"sec_sum": [{"sec_nm": name.upper(), "ttl_rec": len(rows)} for name, rows in self.saved_1a.get(period, {}).items()]})

    def _reset(self, period: str, _params, body) -> dict:
        assert body is None
        self.saved.pop(period, None)
        self.ready.discard(period)
        return self._ask("RESET", {"status_cd": "P"})

    def _proceed(self, period: str, params: dict, body: dict) -> dict:
        assert body["ret_period"] == period and body["gstin"], body
        if period in self.filed:
            return no("RET00009", "Return Form already filed")
        if period in self.ready:
            return no("RET00003", "Return Form already ready to be filed")
        self.ready.add(period)
        return self._ask("PROCEED", {"status_cd": "P"})

    def _summary(self, period: str, params: dict, _body) -> dict:
        assert params == {"summary_type": "long"}
        held = self.saved.get(period, {})
        sections = [{"sec_nm": "AT", "ttl_rec": 0, "ttl_tax": 0, "ttl_val": 0, "chksum": "x"}]
        for name in ("b2b", "b2cl", "b2cs", "cdnr", "cdnur"):
            docs = [d[1] if isinstance(d, tuple | list) else d for d in held.get(name, {}).values()]
            value = sum(i.get("itm_det", i).get("txval", 0) for d in docs for i in d.get("itms", [d]))
            row = {"sec_nm": name.upper(), "ttl_rec": len(docs), "ttl_tax": round(value, 2), "chksum": "x"}
            sections += [row, {**row, "sec_nm": f"{name.upper()}_4A"}] if name == "b2b" else [row]
        for name in EXTRA:
            if held.get(name):
                sections.append({"sec_nm": name.upper(), "ttl_rec": len(held[name]), "ttl_val": 1, "chksum": "x"})
        return ok({"chksum": "whole", "newSumFlag": True, "smryTyp": "L", "sec_sum": sections})

    def _evc(self, _period, params: dict, body: dict) -> dict:
        assert params["gstr"] in ("gstr-1", "gstr-3b", "gstr-9") and len(params) == 1
        if body["pan"] != self.pan:
            return no("OTP0010", "User does not have authorized signatory for Given Pan number and GSTIN")
        return ok()

    def _file(self, period: str, params: dict, body: dict) -> dict:
        assert params["pan"] == self.pan and body["ret_period"] == period and body["gstin"]
        if params["otp"] != OTP:
            return no("AUTH4034", "Invalid OTP")
        if period in self.filed:
            return no("RT_FIL_02", "GSTR1 is already filed")
        if body.get("isnil") != "Y":
            assert body["chksum"] == "whole" and body["sec_sum"] and body["newSumFlag"] is True
            if not self.saved.get(period):
                return no("RT_FIL_10", "Please submit the invoices before filing")
        self.filed[period] = {"arn": f"AA27{period}000001Z", "ret_prd": period, "mof": "ONLINE", "dof": "11-11-2025", "rtntype": "GSTR1", "status": "Filed", "valid": "Y"}
        return ok({"ack_num": self.filed[period]["arn"]})

    # -- what the portal knows about the taxpayer
    def _three_b(self, period: str, _params, _body) -> dict:
        if period not in self.filed:
            return no("RT-R3BQ1004", "You have not filed GSTR-1 of the selected tax period. Please file the same to enable filing of GSTR-3B.")
        if period in self.saved_3b:
            return ok(self.saved_3b[period])
        return ok({"ret_period": period, "sup_details": self.three_b.get(period, {})})

    def _save_3b(self, period: str, _params, body: dict) -> dict:
        if period not in self.filed:
            return no("RT-R3BQ1004", "You have not filed GSTR-1 of the selected tax period. Please file the same to enable filing of GSTR-3B.")
        if period in self.three_b or self.saved_3b.get(period, {}).get("tx_pmt", {}).get("pdcash"):
            return no("RET13510", "Liability is already offset. The return cannot be changed.")
        sup, itc, eco = body["sup_details"], body["itc_elg"], body["eco_dtls"]
        assert body["ret_period"] == period and [r["ty"] for r in itc["itc_avl"]] == ["IMPG", "IMPS", "ISRC", "ISD", "OTH"], body
        for c in HEADS.values():
            assert abs(sum(r[c] for r in itc["itc_avl"]) - sum(r[c] for r in itc["itc_rev"]) - itc["itc_net"][c]) < 0.01, c
        interest = body["intr_ltfee"]["intr_details"]
        rows = []
        for kind, desc, parts in ((30002, "Other than Reverse Charge", (sup["osup_det"], sup["osup_zero"])), (30003, "Reverse Charge", (sup["isup_rev"], eco["eco_sup"]))):
            row = {h: {"tx": round(sum(p.get(c, 0) for p in parts), 2), "intr": interest[c] if kind == 30002 else 0, **({"fee": 0} if h in ("cgst", "sgst") else {})} for h, c in HEADS.items()}
            rows.append({"trans_typ": kind, "tran_desc": desc, "liab_ldg_id": 77, **row})
        tax = {"tx_py": rows, "net_tax_pay": rows}
        if any(self.below.values()):
            off = {h: min(self.below.get(h, 0), max(rows[0][h]["tx"], 0)) for h in HEADS}
            tax["adjnegliab"] = [{"trans_typ": 30002, "tran_desc": "Other than Reverse Charge", **{h: {"tx": v, "intr": 0} for h, v in off.items()}}]
            tax["net_tax_pay"] = [{**rows[0], **{h: {**rows[0][h], "tx": rows[0][h]["tx"] - off[h]} for h in HEADS}}, rows[1]]
        self.saved_3b[period] = {**body, "tx_pmt": tax}
        return self._ask("SAVE", {"status_cd": "P"})

    def _validate_3b(self, period: str, _params, body: dict) -> dict:
        return ok({"gstin": body["gstin"], "ret_period": period, "isValid": "Y", **({"isValid": "N", **self.not_valid} if self.not_valid else {})})

    def _balances(self, _period, _params, _body) -> dict:
        return ok({"cash_bal": self.cash, "itc_bal": {f"{h}_bal": v for h, v in self.credit.items()}, "itc_blck_bal": {f"{h}_blck_bal": 0 for h in HEADS}})

    def _offset(self, period: str, _params, body: dict) -> dict:
        """Takes credit and cash that together are exactly what is due, and only what the ledgers hold."""
        held = self.saved_3b[period]
        assert not held["tx_pmt"].get("pdcash"), "paid twice"
        assert all(r["liab_ldg_id"] == 0 for r in (*body["pdcash"], *body["nettaxpay"], *([body["pditc"]] if "pditc" in body else [])))
        letter, used = {"igst": "i", "cgst": "c", "sgst": "s", "cess": "cs"}, body.get("pditc") or {}
        cash = {row["trans_typ"]: row for row in body["pdcash"]}
        spent = {h: {"tx": 0, "intr": 0, "fee": 0} for h in HEADS}
        for due in held["tx_pmt"]["net_tax_pay"]:
            for h, short in letter.items():
                row = cash.get(due["trans_typ"], {})
                from_credit = sum(v for k, v in used.items() if k.startswith(f"{short}_pd")) if due["trans_typ"] == 30002 else 0
                for minor, name in (("tx", f"{short}pd"), ("intr", f"{short}_intrpd"), ("fee", f"{short}_lfeepd")):
                    paid = row.get(name, 0)
                    if abs(paid + (from_credit if minor == "tx" else 0) - max(due[h].get(minor, 0), 0)) > 0.001:
                        return no("RT-3BAS1070", "Liabilities should be completely paid off. Please make sure paid amounts are equal to the total liabilities.")
                    spent[h][minor] += paid
        told = {r["trans_typ"]: r for r in body["nettaxpay"]}
        for due in held["tx_pmt"]["net_tax_pay"]:
            if any(v for h in HEADS for v in due[h].values()):
                assert all(told[due["trans_typ"]][h][m] == v for h in HEADS for m, v in due[h].items()), "not the portal's own net tax"
        earlier = {r["trans_typ"]: {h: r[f"{s}pd"] for h, s in letter.items()} for r in body.get("pdnls", [])}
        if earlier != {r["trans_typ"]: {h: r[h]["tx"] for h in HEADS} for r in held["tx_pmt"].get("adjnegliab", []) if any(r[h]["tx"] for h in HEADS)}:
            return no("RT-3BAS1070", "PARTIAL/EXCESS payment is not allowed.")
        net = held["itc_elg"]["itc_net"]
        took = {h: sum(v for k, v in used.items() if "_pd" in k and k.split("_pd")[1] == letter[h]) for h in HEADS}
        left = {h: self.credit[h] + net[c] - took[h] for h, c in HEADS.items()}
        if any(v < 0 for v in left.values()) or any(spent[h][m] > self.cash[h][m] for h in HEADS for m in spent[h]):
            return no("RT-3BAS1009", "Insufficient balance in ledger.")
        assert not (left["igst"] and any(used.get(k) for k in ("c_pdc", "s_pds"))), "IGST credit must be used up first"
        self.credit = left
        for h in HEADS:
            due = next(r for r in held["tx_pmt"]["net_tax_pay"] if r["trans_typ"] == 30002)[h]["tx"]
            self.below[h] = self.below.get(h, 0) - earlier.get(30002, {}).get(h, 0) + max(-due, 0)
            for minor, amount in spent[h].items():
                self.cash[h][minor] -= amount
        held["tx_pmt"] |= {"pdcash": body["pdcash"] or [{"trans_typ": 30002, "ipd": 0}], "pditc": used}
        return ok({"message": "Payment of tax successfully done"})

    def _breakup_3b(self, period: str, _params, body: dict) -> dict:
        assert self.saved_3b[period]["tx_pmt"].get("pdcash"), "asked before the tax was paid"
        assert all(re.fullmatch(r"(0[1-9]|1[012])20\d\d", r["ret_period"]) and set(r["liability"]) == set(HEADS.values()) for r in body["breakup"]), body
        self.breakups[period] = body["breakup"]
        return ok({"reference_id": str(uuid.uuid4())})

    def _cash_ledger(self, _where, params: dict, _body) -> dict:
        assert set(params) == {"from", "to"} and all(re.fullmatch(r"\d\d/\d\d/\d{4}", v) for v in params.values())
        return ok({"tr": self.cash_lines})

    def _file_3b(self, period: str, params: dict, body: dict) -> dict:
        assert params["pan"] == self.pan and body["ret_period"] == period and body["gstin"]
        if params["otp"] != OTP:
            return no("AUTH4034", "Invalid OTP")
        if body.get("isnil") != "Y":
            tax = body["tx_pmt"]
            assert all(r["trans_desc"] in ("Other than reverse charge", "Reverse charge") and "tran_desc" not in r for r in tax["net_tax_pay"]), tax
            if int(period[2:] + period[:2]) >= 202602 and period not in self.breakups:
                return no("RET13599", "Please confirm the Tax Liability Breakup before filing.")
            if not tax.get("pdcash") and any(v for r in tax["net_tax_pay"] for h in HEADS for v in r[h].values()):
                return no("RET13506", "Please offset the liability before filing.")
        self.three_b[period] = body.get("sup_details") or {}
        return ok({"ack_num": f"AB27{period}000002Z"})

    # -- the annual return
    def _year_of(self, params: dict) -> dict:
        assert re.fullmatch(r"FY \d{4}-\d\d", params["financial_year"])
        return self.nine.setdefault(params["financial_year"][3:], {})

    def _auto_9(self, _where, params: dict, _body) -> dict:
        return ok(self._year_of(params).get("auto", {}))

    def _hsn_9(self, _where, params: dict, _body) -> dict:
        rows = self._year_of(params).get("hsn", [])
        return ok({"hsn": [{"form": "GSTR-1", "hsn_monthly_data": [{"rtn_prd": "052025", "hsn_data": rows}]}]})

    def _held_9(self, _where, params: dict, _body) -> dict:
        fee = self._year_of(params).get("fee", 0) if f"9:03{int(params['financial_year'][3:7]) + 1}" in self.ready else 0  # worked out by making it ready
        owed = {"tx": 0, "intr": 0, "pen": 0, "fee": fee, "oth": 0, "tot": fee}
        return ok({"isnil": "N", "tax_pay": [{"sgst": owed, "cgst": owed, "liab_id": 0, "trancd": 30002}], **self._year_of(params).get("saved", {}), "table9": {"chksum": "x", **self._year_of(params).get("saved", {}).get("table9", {})}})

    def _save_9(self, _where, params: dict, body: dict) -> dict:
        assert all(table["flag"] == "A" for name, table in body.items() if name.startswith("table"))
        self._year_of(params)["saved"] = body
        return self._ask("SAVE", {"status_cd": "P"})

    def _proceed_9(self, period: str, _params, body: dict) -> dict:
        assert body["ret_period"] == period == f"03{period[2:]}" and body["gstin"]
        self.ready.add(f"9:{period}")
        return self._ask("PROCEED", {"status_cd": "P"})

    def _file_9(self, _where, params: dict, body: dict) -> dict:
        assert params["pan"] == self.pan and body["isnil"] in ("Y", "N") and body["fp"] and body["gstin"]
        if f"9:{body['fp']}" not in self.ready:
            return no("RET00014", "Return Form is not in ready to be filed status")
        if params["otp"] != OTP:
            return no("AUTH4034", "Invalid OTP")
        fee, offset = self._year_of(params).get("fee", 0), body.get("offset") or [{"cgst": {"fee": 0}, "sgst": {"fee": 0}}]
        if fee and body["isnil"] == "Y":
            return no("RET13610", "Late fee is applicable. Nil return cannot be filed.")
        if any(offset[0][h]["fee"] != fee for h in ("cgst", "sgst")):
            return no("RET13611", "Please offset the late fee.")
        for h in ("cgst", "sgst"):
            assert self.cash[h]["fee"] >= fee
            self.cash[h]["fee"] -= fee
        self._year_of(params)["filed"] = body["fp"]
        return ok({"ack_num": f"AC27{body['fp']}000003Z"})

    def _worked_out(self, period: str, _params, _body) -> dict:
        if period not in self.filed:
            return no("RT-R3BQ1004", "You have not filed GSTR-1 of the selected tax period. Please file the same to enable filing of GSTR-3B.")
        rows = {key: {"det": {}, "subtotal": figures} for key, figures in self.worked_out.get(period, {}).items()}
        return ok({"r3bautopop": {"r1fildt": "11-11-2025", "liabitc": {"ret_period": period, "sup_details": rows}}})

    def _track(self, period: str, params: dict, _body) -> dict:
        if params == {"return_type": "gstr-3b"}:
            row = {"arn": f"AB27{period}000002Z", "ret_prd": period, "dof": f"20-{int(period[:2]) % 12 + 1:02d}-{int(period[2:]) + (period[:2] == '12')}", "rtntype": "GSTR3B", "status": "Filed", "valid": "Y"}
            return ok({"EFiledlist": [row] if period in self.three_b else []})
        if params == {"return_type": "gstr-9"}:
            row = {"arn": f"AC27{period}000003Z", "ret_prd": period, "dof": "20-12-2025", "rtntype": "GSTR9", "status": "Filed", "valid": "Y"}
            return ok({"EFiledlist": [row] if any(y.get("filed") == period for y in self.nine.values()) else []})
        assert params == {"return_type": "gstr-1"}
        return ok({"EFiledlist": [self.filed[period]] if period in self.filed else []})

    def _pref(self, _period, params: dict, _body) -> dict:
        assert re.fullmatch(r"FY \d{4}-\d\d", params["financial_year"])
        return ok({"response": [{"quarter": f"Q{n}", "preference": self.preference} for n in (1, 2, 3, 4)]})

    def _aato(self, _period, params: dict, _body) -> dict:
        assert re.fullmatch(r"FY \d{4}-\d\d", params["financial_year"])
        return ok({"estpanto": self.turnover, "finalpanto": self.turnover})
