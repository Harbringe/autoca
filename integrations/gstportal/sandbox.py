"""The GST portal through Sandbox (sandbox.co.in). Endpoints are from Sandbox's published API reference.

Two details the reference leaves open are handled defensively and are the first things to confirm on a real call in the test
environment: the month's format in the GSTR-2B path (sent as two digits) and where the page count sits when a return is split into
files (looked for as ``fc`` in the payload, else the single page is used).
"""

from __future__ import annotations

import datetime
import json
import re
import time

from integrations.sandbox_client import SandboxClient, SandboxError, provider_error

from .base import (
    GstPortal,
    PortalAlreadyFiled,
    PortalError,
    PortalNotReady,
    PortalSession,
    PortalSessionExpired,
)

NOT_READY = {"RET2B1023", "RET2B1016"}
ALREADY_FILED = {"AUTH117", "RT_FIL_02", "RET00009"}
ALREADY_READY = "RET00003"  # proceeding twice: the portal has the summary already
NO_RECORDS = {"RET11416", "RET11417", "RET13509", "RETWEB_04"}
NO_GSTR1_YET = {"RT-R3BQ1004"}  # asking after a GSTR-3B whose GSTR-1 is not filed
SESSION_ERRORS = {"AUTH4033", "AUTH403"}
SOURCE = "primary"  # the taxpayer's own GST portal login (Sandbox also offers "secondary")


def _expiry(data: dict) -> datetime.datetime:
    millis = data.get("session_expiry") or data.get("token_expiry")
    if millis:
        return datetime.datetime.fromtimestamp(int(millis) / 1000, datetime.UTC)
    return datetime.datetime.now(datetime.UTC) + datetime.timedelta(hours=5)


def _check(reply: dict, *, signing_in: bool = False) -> dict:
    """The inner ``data`` of an answer, or the right error. Failures often arrive as HTTP 200 with ``status_cd`` 0.

    While signing in there is no session to have ended, so a session-style code is the provider's own refusal and is shown as it is."""
    outer = reply.get("data") or {}
    error = provider_error(outer)
    code = error.get("error_cd")
    if code in NOT_READY:
        raise PortalNotReady(str(error.get("message") or "The portal has no GSTR-2B for that month yet."))
    if code in SESSION_ERRORS and not signing_in:
        raise PortalSessionExpired("The portal session has ended. Sign in again with a new OTP.")
    if code in ALREADY_FILED:
        raise PortalAlreadyFiled(str(error.get("message") or "The return is already filed."))
    if str(outer.get("status_cd", "1")) == "0" or error:
        raise PortalError(str(error.get("message") or "The portal refused the request."))
    return outer


