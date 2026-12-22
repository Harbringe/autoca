"""The e-invoice register (IRP) and the e-way bill system, both NIC's, through Sandbox. Endpoints are from Sandbox's published API reference.

A taxpayer signs in here with an API user it made on NIC's own site, not with the GST portal's OTP. One session serves both systems for the same
GSTIN. Everything goes to NIC1 (``x-source: primary``): a document made on one of NIC's two servers can only be changed there.
"""

from __future__ import annotations

import datetime
import re

from integrations.sandbox_client import SandboxClient, SandboxError

SOURCE = {"x-source": "primary"}
EINVOICE = "/gst/compliance/e-invoice/tax-payer"
EWAYBILL = "/gst/compliance/e-way-bill"
IST = datetime.timezone(datetime.timedelta(hours=5, minutes=30))
#: NIC's answers that mean the session is over, by system.
_ENDED = {"1005", "1004"}, {"105", "106", "238"}
#: Already registered: (active, cancelled).
DUPLICATE, DUPLICATE_CANCELLED = "2150", "2278"
#: The e-way bill system answers with bare numbers. The ones a person can act on; its own list has the rest.
_EWAY_WORDS = {
    "108": "The username or password is not right.", "212": "The buyer's GSTIN is not valid.", "312": "This e-way bill is already cancelled.",
    "315": "An e-way bill can be cancelled only within 24 hours.", "382": "The validity can be extended only from 8 hours before it ends to 8 hours after.",
    "325": "NIC has nothing under that number.", "387": "There is already a vehicle update for this consolidated bill, or it is not yours to change.",
    "392": "That consolidated e-way bill number is not valid.", "650": "Only the sender or the transporter of the goods can consolidate these e-way bills.",
    "604": "An e-way bill is already made for this document.", "702": "The distance between the two pincodes is too high or too low.",
}


class NicError(RuntimeError):
    """NIC refused, or could not be reached. ``code`` is its own number; ``lost`` when it is not known what became of the request."""

    def __init__(self, message: str, *, code: str = "", lost: bool = False):
        super().__init__(message)
        self.code, self.lost = code, lost


class NicSessionEnded(NicError):
    pass


def moment(text) -> datetime.datetime | None:
    """NIC writes Indian time in several ways: 2024-02-22 17:42:00, 01/05/2024 07:00:00 PM, and (its own slip) 21/05/2024 23:59:00 PM."""
    text = str(text or "").strip()
    if re.search(r" (1[3-9]|2\d):", text):
        text = re.sub(r"\s*[AP]M$", "", text)
    for pattern in ("%Y-%m-%d %H:%M:%S", "%d/%m/%Y %I:%M:%S %p", "%d/%m/%Y %H:%M:%S"):
        try:
            return datetime.datetime.strptime(text, pattern).replace(tzinfo=IST)
        except ValueError:
            continue
    return None


