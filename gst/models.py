"""GST reconciliation: registrations, the two datasets, and what was decided.

A self-contained add-on. Nothing outside ``gst/`` imports it except the API
layer and the isolation factories, and it reads the books only through
``classify.Party`` (for a supplier's reverse-charge default). Removing it means
deleting this app, its routes and its tab.

Three groups of tables, differing in how mutable they are:

* ``GstRegistration`` -- one row per GSTIN a client holds. A client with
  registrations in three states has three, and every run is against exactly one:
  the returns are filed per GSTIN, so the reconciliation is too.
* ``ReconRun`` and its rows -- staging. Rebuilt freely until a CA signs it off,
  which is the same rule the books follow.
* ``ReconDecision`` -- append-only. What a person decided about a row, and who
  signed the run off. Corrections are new decisions, never edits.

Suppliers' GSTINs are stored the way ``classify.Party`` stores them -- encrypted,
with a blind index under the same purpose -- so the two join on the hash.
"""

from __future__ import annotations

import datetime

from django.db import models

from classify.models import CRYPTO_PURPOSE
from core.crypto import blind_index, decrypt_text_for_firm, encrypt_for_firm
from core.models import Client, FirmScopedModel, User, UUIDModel
from documents.models import Document


class GstinMixin(models.Model):
    """An encrypted GSTIN with a blind index, as ``Party`` keeps one."""

    gstin_enc = models.BinaryField(blank=True, null=True)
    gstin_hash = models.CharField(max_length=64, blank=True, db_index=True)

    class Meta:
        abstract = True

    @property
    def gstin(self) -> str:
        if not self.gstin_enc:
            return ""
        return decrypt_text_for_firm(bytes(self.gstin_enc), self.firm_id, CRYPTO_PURPOSE)

    def set_gstin(self, gstin: str) -> None:
        gstin = (gstin or "").strip().upper()
        if not gstin:
            self.gstin_enc, self.gstin_hash = None, ""
            return
        self.gstin_enc = encrypt_for_firm(gstin, self.firm_id, CRYPTO_PURPOSE)
        self.gstin_hash = blind_index(gstin, self.firm_id, CRYPTO_PURPOSE)


class RegistrationType(models.TextChoices):
    REGULAR = "regular", "Regular"
    COMPOSITION = "composition", "Composition"
    OTHER = "other", "Other"


class FilingFrequency(models.TextChoices):
    MONTHLY = "monthly", "Monthly"
    #: QRMP: GSTR-1 and GSTR-3B once a quarter, and GSTR-2B made only for the quarter's last month, covering all three.
    QUARTERLY = "quarterly", "Quarterly (QRMP)"


#: The months a quarterly filer's GSTR-2B is made for: the last month of each quarter.
QUARTER_END_MONTHS = (3, 6, 9, 12)