class SandboxGstPortal(GstPortal):
    def __init__(self, api_key: str = "", api_secret: str = "", base_url: str = "", timeout: float = 60.0, **_ignored):
        self.client = SandboxClient(api_key, api_secret, base_url, timeout)

    def _call(self, *args, **kwargs) -> dict:
        # The reference calls x-source optional ("primary" by default), but the live service refuses a taxpayer call
        # without it: "Missing required request parameters: [x-source]" (HTTP 400, seen 2026-11-30).
        kwargs["headers"] = {"x-source": SOURCE, **(kwargs.get("headers") or {})}
        try:
            return self.client.call(*args, **kwargs)
        except SandboxError as exc:
            # Only a call made with the taxpayer's own token can find that session ended; for the application's calls a
            # 401 or 403 is the provider refusing us, and its own words are what a person needs.
            if exc.status in (401, 403) and kwargs.get("token"):
                raise PortalSessionExpired("The portal session has ended. Sign in again with a new OTP.") from exc
            detail = f" (HTTP {exc.status})" if exc.status else ""
            raise PortalError(f"{exc}{detail}") from exc

    def request_otp(self, gstin: str, username: str) -> None:
        _check(self._call("POST", "/gst/compliance/tax-payer/otp", body={"username": username, "gstin": gstin}), signing_in=True)

    def verify_otp(self, gstin: str, username: str, otp: str) -> PortalSession:
        otp = str(otp).strip()
        if not otp.isdigit():
            raise PortalError("The OTP is digits only.")
        # Sent as text, exactly as typed: as a number an OTP like 038747 lost its leading zero and the portal refused it
        # with AUTH4033 "Invalid Session" (seen live 2026-11-30). The reference types it as a string.
        reply = self._call("POST", "/gst/compliance/tax-payer/otp/verify", params={"otp": otp}, body={"username": username, "gstin": gstin})
        data = _check(reply, signing_in=True)
        if not data.get("access_token"):
            raise PortalError("The portal did not start a session.")
        return PortalSession(data["access_token"], _expiry(data))

    def refresh(self, token: str) -> PortalSession:
        data = _check(self._call("POST", "/gst/compliance/tax-payer/session/refresh", token=token))
        if not data.get("access_token"):
            raise PortalSessionExpired("The portal session could not be extended. Sign in again.")
        return PortalSession(data["access_token"], _expiry(data))

    def fetch_gstr2b(self, token: str, year: int, month: int) -> bytes:
        path = f"/gst/compliance/tax-payer/gstrs/gstr-2b/{year}/{month:02d}"
        try:
            first = _check(self._call("GET", path, token=token))
        except PortalError as exc:
            if "not applicable" in str(exc).lower():
                raise PortalNotReady(_not_applicable(year, month)) from exc
            raise
        middle = first.get("data") if isinstance(first.get("data"), dict) else {}
        body = dict(_return_of(first))
        if str(first.get("status_cd")) == "3":
            pages = int(first.get("fc") or middle.get("fc") or body.pop("fc", None) or 1)
            for number in range(1, pages + 1):
                time.sleep(0.2)
                more = _check(self._call("GET", path, token=token, params={"file_number": number}))
                _merge(body, _return_of(more))
        body.pop("fc", None)
        return json.dumps({"data": body}).encode()

    # -- GSTR-1. Paths, bodies and answers are from Sandbox's OpenAPI document (read 2026-12-19) and its two filing recipes; not yet
    # tried on a live call. Where its own examples disagree (the HSN keys, the GSTIN in the upload) the schema and recipe are followed.

    GSTR = "/gst/compliance/tax-payer/gstrs"
    SECTIONS = {"b2b": "b2b", "b2cl": "b2cl", "b2cs": "b2cs", "cdnr": "cdnr", "cdnur": "cdnur", "hsn": "hsn", "doc_issue": "doc-issue"}
    #: Read only when the return being sent has them. Paths that are not the table's own name.
    EXTRA_PATHS = {"txpd": "txp", "txpda": "txpa"}

    def save_gstr1(self, token: str, year: int, month: int, payload: dict) -> str:
        reply = self._call("POST", f"{self.GSTR}/gstr-1/{year}/{month:02d}", token=token, body=payload)
        return _reference(_check(reply))

    def return_status(self, token: str, year: int, month: int, reference: str) -> tuple[str, list[str]]:
        reply = self._call("GET", f"{self.GSTR}/{year}/{month:02d}/status", token=token, params={"reference_id": reference})
        data = _inner(_check(reply))
        state = {"P": "processed", "PE": "errors", "ER": "errors"}.get(str(data.get("status_cd")), "pending")
        if state != "errors":
            return state, []
        return state, _messages(data.get("error_report")) or ["The portal refused it without saying why. See the return on the portal."]

    def gstr1_sections(self, token: str, year: int, month: int, extra: tuple[str, ...] = ()) -> dict:
        return {name: self.gstr1_table(token, year, month, name) for name in (*self.SECTIONS, *extra)}

    def gstr1_table(self, token: str, year: int, month: int, name: str, form: str = "gstr-1") -> list | dict:
        """One table of the GSTR-1, or of its GSTR-1A. (Sandbox reads a GSTR-1A but has nothing that saves or files one.)"""
        path = self.SECTIONS.get(name) or self.EXTRA_PATHS.get(name, name)
        reply = self._call("GET", f"{self.GSTR}/{form}/{path}/{year}/{month:02d}", token=token)
        empty = {} if name in ("hsn", "doc_issue", "nil", "supeco", "supecoa", "ecom", "ecoma") else []
        if provider_error(reply.get("data") or {}).get("error_cd") in NO_RECORDS:
            return empty
        outer = _check(reply)
        if str(outer.get("status_cd", "1")) != "1":
            raise PortalError("The return is too large to read back here. Compare it on the portal.")
        held = _inner(outer)
        # Sandbox's own example answers the amended B2C table under the plain one's name.
        return held.get(name) or (None if name in self.SECTIONS else held.get(path) or held.get(name.removesuffix("a"))) or empty

    def proceed_gstr1(self, token: str, year: int, month: int, gstin: str, nil: bool = False) -> str:
        reply = self._call(
            "POST", f"{self.GSTR}/gstr-1/{year}/{month:02d}/new-proceed", token=token, params={"is_nil": "Y" if nil else "N"},
            body={"gstin": gstin, "ret_period": f"{month:02d}{year}"},
        )
        if provider_error(reply.get("data") or {}).get("error_cd") == ALREADY_READY:
            return ""
        return _reference(_check(reply))

    def gstr1_summary(self, token: str, year: int, month: int, form: str = "gstr-1") -> dict:
        asked = {"params": {"summary_type": "long"}} if form == "gstr-1" else {}
        reply = self._call("GET", f"{self.GSTR}/{form}/{year}/{month:02d}", token=token, **asked)
        if provider_error(reply.get("data") or {}).get("error_cd") in NO_RECORDS:
            return {}
        return _inner(_check(reply))

    def request_evc(self, token: str, pan: str, form: str) -> None:
        _check(self._call("POST", "/gst/compliance/tax-payer/evc/otp", token=token, params={"gstr": form}, body={"pan": pan}))

    def file_gstr1(self, token: str, year: int, month: int, pan: str, otp: str, summary: dict) -> str:
        wanted = ("gstin", "ret_period", "isnil") if summary.get("isnil") else ("gstin", "ret_period", "sec_sum", "chksum", "newSumFlag", "smryTyp")
        body = {key: summary[key] for key in wanted if key in summary}
        reply = self._call("POST", f"{self.GSTR}/gstr-1/{year}/{month:02d}/file", token=token, params={"pan": pan, "otp": otp}, body=body)
        return _acknowledged(reply)

    def reset_gstr1(self, token: str, year: int, month: int) -> str:
        return _reference(_check(self._call("POST", f"{self.GSTR}/gstr-1/{year}/{month:02d}/reset", token=token)))

    def filed_gstr1(self, token: str, year: int, month: int) -> dict | None:
        return self._filed(token, year, month, "gstr-1", ("GSTR1", "R1", "IFF"))

    def filed_gstr3b(self, token: str, year: int, month: int) -> dict | None:
        return self._filed(token, year, month, "gstr-3b", ("GSTR3B", "R3B"))

    def filed_gstr9(self, token: str, year: int, month: int) -> dict | None:
        return self._filed(token, year, month, "gstr-9", ("GSTR9", "R9"))

    def _filed(self, token: str, year: int, month: int, kind: str, forms: tuple[str, ...]) -> dict | None:
        reply = self._call("GET", f"{self.GSTR}/{year}/{month:02d}/track", token=token, params={"return_type": kind})
        if provider_error(reply.get("data") or {}).get("error_cd") in NO_RECORDS:
            return None
        for row in _inner(_check(reply)).get("EFiledlist") or []:
            form = re.sub(r"[^A-Z0-9]", "", str(row.get("rtntype") or "").upper())
            this = form in forms and str(row.get("ret_prd") or "") == f"{month:02d}{year}"
            if this and str(row.get("status") or "").lower() == "filed" and str(row.get("valid") or "Y").upper() == "Y":
                return {"ack_num": str(row.get("arn") or ""), "filed_on": _day(row.get("dof"))}
        return None

    def gstr3b(self, token: str, year: int, month: int) -> dict:
        return self._read_3b(token, f"{self.GSTR}/gstr-3b/{year}/{month:02d}")

    def gstr3b_from_gstr1(self, token: str, year: int, month: int) -> dict:
        held = self._read_3b(token, f"{self.GSTR}/gstr-3b/{year}/{month:02d}/auto-liability-calc")
        liability = (held.get("r3bautopop") or {}).get("liabitc") or {}
        return liability.get("sup_details") or {}

    def _read_3b(self, token: str, path: str) -> dict:
        reply = self._call("GET", path, token=token)
        if provider_error(reply.get("data") or {}).get("error_cd") in NO_RECORDS | NO_GSTR1_YET:
            return {}
        return _inner(_check(reply))

    def einvoice(self, token: str, irn: str) -> dict:
        return _inner(_inner(_check(self._call("GET", f"/gst/compliance/tax-payer/e-invoice/{irn}", token=token))))

    def save_gstr3b(self, token: str, year: int, month: int, payload: dict) -> str:
        return _reference(_check(self._call("POST", f"{self.GSTR}/gstr-3b/{year}/{month:02d}", token=token, body=payload)))

    def validate_gstr3b(self, token: str, year: int, month: int, payload: dict) -> dict:
        return _inner(_check(self._call("POST", f"{self.GSTR}/gstr-3b/{year}/{month:02d}/validate", token=token, body=payload)))

    def ledger_balances(self, token: str, year: int, month: int) -> dict:
        return _inner(_check(self._call("GET", f"/gst/compliance/tax-payer/ledgers/bal/{year}/{month:02d}", token=token)))

    def offset_gstr3b(self, token: str, year: int, month: int, payment: dict) -> None:
        _check(self._call("POST", f"{self.GSTR}/gstr-3b/{year}/{month:02d}/offset-liability", token=token, body=payment))

    def save_breakup_3b(self, token: str, year: int, month: int, breakup: list[dict]) -> None:
        _check(self._call("POST", f"{self.GSTR}/gstr-3b/{year}/{month:02d}/past-liability-breakup", token=token, body={"breakup": breakup}))

    def cash_ledger(self, token: str, start: datetime.date, end: datetime.date) -> list[dict]:
        """What went into and out of the cash ledger between two days, as the portal lists it."""
        dates = {"from": start.strftime("%d/%m/%Y"), "to": end.strftime("%d/%m/%Y")}
        reply = self._call("GET", "/gst/compliance/tax-payer/ledgers/cash", token=token, params=dates)
        if provider_error(reply.get("data") or {}).get("error_cd") in NO_RECORDS:
            return []
        return _inner(_check(reply)).get("tr") or []

    def file_gstr3b(self, token: str, year: int, month: int, pan: str, otp: str, held: dict) -> str:
        body = {**held}
        if isinstance(held.get("tx_pmt"), dict):
            # What the portal gives as tran_desc it takes as trans_desc, in other capitals.
            body["tx_pmt"] = {name: [_described(row) for row in rows] if isinstance(rows, list) else rows for name, rows in held["tx_pmt"].items()}
        reply = self._call("POST", f"{self.GSTR}/gstr-3b/{year}/{month:02d}/file", token=token, params={"pan": pan, "otp": otp}, body=body)
        return _acknowledged(reply)

    def gstr9_auto(self, token: str, financial_year: str) -> dict:
        return self._read_9(token, "/auto-calculated", financial_year)

    def gstr9_hsn(self, token: str, financial_year: str) -> list[dict]:
        held = self._read_9(token, "/hsn", financial_year).get("hsn") or []
        return [row for form in held for month in form.get("hsn_monthly_data") or [] for row in month.get("hsn_data") or []]

    def gstr9(self, token: str, financial_year: str) -> dict:
        return self._read_9(token, "", financial_year)

    def _read_9(self, token: str, path: str, financial_year: str) -> dict:
        reply = self._call("GET", f"{self.GSTR}/gstr-9{path}", token=token, params={"financial_year": f"FY {financial_year}"})
        if provider_error(reply.get("data") or {}).get("error_cd") in NO_RECORDS:
            return {}
        return _inner(_check(reply))

    def save_gstr9(self, token: str, financial_year: str, payload: dict) -> str:
        reply = self._call("POST", f"{self.GSTR}/gstr-9/save", token=token, params={"financial_year": f"FY {financial_year}"}, body=payload)
        return _reference(_check(reply))

    def proceed_gstr9(self, token: str, year: int, month: int, gstin: str) -> str:
        reply = self._call("POST", f"{self.GSTR}/gstr-9/{year}/{month:02d}/proceed", token=token, body={"gstin": gstin, "ret_period": f"{month:02d}{year}"})
        if provider_error(reply.get("data") or {}).get("error_cd") == ALREADY_READY:
            return ""
        return _reference(_check(reply))

    def file_gstr9(self, token: str, financial_year: str, pan: str, otp: str, held: dict) -> str:
        asked = {"financial_year": f"FY {financial_year}", "pan": pan, "otp": otp}
        return _acknowledged(self._call("POST", f"{self.GSTR}/gstr-9/file", token=token, params=asked, body=held))

    def filing_preference(self, token: str, financial_year: str) -> dict:
        reply = self._call("GET", f"{self.GSTR}/preference", token=token, params={"financial_year": f"FY {financial_year}"})
        return {str(row.get("quarter")): str(row.get("preference")) for row in _inner(_check(reply)).get("response") or []}

    def turnover(self, token: str, financial_year: str) -> float | None:
        reply = self._call("GET", "/gst/compliance/tax-payer/aato", token=token, params={"financial_year": f"FY {financial_year}"})
        data = _inner(_check(reply))
        # The PAN's figure decides, not one GSTIN's: the final one when there is one, else the portal's estimate.
        try:
            return float(data.get("finalpanto") or data.get("estpanto") or 0) or None
        except (TypeError, ValueError):
            return None