class SandboxNic:
    def __init__(self, client: SandboxClient):
        self.client = client

    def _call(self, *args, **kwargs) -> dict:
        try:
            return self.client.call(*args, headers=SOURCE, **kwargs)
        except SandboxError as exc:
            if exc.status in (401, 403) and kwargs.get("token"):
                raise NicSessionEnded("The session with NIC has ended.") from exc
            # With no answer, or a fault on the way, the request may still have been carried out.
            raise NicError(str(exc), lost=exc.status == 0 or exc.status >= 500) from exc

    # -- signing in

    def sign_in(self, system: str, username: str, password: str, gstin: str) -> tuple[str, datetime.datetime]:
        """A session token and when it ends."""
        path, params = (f"{EINVOICE}/authenticate", {"force": "true"}) if system == "EINVOICE" else (f"{EWAYBILL}/tax-payer/authenticate", None)
        reply = self._call("POST", path, body={"username": username, "password": password, "gstin": gstin}, params=params)
        data = reply.get("data") or {}
        if not data.get("access_token"):
            (self._einvoice if system == "EINVOICE" else self._eway)(reply)
            raise NicError("NIC did not open a session.")
        ends = data.get("expiry")
        until = datetime.datetime.fromtimestamp(int(ends) / 1000, datetime.UTC) if ends else datetime.datetime.now(datetime.UTC) + datetime.timedelta(hours=5)
        return str(data["access_token"]), until

    # -- answers

    def _einvoice(self, reply: dict) -> dict:
        data = reply.get("data") or {}
        errors = data.get("ErrorDetails") or []
        if errors or not data.get("Status"):
            code = str((errors[0] if errors else {}).get("ErrorCode") or "")
            words = " ".join(f"{str(e.get('ErrorMessage')).rstrip('.')} ({e.get('ErrorCode')})." for e in errors) or "NIC refused without saying why."
            raise (NicSessionEnded if code in _ENDED[0] else NicError)(words, code=code)
        return data.get("Data") or {}

    def _eway(self, reply: dict, token: str = "") -> dict:
        data = reply.get("data") or {}
        if str(data.get("status", data.get("Status"))) == "1":
            return data.get("data") or {}
        codes = re.findall(r"\d+", str((data.get("error") or {}).get("errorCodes") or ""))
        if set(codes) & _ENDED[1]:
            raise NicSessionEnded("The session with NIC has ended.", code=codes[0])
        listed = self._eway_list(token) if token and not set(codes) <= set(_EWAY_WORDS) else {}
        words = [f"{_EWAY_WORDS.get(c) or listed.get(c) or 'NIC refused.'} ({c})" for c in codes]
        more = str(data.get("info") or "").strip(" ,")
        raise NicError(" ".join([*words, more]).strip() or "NIC refused without saying why.", code=codes[0] if codes else "")

    def _eway_list(self, token: str) -> dict[str, str]:
        from django.core.cache import cache

        key = "nic-eway-error-list"
        if (known := cache.get(key)) is None:
            try:
                rows = (self._call("GET", f"{EWAYBILL}/tax-payer/error-list", token=token).get("data") or {}).get("data") or []
            except NicError:
                return {}
            known = {str(r.get("errorCode")): str(r.get("errorDesc")) for r in rows}
            cache.set(key, known, 7 * 24 * 3600)
        return known

    # -- e-invoices

    def register(self, token: str, invoice: dict) -> dict:
        """``{Irn, AckNo, AckDt, SignedInvoice, SignedQRCode, Status…}``."""
        return self._einvoice(self._call("POST", f"{EINVOICE}/invoice", token=token, body=invoice))

    def registered(self, token: str, kind: str, number: str, date: str) -> dict:
        """The same for a document already registered, by its type, number and date (dd/mm/yyyy)."""
        asked = {"document_type": kind, "document_number": number, "document_date": date}
        return self._einvoice(self._call("GET", f"{EINVOICE}/invoice", token=token, params=asked))

    def by_irn(self, token: str, irn: str) -> dict:
        return self._einvoice(self._call("GET", f"{EINVOICE}/invoice/{irn}", token=token))

    def cancel_irn(self, token: str, irn: str, reason: str, remark: str) -> dict:
        return self._einvoice(self._call("POST", f"{EINVOICE}/invoice/{irn}/cancel", token=token, body={"Irn": irn, "CnlRsn": reason, "CnlRem": remark}))

    def eway_for_irn(self, token: str, irn: str, transport: dict) -> dict:
        """``{EwbNo, EwbDt, EwbValidTill}``."""
        return self._einvoice(self._call("POST", f"{EINVOICE}/invoice/{irn}/e-way-bill", token=token, body={"Irn": irn, **transport}))

    def eway_of_irn(self, token: str, irn: str) -> dict:
        return self._einvoice(self._call("GET", f"{EINVOICE}/invoice/{irn}/e-way-bill", token=token))

    def einvoice_pdf(self, irn: str, signed_invoice: str, signed_qr: str) -> str:
        """A link, good for a short while, to the printed e-invoice. Made from the signed copies, so it needs no session with NIC."""
        body = {"@entity": "in.co.sandbox.gst.compliance.e-invoice.pdf.request", "irn": irn, "signed_invoice": signed_invoice, "signed_qr_code": signed_qr}
        return self._link(self._call("POST", "/gst/compliance/e-invoice/pdf/generate", body=body), "e-invoice_pdf_url")

    @staticmethod
    def _link(reply: dict, name: str) -> str:
        link = str((reply.get("data") or {}).get(name) or "")
        if not link.startswith("https://"):
            raise NicError("The PDF could not be made.")
        return link

    # -- e-way bills

    def eway(self, token: str, bill: dict) -> dict:
        """``{ewayBillNo, ewayBillDate, validUpto, alert}``."""
        return self._eway(self._call("POST", f"{EWAYBILL}/consignor/bill", token=token, body=bill), token)

    def eway_of_document(self, token: str, kind: str, number: str) -> dict:
        return self._eway(self._call("GET", f"{EWAYBILL}/consignor/bill", token=token, params={"document_type": kind, "document_number": number}), token)

    def eway_by_number(self, token: str, number: str) -> dict:
        return self._eway(self._call("GET", f"{EWAYBILL}/tax-payer/bill/{number}", token=token), token)

    def change_eway(self, token: str, number: str, what: str, body: dict) -> dict:
        """``what``: "cancel", "extend", "vehicle" or "transporter"."""
        method = "POST" if what in ("cancel", "extend") else "PUT"
        return self._eway(self._call(method, f"{EWAYBILL}/consignor/bill/{number}/{what}", token=token, body={"ewbNo": int(number), **body}), token)

    def consolidate(self, token: str, trip: dict) -> dict:
        """Several e-way bills in one vehicle: ``{cEwbNo, cEwbDate}``."""
        return self._eway(self._call("POST", f"{EWAYBILL}/consignor/consolidated-bill", token=token, body=trip), token)

    def consolidated(self, token: str, number: str) -> dict:
        """``{tripSheetEwbBills, vehicleNo, status…}``."""
        return self._eway(self._call("GET", f"{EWAYBILL}/consignor/consolidated-bill/{number}", token=token), token)

    def reconsolidate(self, token: str, number: str, trip: dict) -> dict:
        """The same e-way bills in another vehicle, under a new number: ``{tripSheetNo}``."""
        body = {"tripSheetNo": int(number), **trip}
        return self._eway(self._call("POST", f"{EWAYBILL}/consignor/consolidated-bill/{number}/regenerate", token=token, body=body), token)

    def eway_pdf(self, token: str, number: str) -> str:
        reply = self._call("GET", f"{EWAYBILL}/tax-payer/bill/{number}/pdf/generate", token=token)
        if (reply.get("data") or {}).get("error"):
            self._eway(reply, token)
        return self._link(reply, "e-way-bill_pdf_url")


def get_nic() -> SandboxNic | None:
    """NIC through the same Sandbox account as the GST portal; None on a server that has no provider."""
    from integrations.gstportal.sandbox import SandboxGstPortal
    from integrations.registry import get_gstportal

    portal = get_gstportal()
    return SandboxNic(portal.client) if isinstance(portal, SandboxGstPortal) else None