def add_months(day: datetime.date, months: int) -> datetime.date:
    """The first of the month ``months`` away from ``day``'s month."""
    index = day.year * 12 + day.month - 1 + months
    return datetime.date(index // 12, index % 12 + 1, 1)


class GstRegistration(UUIDModel, FirmScopedModel, GstinMixin):
    client = models.ForeignKey(Client, on_delete=models.CASCADE, related_name="gst_registrations")
    #: The two-digit state code, kept separately so a state-wise view needs no decryption.
    state_code = models.CharField(max_length=2)
    registration_type = models.CharField(
        max_length=16, choices=RegistrationType.choices, default=RegistrationType.REGULAR
    )
    is_active = models.BooleanField(default=True)
    filing_frequency = models.CharField(
        max_length=16, choices=FilingFrequency.choices, default=FilingFrequency.MONTHLY, db_default=FilingFrequency.MONTHLY
    )
    #: The taxpayer's GST portal username and the provider's session token for it, both encrypted. The token lasts hours and is
    #: renewed or replaced by an OTP; the portal password is never asked for or kept.
    portal_username_enc = models.BinaryField(blank=True, null=True)
    portal_session_enc = models.BinaryField(blank=True, null=True)
    portal_session_expires = models.DateTimeField(null=True, blank=True)

    class Meta:
        db_table = "gst_registration"
        ordering = ["state_code", "created_at"]
        constraints = [
            models.UniqueConstraint(
                fields=["firm", "client", "gstin_hash"], name="uniq_gst_registration_per_client"
            ),
        ]

    def __str__(self) -> str:
        return f"GSTIN registration, state {self.state_code}"

    @property
    def portal_username(self) -> str:
        if not self.portal_username_enc:
            return ""
        return decrypt_text_for_firm(bytes(self.portal_username_enc), self.firm_id, CRYPTO_PURPOSE)

    @property
    def portal_session(self) -> str:
        if not self.portal_session_enc:
            return ""
        return decrypt_text_for_firm(bytes(self.portal_session_enc), self.firm_id, CRYPTO_PURPOSE)

    def set_portal_session(self, username: str, token: str, expires) -> None:
        self.portal_username_enc = encrypt_for_firm(username, self.firm_id, CRYPTO_PURPOSE)
        self.portal_session_enc = encrypt_for_firm(token, self.firm_id, CRYPTO_PURPOSE) if token else None
        self.portal_session_expires = expires if token else None


class RunStatus(models.TextChoices):
    DRAFT = "draft", "Draft"
    SIGNED_OFF = "signed_off", "Signed off"


class ReconRun(UUIDModel, FirmScopedModel):
    """One GSTIN, one return period."""

    client = models.ForeignKey(Client, on_delete=models.CASCADE, related_name="gst_runs")
    registration = models.ForeignKey(GstRegistration, on_delete=models.CASCADE, related_name="runs")
    #: First day of the return month.
    period_start = models.DateField()
    register_document = models.ForeignKey(
        Document, null=True, blank=True, on_delete=models.SET_NULL, related_name="+"
    )
    portal_document = models.ForeignKey(
        Document, null=True, blank=True, on_delete=models.SET_NULL, related_name="+"
    )
    #: The register was built from the books' own bills (``gst.books``) rather than uploaded as a file.
    register_from_books = models.BooleanField(default=False, db_default=False)
    status = models.CharField(max_length=16, choices=RunStatus.choices, default=RunStatus.DRAFT)
    created_by = models.ForeignKey(User, null=True, on_delete=models.SET_NULL, related_name="+")
    signed_off_by = models.ForeignKey(
        User, null=True, blank=True, on_delete=models.SET_NULL, related_name="+"
    )
    signed_off_at = models.DateTimeField(null=True, blank=True)

    @property
    def covers(self) -> tuple[datetime.date, datetime.date]:
        """The first day the return covers, and the first day after it.

        One month, except a quarterly filer's quarter-end return, whose GSTR-2B carries the whole quarter: September's covers
        July to September, so the books are read, and an invoice is judged recent, over all three months."""
        first = self.period_start.replace(day=1)
        quarterly = self.registration.filing_frequency == FilingFrequency.QUARTERLY and first.month in QUARTER_END_MONTHS
        return (add_months(first, -2) if quarterly else first), add_months(first, 1)

    class Meta:
        db_table = "gst_recon_run"
        ordering = ["-period_start", "-created_at"]
        constraints = [
            models.UniqueConstraint(
                fields=["firm", "registration", "period_start"], name="uniq_gst_run_per_period"
            ),
        ]


class InvoiceRow(GstinMixin):
    """The shared shape of a register row and a portal row."""

    invoice_no = models.CharField(max_length=64)
    invoice_date = models.DateField(null=True, blank=True)
    supplier_name = models.CharField(max_length=255, blank=True, default="")
    hsn = models.CharField(max_length=16, blank=True, default="")
    section = models.CharField(max_length=4, default="B2B")  # B2B CDN DN IMPG ISD
    taxable_paise = models.BigIntegerField(default=0)
    igst_paise = models.BigIntegerField(default=0)
    cgst_paise = models.BigIntegerField(default=0)
    sgst_paise = models.BigIntegerField(default=0)
    cess_paise = models.BigIntegerField(default=0)
    #: From GSTR-2B: whether the portal says the credit can be taken, and why not.
    itc_available = models.BooleanField(default=True)
    itc_reason = models.CharField(max_length=16, blank=True, default="")
    #: For an amended invoice, the number it replaces.
    original_no = models.CharField(max_length=64, blank=True, default="")
    #: Position in the source file, so a message can say "row 14".
    source_row = models.PositiveIntegerField(default=0)

    class Meta:
        abstract = True


class RegisterInvoice(UUIDModel, FirmScopedModel, InvoiceRow):
    run = models.ForeignKey(ReconRun, on_delete=models.CASCADE, related_name="register_rows")
    category = models.CharField(max_length=128, blank=True, default="")
    #: Where in the books the row came from, as the report shows it. Blank for a row from an uploaded file.
    source = models.CharField(max_length=128, blank=True, default="", db_default="")
    rcm = models.BooleanField(default=False)
    blocked = models.BooleanField(default=False)

    class Meta:
        db_table = "gst_register_invoice"
        ordering = ["source_row"]

    def __str__(self) -> str:
        return f"Register invoice {self.invoice_no}"


class Gstr2bInvoice(UUIDModel, FirmScopedModel, InvoiceRow):
    run = models.ForeignKey(ReconRun, on_delete=models.CASCADE, related_name="portal_rows")
    #: GSTR-2B's "rev": the supplier reported this invoice as one the recipient pays the tax on.
    rcm = models.BooleanField(default=False, db_default=False)

    class Meta:
        db_table = "gst_gstr2b_invoice"
        ordering = ["source_row"]

    def __str__(self) -> str:
        return f"GSTR-2B invoice {self.invoice_no}"


class ReconMatch(UUIDModel, FirmScopedModel):
    """The engine's verdict on one row. Rebuilt on every run until sign-off."""

    run = models.ForeignKey(ReconRun, on_delete=models.CASCADE, related_name="matches")
    kind = models.CharField(max_length=24)
    itc_status = models.CharField(max_length=24)
    register_invoice = models.ForeignKey(
        RegisterInvoice, null=True, on_delete=models.CASCADE, related_name="+"
    )
    portal_invoice = models.ForeignKey(
        Gstr2bInvoice, null=True, on_delete=models.CASCADE, related_name="+"
    )
    eligible_paise = models.BigIntegerField(default=0)
    ineligible_paise = models.BigIntegerField(default=0)
    cause = models.TextField(blank=True, default="")
    action = models.TextField(blank=True, default="")
    differences = models.JSONField(default=dict, blank=True)
    timing = models.BooleanField(default=False)

    class Meta:
        db_table = "gst_recon_match"
        ordering = ["kind", "created_at"]


class DecisionKind(models.TextChoices):
    ACCEPT_MATCH = "accept_match", "Accept as a match"
    CLAIM_ITC = "claim_itc", "Claim the credit"
    DISALLOW_ITC = "disallow_itc", "Disallow the credit"
    DEFER = "defer", "Defer to a later month"
    NOTE = "note", "Note"
    SIGN_OFF = "sign_off", "Signed off the run"


class ReconDecision(UUIDModel, FirmScopedModel):
    """What a person decided. Append-only; the latest for an invoice wins.

    Keyed by ``match_key`` -- a blind index of supplier GSTIN and normalised
    invoice number -- rather than by a ``ReconMatch`` row, because matches are
    rebuilt on every run and an append-only table cannot have its foreign keys
    nulled when they are. The key is the invoice's identity, and it survives.
    A run that has decisions cannot be deleted: the delete is refused by the
    same trigger that refuses the edit.
    """

    run = models.ForeignKey(ReconRun, on_delete=models.CASCADE, related_name="decisions")
    match_key = models.CharField(max_length=64, blank=True, default="", db_index=True)
    kind = models.CharField(max_length=16, choices=DecisionKind.choices)
    note = models.TextField(blank=True, default="")
    decided_by = models.ForeignKey(User, on_delete=models.PROTECT, null=True, related_name="+")

    class Meta:
        db_table = "gst_recon_decision"
        ordering = ["created_at"]


class GstinCheck(UUIDModel, FirmScopedModel, GstinMixin):
    """What the GST portal said about one GSTIN, and when. One row per GSTIN per firm, reused for 30 days.

    Informs only: nothing here changes a party, an invoice or the books. The portal's names and address are public registration
    data but are kept encrypted like the rest of a party's identifiers.
    """

    #: The portal's wording, lower-cased, e.g. "active", "cancelled", "suspended". Kept in the clear so an alert can filter on it.
    status = models.CharField(max_length=24, blank=True, default="", db_default="")
    details_enc = models.BinaryField(blank=True, null=True)
    provider = models.CharField(max_length=32, blank=True, default="", db_default="")
    checked_at = models.DateTimeField()
    #: Live lookups made for this GSTIN in ``counted_month`` (its first day); the firm's allowance is the sum over its rows.
    counted_month = models.DateField(null=True, blank=True)
    month_lookups = models.PositiveIntegerField(default=0, db_default=0)

    class Meta:
        db_table = "gst_gstin_check"
        constraints = [
            models.UniqueConstraint(fields=["firm", "gstin_hash"], name="uniq_gstin_check_per_firm"),
        ]

    def __str__(self) -> str:
        return f"GSTIN check ({self.status or 'unknown'})"

    @property
    def details(self) -> dict:
        import json

        if not self.details_enc:
            return {}
        return json.loads(decrypt_text_for_firm(bytes(self.details_enc), self.firm_id, CRYPTO_PURPOSE))

    def set_details(self, details: dict) -> None:
        import json

        self.details_enc = encrypt_for_firm(json.dumps(details), self.firm_id, CRYPTO_PURPOSE)
