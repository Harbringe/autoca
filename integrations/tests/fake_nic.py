"""A stand-in for NIC's e-invoice register and e-way bill system, as Sandbox passes them on. Part of ``fake_sandbox``.

``fail`` makes one call go wrong, by step: an answer to give, or "lost": do it, but never answer.
"""

from __future__ import annotations

import base64
import datetime
import hashlib
import json
import re

from integrations.sandbox_client import SandboxError

SLASHES = "%d/%m/%Y %I:%M:%S %p"
DASHES = "%Y-%m-%d %H:%M:%S"
_IRN, _NO = r"/e-invoice/tax-payer/invoice/(\w{64})", r"/e-way-bill/consignor/bill/(\d+)"
STEPS = (
    ("POST", r"/e-invoice/tax-payer/authenticate", "sign_in"), ("POST", r"/e-way-bill/tax-payer/authenticate", "sign_in_eway"),
    ("POST", r"/e-invoice/tax-payer/invoice", "register"), ("GET", r"/e-invoice/tax-payer/invoice", "find"),
    ("GET", _IRN, "by_irn"), ("POST", f"{_IRN}/cancel", "cancel"), ("POST", f"{_IRN}/e-way-bill", "eway_irn"), ("GET", f"{_IRN}/e-way-bill", "eway_of"),
    ("POST", r"/e-invoice/pdf/generate", "pdf"), ("POST", r"/e-way-bill/consignor/bill", "eway"), ("GET", r"/e-way-bill/consignor/bill", "find_eway"),
    ("GET", r"/e-way-bill/tax-payer/bill/(\d+)", "eway_by_no"), ("GET", r"/e-way-bill/tax-payer/bill/(\d+)/pdf/generate", "eway_pdf"),
    ("POST", f"{_NO}/cancel", "eway_cancel"), ("POST", f"{_NO}/extend", "eway_extend"), ("PUT", f"{_NO}/vehicle", "eway_vehicle"),
    ("PUT", f"{_NO}/transporter", "eway_transporter"), ("POST", r"/e-way-bill/consignor/consolidated-bill", "trip"),
    ("GET", r"/e-way-bill/consignor/consolidated-bill/(\d+)", "trip_by_no"), ("POST", r"/e-way-bill/consignor/consolidated-bill/(\d+)/regenerate", "trip_again"), ("GET", r"/e-way-bill/tax-payer/error-list", "errors"),
)


def yes(data: dict) -> dict:
    return {"code": 200, "data": {"Status": 1, "Data": data, "ErrorDetails": None, "InfoDtls": None}}


def refuse(code: str, words: str) -> dict:
    return {"code": 200, "data": {"Status": 0, "Data": None, "ErrorDetails": [{"ErrorCode": code, "ErrorMessage": words}]}}


def eway_yes(data: dict) -> dict:
    return {"code": 200, "data": {"status": "1", "data": data}}


def eway_refuse(code: str) -> dict:
    return {"code": 200, "data": {"status": "0", "error": {"errorCodes": f"{code},"}, "info": ""}}