def _day(text) -> datetime.date | None:
    try:
        return datetime.datetime.strptime(str(text), "%d-%m-%Y").date()
    except ValueError:
        return None


def _acknowledged(reply: dict) -> str:
    ack = _inner(_check(reply)).get("ack_num")
    if not ack:
        raise PortalError("The portal did not acknowledge the filing.")
    return str(ack)


def _described(row: dict) -> dict:
    if "tran_desc" not in row:
        return row
    said = {"Other than Reverse Charge": "Other than reverse charge", "Reverse Charge": "Reverse charge"}
    return {**{k: v for k, v in row.items() if k != "tran_desc"}, "trans_desc": said.get(str(row["tran_desc"]), row["tran_desc"])}


def _reference(outer: dict) -> str:
    reference = _inner(outer).get("reference_id")
    if not reference:
        raise PortalError("The portal gave no reference for the request.")
    return str(reference)


def _messages(report) -> list[str]:
    """The portal's error report, whose shape varies by section, as sentences that name the invoice or code they are about."""
    if isinstance(report, dict):
        if report.get("error_msg"):
            about = _about(report)
            return [f"{about}{': ' if about else ''}{report['error_msg']} ({report.get('error_cd') or 'no code'})"]
        return [line for value in report.values() for line in _messages(value)][:20]
    if isinstance(report, list):
        return [line for value in report for line in _messages(value)][:20]
    return []


