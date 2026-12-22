"""Reaching the GST portal as the taxpayer, through a GST Suvidha Provider.

The taxpayer enables API access on the portal, gives their portal username, and enters the OTP the portal sends them; the provider
then holds a session (a token valid some hours, renewable until the limit the taxpayer set). AutoCA keeps only that session token,
encrypted, and never the portal password. What this layer does today: start the sign-in, finish it, keep the session alive, and
download GSTR-2B. Filing GSTR-1 is here too: upload, summary, then filing with the signatory's own OTP, each started by a person.
"""

from __future__ import annotations

import abc
import datetime
from dataclasses import dataclass


class PortalError(RuntimeError):
    """The provider or the portal refused or could not be reached. The message is for a person."""


class PortalSessionExpired(PortalError):
    """The session is no longer valid: sign in again with a new OTP."""


class PortalNotReady(PortalError):
    """The portal has nothing to give for that month yet (GSTR-2B is not generated, or has no details)."""


@dataclass(frozen=True)
class PortalSession:
    token: str
    expires_at: datetime.datetime


class PortalAlreadyFiled(PortalError):
    """The portal says the return for that period is already filed."""


_HAS_NOT = "The GST provider set up on this server cannot do this."


class GstPortal(abc.ABC):
    @abc.abstractmethod
    def request_otp(self, gstin: str, username: str) -> None:
        """Ask the portal to send the taxpayer an OTP."""

    @abc.abstractmethod
    def verify_otp(self, gstin: str, username: str, otp: str) -> PortalSession: ...

    @abc.abstractmethod
    def refresh(self, token: str) -> PortalSession:
        """Extend a live session without the taxpayer. Raises ``PortalSessionExpired`` when it can no longer be."""

    @abc.abstractmethod
    def fetch_gstr2b(self, token: str, year: int, month: int) -> bytes:
        """The month's GSTR-2B as a JSON document in the portal's own shape (``{"data": {gstin, rtnprd, docdata...}}``)."""

    # -- GSTR-1: upload, then file. ``period`` is given as year and month.

    @abc.abstractmethod
    def save_gstr1(self, token: str, year: int, month: int, payload: dict) -> str:
        """Upload the month's invoices to the portal (not filing). Returns a reference to ask after."""

    @abc.abstractmethod
    def return_status(self, token: str, year: int, month: int, reference: str) -> tuple[str, list[str]]:
        """``("processed" | "errors" | "pending", messages)`` for an upload or a proceed-to-file."""

    @abc.abstractmethod
    def gstr1_sections(self, token: str, year: int, month: int, extra: tuple[str, ...] = ()) -> dict:
        """What the portal holds, with the rarer tables named in ``extra``: ``{"b2b": [...], "b2cl": [...], "b2cs": [...], "cdnr": [...], "cdnur": [...], "hsn": {...},
        "doc_issue": {...}}``."""

    @abc.abstractmethod
    def gstr1_table(self, token: str, year: int, month: int, name: str, form: str = "gstr-1") -> list | dict:
        """One table of the GSTR-1 (or IFF) the portal holds, filed or not, under the name ``gstr1_sections`` gives it; empty when it
        has nothing. ``form`` "gstr-1a" reads that form instead."""

    @abc.abstractmethod
    def proceed_gstr1(self, token: str, year: int, month: int, gstin: str, nil: bool = False) -> str:
        """Close the upload (or say there is nothing to report) and have the portal make its summary. Returns a reference to ask
        after, or "" when the portal already had it ready."""

    @abc.abstractmethod
    def gstr1_summary(self, token: str, year: int, month: int, form: str = "gstr-1") -> dict:
        """The portal's summary, with the checksum filing needs."""

    @abc.abstractmethod
    def request_evc(self, token: str, pan: str, form: str) -> None:
        """Ask the portal to send the authorised signatory the OTP (EVC) for filing ``form``: "gstr-1", "gstr-3b" or "gstr-9"."""

    @abc.abstractmethod
    def file_gstr1(self, token: str, year: int, month: int, pan: str, otp: str, summary: dict) -> str:
        """File the return. Cannot be undone. Returns the acknowledgement number. A nil return's ``summary`` is
        ``{"gstin", "ret_period", "isnil": "Y"}``."""

    @abc.abstractmethod
    def reset_gstr1(self, token: str, year: int, month: int) -> str:
        """Clear everything saved, but not filed, for the month. Returns a reference to ask after."""

    @abc.abstractmethod
    def filed_gstr1(self, token: str, year: int, month: int) -> dict | None:
        """``{"ack_num", "filed_on"}`` when the portal lists the month's GSTR-1 (or IFF) as filed, however it was filed."""

    @abc.abstractmethod
    def filed_gstr3b(self, token: str, year: int, month: int) -> dict | None:
        """The same for the GSTR-3B."""

    @abc.abstractmethod
    def gstr3b(self, token: str, year: int, month: int) -> dict:
        """The GSTR-3B as the portal holds it (``sup_details``, ...); ``{}`` when there is none."""

    @abc.abstractmethod
    def gstr3b_from_gstr1(self, token: str, year: int, month: int) -> dict:
        """The outward supplies the portal itself works out for the GSTR-3B from the filed GSTR-1, amendments included:
        ``{"osup_3_1a": {"subtotal": {...}}, ...}``; ``{}`` when it has not."""

    def einvoice(self, token: str, irn: str) -> dict:
        """An e-invoice of the last six months the taxpayer sold or bought on: ``{Irn, AckNo, AckDt, SignedInvoice, SignedQRCode, Status}``."""
        raise PortalError(_HAS_NOT)

    # -- GSTR-3B and GSTR-9. A provider that has not got these says so.

    def save_gstr3b(self, token: str, year: int, month: int, payload: dict) -> str:
        """Save the return's figures (not filing). Returns a reference to ask after."""
        raise PortalError(_HAS_NOT)

    def validate_gstr3b(self, token: str, year: int, month: int, payload: dict) -> dict:
        """The figures against what the portal worked out: ``{"isValid": "Y" | "N", "error_message", ...places}``."""
        raise PortalError(_HAS_NOT)

    def ledger_balances(self, token: str, year: int, month: int) -> dict:
        """``{"cash_bal", "itc_bal", "itc_blck_bal"}``: what the electronic cash and credit ledgers hold."""
        raise PortalError(_HAS_NOT)

    def offset_gstr3b(self, token: str, year: int, month: int, payment: dict) -> None:
        """Pay the return's tax from the ledgers. Moves the taxpayer's money and cannot be undone."""
        raise PortalError(_HAS_NOT)

    def save_breakup_3b(self, token: str, year: int, month: int, breakup: list[dict]) -> None:
        """Which periods the return's tax belongs to: ``[{"ret_period": "022026", "liability": {"iamt", "camt", "samt", "csamt"}}]``."""
        raise PortalError(_HAS_NOT)

    def cash_ledger(self, token: str, start: datetime.date, end: datetime.date) -> list[dict]:
        """The cash ledger's lines between two days, deposits and payments alike."""
        raise PortalError(_HAS_NOT)

    def file_gstr3b(self, token: str, year: int, month: int, pan: str, otp: str, held: dict) -> str:
        """File it. Cannot be undone. ``held`` is the return as ``gstr3b`` gives it, or a nil return's three fields."""
        raise PortalError(_HAS_NOT)

    def filed_gstr9(self, token: str, year: int, month: int) -> dict | None:
        """As ``filed_gstr1``, for the year ending in that March."""
        raise PortalError(_HAS_NOT)

    def gstr9_auto(self, token: str, financial_year: str) -> dict:
        """The tables the portal fills from the year's returns, for a year like ``2024-25``."""
        raise PortalError(_HAS_NOT)

    def gstr9_hsn(self, token: str, financial_year: str) -> list[dict]:
        """Every month's HSN rows from the year's GSTR-1s and GSTR-1As."""
        raise PortalError(_HAS_NOT)

    def gstr9(self, token: str, financial_year: str) -> dict:
        """The GSTR-9 as the portal holds it."""
        raise PortalError(_HAS_NOT)

    def save_gstr9(self, token: str, financial_year: str, payload: dict) -> str:
        raise PortalError(_HAS_NOT)

    def proceed_gstr9(self, token: str, year: int, month: int, gstin: str) -> str:
        raise PortalError(_HAS_NOT)

    def file_gstr9(self, token: str, financial_year: str, pan: str, otp: str, held: dict) -> str:
        """File it. Cannot be undone, and a GSTR-9 cannot be revised."""
        raise PortalError(_HAS_NOT)

    @abc.abstractmethod
    def filing_preference(self, token: str, financial_year: str) -> dict:
        """``{"Q1": "M" | "Q", ...}`` for a year like ``2025-26``: monthly, or quarterly under QRMP."""

    @abc.abstractmethod
    def turnover(self, token: str, financial_year: str) -> float | None:
        """The aggregate turnover for a year, in rupees, for all GSTINs on the PAN; None when the portal has none."""