class FakeNic:
    USERNAME, PASSWORD = "API_demo", "made-up-for-tests"

    def __init__(self):
        self.invoices: dict[str, dict] = {}
        self.eways: dict[str, dict] = {}
        self.trips: dict[str, dict] = {}
        self.sessions, self.ended = 0, set()
        self.now = datetime.datetime.now(datetime.timezone(datetime.timedelta(hours=5, minutes=30)))
        self.fail: dict[str, object] = {}
        self.calls: list[tuple] = []

    def send(self, method: str, path: str, *, headers: dict, body: dict | None, params: dict | None) -> dict:
        assert headers.get("x-source") == "primary"
        rest = path.removeprefix("/gst/compliance")
        step, where = next(((s, m.groups() or ("",)) for verb, pattern, s in STEPS if verb == method and (m := re.fullmatch(pattern, rest))), ("", ()))
        if not step:
            raise SandboxError("Not Found", status=404)
        self.calls.append((step, body, params))
        if step in ("sign_in", "sign_in_eway", "pdf"):
            assert headers["authorization"] == "app"
        elif not headers["authorization"].startswith("nic-") or headers["authorization"] in self.ended:
            return eway_refuse("105") if rest.startswith("/e-way-bill") else refuse("1005", "Invalid Token")
        told = self.fail.pop(step, None)
        if isinstance(told, dict):
            return told
        answer = getattr(self, f"_{step}")(*where, params or {}, body or {})
        if told == "lost":
            raise SandboxError("Could not reach Sandbox (TimeoutError).")
        return answer

    # -- signing in
    def _right(self, body: dict) -> bool:
        return (body["username"], body["password"]) == (self.USERNAME, self.PASSWORD)

    def _sign_in(self, _where, _params, body):
        return self._session() if self._right(body) else refuse("3028", "Invalid credentials")

    def _sign_in_eway(self, _where, _params, body):
        return self._session() if self._right(body) else eway_refuse("108")

    def _session(self):
        self.sessions += 1
        return {"code": 200, "data": {"Status": 1, "access_token": f"nic-{self.sessions}", "expiry": int((self.now.timestamp() + 6 * 3600) * 1000)}}

    # -- e-invoices
    @staticmethod
    def told(held: dict) -> dict:
        body = base64.urlsafe_b64encode(json.dumps({"data": json.dumps(held["invoice"]), "iss": "NIC"}).encode()).decode().rstrip("=")
        return {"Irn": held["irn"], "AckNo": held["ack"], "AckDt": held["at"], "SignedInvoice": f"h.{body}.s", "SignedQRCode": "h.q.s", "Status": held["status"]}

    def _register(self, _where, _params, body):
        assert all(isinstance(body[who]["Pin"], int) for who in ("SellerDtls", "BuyerDtls"))
        assert body["Version"] == "1.1" and body["ValDtls"]["TotInvVal"] > 0 and all(i["HsnCd"] for i in body["ItemList"])
        doc = body["DocDtls"]
        irn = hashlib.sha256(f"{body['SellerDtls']['Gstin']}{doc}".encode()).hexdigest()
        if held := self.invoices.get(irn):
            return refuse("2278", "IRN is already generated and is cancelled") if held["status"] == "CNL" else refuse("2150", "Duplicate IRN")
        self.invoices[irn] = {"irn": irn, "ack": 112410188589976, "at": self.now.strftime(DASHES), "invoice": body, "status": "ACT"}
        return yes(self.told(self.invoices[irn]))

    def _find(self, _where, params, _body):
        doc = {"Typ": params["document_type"], "No": params["document_number"], "Dt": params["document_date"]}
        found = next((h for h in self.invoices.values() if h["invoice"]["DocDtls"] == doc), None)
        return yes(self.told(found)) if found else refuse("2148", "Requested IRN data is not available")

    def _by_irn(self, irn, _params, _body):
        return yes(self.told(self.invoices[irn])) if irn in self.invoices else refuse("2148", "Requested IRN data is not available")

    def _moving(self, irn) -> dict | None:
        return next((e for e in self.eways.values() if e.get("irn") == irn and e["status"] == "ACT"), None)

    def _cancel(self, irn, _params, body):
        assert body["Irn"] == irn and body["CnlRsn"] in "1234" and body["CnlRem"]
        if self._moving(irn):
            return refuse("2230", "This IRN cannot be cancelled because e-way bill has been generated")
        self.invoices[irn]["status"] = "CNL"
        return yes({"Irn": irn, "CancelDate": self.now.strftime(DASHES)})

    def _pdf(self, _where, _params, body):
        assert body["signed_invoice"] and body["signed_qr_code"]
        return {"code": 200, "data": {"e-invoice_pdf_url": "https://files.example/einvoice.pdf"}}

    # -- e-way bills
    def _make(self, held: dict, moving: bool) -> dict:
        number = str(171010000000 + len(self.eways))
        self.eways[number] = {"no": number, "status": "ACT", "until": self.now + datetime.timedelta(days=1) if moving else None, **held}
        return self.eways[number]

    def _eway_irn(self, irn, _params, body):
        assert isinstance(body["Distance"], int)
        if self._moving(irn):
            return refuse("4002", "EwayBill is already generated for this IRN")
        self._make({"irn": irn, "body": body}, "VehNo" in body)
        return self._eway_of(irn, {}, {})

    def _eway_of(self, irn, _params, _body):
        made = self._moving(irn)
        if not made:
            return refuse("4005", "Eway Bill details are not found")
        return yes({"EwbNo": int(made["no"]), "EwbDt": self.now.strftime(DASHES), "EwbValidTill": made["until"].strftime(DASHES) if made["until"] else None})

    def _eway(self, _where, _params, body):
        assert all(isinstance(body[name], str) for name in ("subSupplyType", "transDistance"))
        assert isinstance(body["fromPincode"], int) and isinstance(body["toPincode"], int) and body["transactionType"] == 1
        assert body["docType"] in ("INV", "CHL", "BIL", "BOE", "OTH") and body["supplyType"] in "OI" and (body["subSupplyType"] != "8" or body["subSupplyDesc"])
        if body["userGstin" if "userGstin" in body else ("fromGstin" if body["supplyType"] == "O" else "toGstin")] == "URP":
            return eway_refuse("359")
        return eway_yes(self._seen(self._make({"body": body}, "vehicleNo" in body)) | {"alert": ""})

    def _seen(self, made: dict) -> dict:
        until = made["until"].strftime(SLASHES) if made["until"] else ""
        return {"ewayBillNo": int(made["no"]), "ewayBillDate": self.now.strftime(SLASHES), "validUpto": until, "status": made["status"]}

    def _find_eway(self, _where, params, _body):
        made = next((e for e in self.eways.values() if e["body"].get("docNo") == params["document_number"]), None)
        return eway_yes(self._seen(made)) if made else eway_refuse("325")

    def _eway_by_no(self, number, _params, _body):
        return eway_yes(self._seen(self.eways[number]))

    def _eway_pdf(self, _number, _params, _body):
        return {"code": 200, "data": {"e-way-bill_pdf_url": "https://files.example/eway.pdf"}}

    def _eway_cancel(self, number, _params, body):
        assert body["ewbNo"] == int(number) and isinstance(body["cancelRsnCode"], int)
        self.eways[number]["status"] = "CNL"
        return eway_yes({"ewayBillNo": number, "cancelDate": self.now.strftime(SLASHES)})

    def _longer(self, number, body, days):
        self.eways[number] |= {"changed": body, "until": self.now + datetime.timedelta(days=days)}
        return eway_yes({"validUpto": self.eways[number]["until"].strftime(SLASHES)})

    def _eway_vehicle(self, number, _params, body):
        return self._longer(number, body, 1)

    def _eway_extend(self, number, _params, body):
        return self._longer(number, body, 3)

    def _eway_transporter(self, number, _params, body):
        self.eways[number]["changed"] = body
        return eway_yes({"ewayBillNo": number, "transporterId": body["transporterId"]})

    def _trip_kept(self, bills: list[str], body: dict) -> str:
        number = str(2210011690 + len(self.trips))
        self.trips[number] = {"bills": bills, "body": body}
        return number

    def _trip(self, _where, _params, body):
        assert set(body) == {"fromPlace", "fromState", "vehicleNo", "transMode", "transDocNo", "transDocDate", "tripSheetEwbBills"} and isinstance(body["fromState"], int)
        assert all(isinstance(b["ewbNo"], int) for b in body["tripSheetEwbBills"])
        bills = [str(b["ewbNo"]) for b in body["tripSheetEwbBills"]]
        if any(b not in self.eways for b in bills):
            return eway_refuse("650")
        return eway_yes({"cEwbNo": self._trip_kept(bills, body), "cEwbDate": self.now.strftime(SLASHES)})

    def _trip_by_no(self, number, _params, _body):
        if number not in self.trips:
            return eway_refuse("325")
        trip = self.trips[number]
        rows = [{"ewbNo": int(n), "docNo": self.eways[n]["body"].get("docNo"), "status": self.eways[n]["status"], "totInvValue": 708.5, "validUpto": ""} for n in trip["bills"]]
        return eway_yes({"status": "ACT", "fromPlace": trip["body"]["fromPlace"], "vehicleNo": trip["body"]["vehicleNo"], "tripSheetEwbBills": rows})

    def _trip_again(self, number, _params, body):
        assert body["tripSheetNo"] == int(number) and body["reasonCode"] in "123" and body["reasonRem"]
        if number not in self.trips:
            return eway_refuse("392")
        return eway_yes({"tripSheetNo": int(self._trip_kept(self.trips[number]["bills"], body))})

    def _errors(self, _where, _params, _body):
        return {"code": 200, "data": {"data": [{"errorCode": "325", "errorDesc": "Could not retrieve data"}]}}