def _about(row: dict) -> str:
    inner = [r for key in ("inv", "nt", "data") for r in (row.get(key) or []) if isinstance(r, dict)] or [row]
    names = [str(r[key]) for r in inner for key in ("inum", "nt_num", "hsn_sc") if r.get(key)]
    if names:
        shown = ", ".join(names[:5]) + (f" and {len(names) - 5} more" if len(names) > 5 else "")
        return f"HSN {shown}" if any(r.get("hsn_sc") for r in inner) else shown
    if row.get("pos"):
        return f"State {row['pos']}" + (f" at {row['rt']}%" if row.get("rt") is not None else "")
    return str(row.get("ctin") or "")


def _inner(outer: dict) -> dict:
    return outer.get("data") if isinstance(outer.get("data"), dict) else {}


def _return_of(answer: dict) -> dict:
    """The GSTR-2B itself (gstin, rtnprd, docdata) inside an answer's ``data``.

    The reference puts it at ``data``; the live service (seen 2026-12-01) puts it one level deeper, at ``data.data``, beside
    a ``chksum``. Whichever level holds ``docdata`` or ``rtnprd`` is the return."""
    level = answer.get("data") if isinstance(answer.get("data"), dict) else {}
    for _ in range(3):
        if "docdata" in level or "rtnprd" in level:
            return level
        deeper = level.get("data")
        if not isinstance(deeper, dict):
            break
        level = deeper
    return answer.get("data") if isinstance(answer.get("data"), dict) else {}


def _not_applicable(year: int, month: int) -> str:
    named = datetime.date(year, month, 1).strftime("%B %Y")
    return (
        f"The GST portal has no GSTR-2B for {named}. A taxpayer who files quarterly gets GSTR-2B only for the last month of "
        "each quarter (June, September, December, March), covering the whole quarter; try that month. Otherwise the GSTIN "
        "was not registered then, or was under the composition scheme."
    )


def _merge(into: dict, page: dict) -> None:
    """Add a later page's invoice sections to the first page's, section by section."""
    target = into.setdefault("docdata", {})
    for section, suppliers in (page.get("docdata") or {}).items():
        if isinstance(suppliers, list):
            target.setdefault(section, []).extend(suppliers)
