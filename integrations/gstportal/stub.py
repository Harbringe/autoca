"""Stand-in portal for tests and for a server with no provider: any username signs in with OTP ``123456``; the GSTR-2B is empty. An uploaded GSTR-1 is
kept in the cache and given back, and filing takes the same OTP."""

from __future__ import annotations

import datetime
import json

from django.core.cache import cache

from .base import GstPortal, PortalError, PortalSession, PortalSessionExpired

STUB_OTP = "123456"


class StubGstPortal(GstPortal):
    def __init__(self, **_ignored):  # settings pass the real provider's options (keys); the stub needs none
        pass

    def request_otp(self, gstin: str, username: str) -> None:
        if not username:
            raise PortalError("Give the portal username.")

    def verify_otp(self, gstin: str, username: str, otp: str) -> PortalSession:
        if str(otp) != STUB_OTP:
            raise PortalError("That OTP is not right.")
        return PortalSession(f"stub:{gstin}", datetime.datetime.now(datetime.UTC) + datetime.timedelta(hours=6))

    def refresh(self, token: str) -> PortalSession:
        if not token.startswith("stub:"):
            raise PortalSessionExpired("Sign in to the portal again.")
        return PortalSession(token, datetime.datetime.now(datetime.UTC) + datetime.timedelta(hours=6))

    def fetch_gstr2b(self, token: str, year: int, month: int) -> bytes:
        if not token.startswith("stub:"):
            raise PortalSessionExpired("Sign in to the portal again.")
        gstin = token.split(":", 1)[1]
        return json.dumps({"data": {"gstin": gstin, "rtnprd": f"{month:02d}{year}", "docdata": {"b2b": []}}}).encode()

    def _key(self, token: str, year: int, month: int) -> str:
        if not token.startswith("stub:"):
            raise PortalSessionExpired("Sign in to the portal again.")
        return f"stub-gstr1:{token}:{year}-{month:02d}"

    def save_gstr1(self, token: str, year: int, month: int, payload: dict) -> str:
        cache.set(self._key(token, year, month), payload, 3600)
        return "stub-save"

    def return_status(self, token: str, year: int, month: int, reference: str) -> tuple[str, list[str]]:
        self._key(token, year, month)
        return "processed", []

    def gstr1_sections(self, token: str, year: int, month: int, extra: tuple[str, ...] = ()) -> dict:
        saved = cache.get(self._key(token, year, month)) or {}
        found = {section: saved.get(section, []) for section in ("b2b", "b2cl", "b2cs", "cdnr", "cdnur", *extra)}
        return {**found, "hsn": saved.get("hsn", {}), "doc_issue": saved.get("doc_issue", {})}

    def gstr1_table(self, token: str, year: int, month: int, name: str, form: str = "gstr-1") -> list | dict:
        return self.gstr1_sections(token, year, month, (name,))[name]

    def proceed_gstr1(self, token: str, year: int, month: int, gstin: str, nil: bool = False) -> str:
        self._key(token, year, month)
        return "stub-proceed"

    def gstr1_summary(self, token: str, year: int, month: int, form: str = "gstr-1") -> dict:
        if form != "gstr-1":
            return {}
        saved = cache.get(self._key(token, year, month)) or {}
        counts = [{"sec_nm": section.upper(), "ttl_rec": len(saved.get(section, []))} for section in ("b2b", "b2cl", "b2cs", "cdnr", "cdnur")]
        return {"gstin": saved.get("gstin", ""), "ret_period": saved.get("fp", ""), "sec_sum": counts, "chksum": "stub"}

    def request_evc(self, token: str, pan: str, form: str) -> None:
        if not token.startswith("stub:"):
            raise PortalSessionExpired("Sign in to the portal again.")

    def file_gstr1(self, token: str, year: int, month: int, pan: str, otp: str, summary: dict) -> str:
        self._key(token, year, month)
        if str(otp) != STUB_OTP:
            raise PortalError("That OTP is not right.")
        cache.set(self._key(token, year, month) + ":filed", f"STUB{year}{month:02d}", 3600)
        return f"STUB{year}{month:02d}"

    def reset_gstr1(self, token: str, year: int, month: int) -> str:
        cache.delete(self._key(token, year, month))
        return "stub-reset"

    def filed_gstr1(self, token: str, year: int, month: int) -> dict | None:
        ack = cache.get(self._key(token, year, month) + ":filed")
        return {"ack_num": ack, "filed_on": datetime.date.today()} if ack else None

    def filed_gstr3b(self, token: str, year: int, month: int) -> dict | None:
        return None

    def gstr3b(self, token: str, year: int, month: int) -> dict:
        return {}

    def gstr3b_from_gstr1(self, token: str, year: int, month: int) -> dict:
        return {}

    def filing_preference(self, token: str, financial_year: str) -> dict:
        return {}

    def turnover(self, token: str, financial_year: str) -> float | None:
        return None
