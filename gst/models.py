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
        # Matching reads each row's GSTIN several times, over thousands of rows: decrypted once for as long as the bytes are the same.
        kept = self.__dict__.get("_gstin_read")
        if kept is None or kept[0] is not self.gstin_enc:
            kept = (self.gstin_enc, decrypt_text_for_firm(bytes(self.gstin_enc), self.firm_id, CRYPTO_PURPOSE))
            self.__dict__["_gstin_read"] = kept
        return kept[1]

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
    #: The books' side was corrected (``gst.corrections``): the note says what changed. It ends any decision made before it.
    EDIT = "edit", "Corrected the register"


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


class FilingStatus(models.TextChoices):
    UPLOADED = "UPLOADED", "Uploaded to the portal"
    PROCEEDED = "PROCEEDED", "Summary made, ready to file"
    FILED = "FILED", "Filed"
    CLEARED = "CLEARED", "Cleared on the portal, to upload afresh"


class GstReturnFiling(UUIDModel, FirmScopedModel):
    """How far one GSTIN's GSTR-1 for one month has got on the portal, and who took each step.

    A quarterly filer's is kept under the quarter's last month, the period the portal files it for.

    ``payload_hash`` is of what was uploaded: if the books have moved since, it no longer matches and the return is not filed on.
    """

    client = models.ForeignKey(Client, on_delete=models.CASCADE, related_name="gst_return_filings")
    registration = models.ForeignKey(GstRegistration, on_delete=models.CASCADE, related_name="filings")
    period_start = models.DateField()
    status = models.CharField(max_length=12, choices=FilingStatus.choices)
    payload_hash = models.CharField(max_length=64)
    upload_reference = models.CharField(max_length=80, blank=True, default="")
    proceed_reference = models.CharField(max_length=80, blank=True, default="")
    #: A return with nothing to report: the portal is told so, and nothing is uploaded.
    is_nil = models.BooleanField(default=False, db_default=False)
    #: Blank when the return was filed somewhere else and only found filed.
    uploaded_at = models.DateTimeField(null=True, blank=True)
    uploaded_by = models.ForeignKey(User, null=True, on_delete=models.PROTECT, related_name="+")
    ack_num = models.CharField(max_length=40, blank=True, default="")
    filed_at = models.DateTimeField(null=True, blank=True)
    filed_by = models.ForeignKey(User, null=True, blank=True, on_delete=models.PROTECT, related_name="+")
    #: What was uploaded, encrypted: a later return needs it, to leave out what an IFF already sent and not to amend a sale twice.
    sent_enc = models.BinaryField(null=True, blank=True)
    #: What amendments and late additions in this return change in the GSTR-3B of its period: ``{row: {amount: paise}}``.
    effect = models.JSONField(default=dict, db_default={}, blank=True)

    class Meta:
        db_table = "gst_return_filing"
        ordering = ["-period_start"]
        constraints = [models.UniqueConstraint(fields=["registration", "period_start"], name="uniq_gstr1_filing_per_month")]


class GstReturnFile(UUIDModel, FirmScopedModel):
    """A GSTR-1 made in Tally, to be sent for one GSTIN's period instead of the books' own. Removing it goes back to the books."""

    client = models.ForeignKey(Client, on_delete=models.CASCADE, related_name="gst_return_files")
    registration = models.ForeignKey(GstRegistration, on_delete=models.CASCADE, related_name="return_files")
    period_start = models.DateField()
    filename = models.CharField(max_length=200)
    #: The return as it will be sent, encrypted: it names every buyer.
    payload_enc = models.BinaryField()
    added_at = models.DateTimeField()
    added_by = models.ForeignKey(User, on_delete=models.PROTECT, related_name="+")

    class Meta:
        db_table = "gst_return_file"
        constraints = [models.UniqueConstraint(fields=["registration", "period_start"], name="uniq_gstr1_file_per_period")]


class AdvanceKind(models.TextChoices):
    RECEIVED = "RECEIVED", "Advance received"
    ADJUSTED = "ADJUSTED", "Advance set against an invoice"


class GstAdvance(UUIDModel, FirmScopedModel):
    """Tax on an advance, for tables 11A and 11B of the GSTR-1: received before its invoice, or set against one now made.

    A person enters it. The books hold the receipt, but not its rate, or whether it is for services (an advance for goods carries no tax:
    notification 66/2017-Central Tax). With ``corrects`` it replaces what an earlier period's return said for that state and rate.
    """

    client = models.ForeignKey(Client, on_delete=models.CASCADE, related_name="gst_advances")
    registration = models.ForeignKey(GstRegistration, on_delete=models.CASCADE, related_name="advances")
    #: The first day of the month it belongs to.
    month = models.DateField()
    kind = models.CharField(max_length=8, choices=AdvanceKind.choices)
    place_of_supply = models.CharField(max_length=2)
    rate = models.DecimalField(max_digits=5, decimal_places=2)
    #: Without the tax in it.
    amount_paise = models.BigIntegerField()
    cess_paise = models.BigIntegerField(default=0)
    corrects = models.DateField(null=True, blank=True)
    note = models.CharField(max_length=200, blank=True, default="")
    entered_by = models.ForeignKey(User, on_delete=models.PROTECT, related_name="+")

    class Meta:
        db_table = "gst_advance"
        ordering = ["month", "created_at"]


class ReturnForm(models.TextChoices):
    GSTR3B = "GSTR3B", "GSTR-3B"
    GSTR9 = "GSTR9", "GSTR-9"
    GSTR9C = "GSTR9C", "GSTR-9C"
    #: A quarterly filer's payment for one of the first two months of a quarter. A challan, not a return.
    MONTHLY = "PMT06", "Monthly tax payment"


class ReturnStatus(models.TextChoices):
    SAVED = "SAVED", "Saved on the portal"
    #: A GSTR-3B whose tax is paid. The portal lets nothing in it change after that.
    PAID = "PAID", "Tax paid"
    #: A GSTR-9 made ready to file.
    PROCEEDED = "PROCEEDED", "Ready to file"
    FILED = "FILED", "Filed"


class GstPortalReturn(UUIDModel, FirmScopedModel):
    """How far one GSTIN's GSTR-3B for a period, or GSTR-9 for a year, has got on the portal, and who took each step.

    ``period_start`` is the period's last month for a GSTR-3B (as the portal names it) and April of the year for a GSTR-9.
    """

    client = models.ForeignKey(Client, on_delete=models.CASCADE, related_name="gst_portal_returns")
    registration = models.ForeignKey(GstRegistration, on_delete=models.CASCADE, related_name="portal_returns")
    form = models.CharField(max_length=8, choices=ReturnForm.choices)
    period_start = models.DateField()
    status = models.CharField(max_length=12, blank=True, default="", choices=ReturnStatus.choices)
    #: What a person has changed from AutoCA's figures, and for a GSTR-9 the figures only a person can give. Encrypted.
    figures_enc = models.BinaryField(null=True, blank=True)
    payload_hash = models.CharField(max_length=64, blank=True, default="")
    save_reference = models.CharField(max_length=80, blank=True, default="")
    proceed_reference = models.CharField(max_length=80, blank=True, default="")
    is_nil = models.BooleanField(default=False)
    saved_at = models.DateTimeField(null=True, blank=True)
    saved_by = models.ForeignKey(User, null=True, blank=True, on_delete=models.PROTECT, related_name="+")
    #: The split of the tax between credit and cash that was approved and sent.
    payment = models.JSONField(default=dict, blank=True)
    paid_at = models.DateTimeField(null=True, blank=True)
    paid_by = models.ForeignKey(User, null=True, blank=True, on_delete=models.PROTECT, related_name="+")
    ack_num = models.CharField(max_length=40, blank=True, default="")
    filed_at = models.DateTimeField(null=True, blank=True)
    filed_by = models.ForeignKey(User, null=True, blank=True, on_delete=models.PROTECT, related_name="+")

    class Meta:
        db_table = "gst_portal_return"
        ordering = ["-period_start"]
        constraints = [models.UniqueConstraint(fields=["registration", "form", "period_start"], name="uniq_gst_portal_return")]


class NicService(models.TextChoices):
    EINVOICE = "EINVOICE", "e-Invoice"
    EWAYBILL = "EWAYBILL", "e-Way bill"


class GstNicLogin(UUIDModel, FirmScopedModel):
    """The API user a taxpayer made for itself on the e-invoice or e-way bill portal, and the session it last opened. All encrypted."""

    client = models.ForeignKey(Client, on_delete=models.CASCADE, related_name="gst_nic_logins")
    registration = models.ForeignKey(GstRegistration, on_delete=models.CASCADE, related_name="nic_logins")
    service = models.CharField(max_length=8, choices=NicService.choices)
    username_enc = models.BinaryField()
    password_enc = models.BinaryField()
    token_enc = models.BinaryField(null=True, blank=True)
    token_expires_at = models.DateTimeField(null=True, blank=True)
    added_by = models.ForeignKey(User, on_delete=models.PROTECT, related_name="+")

    class Meta:
        db_table = "gst_nic_login"
        constraints = [models.UniqueConstraint(fields=["registration", "service"], name="uniq_gst_nic_login")]


class GstEDocument(UUIDModel, FirmScopedModel):
    """The e-invoice (IRN) and the e-way bill made for one sale. The government's register keeps both; this is AutoCA's copy."""

    client = models.ForeignKey(Client, on_delete=models.CASCADE, related_name="gst_e_documents")
    registration = models.ForeignKey(GstRegistration, on_delete=models.CASCADE, related_name="e_documents")
    bill = models.OneToOneField("ledger.Bill", on_delete=models.CASCADE, related_name="e_document")
    irn = models.CharField(max_length=64, blank=True, default="")
    irn_ack_no = models.CharField(max_length=20, blank=True, default="")
    irn_at = models.DateTimeField(null=True, blank=True)
    irn_by = models.ForeignKey(User, null=True, blank=True, on_delete=models.PROTECT, related_name="+")
    irn_cancelled_at = models.DateTimeField(null=True, blank=True)
    #: The invoice and QR code as the register signed them, encrypted: they name the buyer.
    signed_enc = models.BinaryField(null=True, blank=True)
    ewb_no = models.CharField(max_length=12, blank=True, default="")
    ewb_at = models.DateTimeField(null=True, blank=True)
    ewb_valid_until = models.DateTimeField(null=True, blank=True)
    ewb_by = models.ForeignKey(User, null=True, blank=True, on_delete=models.PROTECT, related_name="+")
    ewb_cancelled_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        db_table = "gst_e_document"
        ordering = ["-created_at"]


class GstTripSheet(UUIDModel, FirmScopedModel):
    """A consolidated e-way bill: several e-way bills carried in one vehicle. NIC keeps it; this is AutoCA's note of what was made."""

    client = models.ForeignKey(Client, on_delete=models.CASCADE, related_name="gst_trip_sheets")
    registration = models.ForeignKey(GstRegistration, on_delete=models.CASCADE, related_name="trip_sheets")
    number = models.CharField(max_length=12)
    made_at = models.DateTimeField()
    made_by = models.ForeignKey(User, null=True, on_delete=models.PROTECT, related_name="+")
    #: The e-way bills on it, by number.
    eways = models.JSONField(default=list)
    #: The vehicle or other transport, and where it set out from, as sent.
    moving = models.JSONField(default=dict)
    #: The one this was made in place of, after a breakdown or transshipment.
    replaces = models.ForeignKey("self", null=True, blank=True, on_delete=models.SET_NULL, related_name="replaced_by")

    class Meta:
        db_table = "gst_trip_sheet"
        ordering = ["-made_at"]
        constraints = [models.UniqueConstraint(fields=["registration", "number"], name="uniq_gst_trip_sheet")]


class GstSalesRecon(UUIDModel, FirmScopedModel):
    """One GSTIN's sales for one return period: what the books hold against the GSTR-1 the portal holds, and the GSTR-3B after it.

    The portal's side is a copy taken when a person fetched it. The books' side is read afresh each time until a senior signs the
    period off; from then on both are kept as they were (``signed_enc``). A quarterly filer's is under the quarter's last month.
    """

    client = models.ForeignKey(Client, on_delete=models.CASCADE, related_name="gst_sales_recons")
    registration = models.ForeignKey(GstRegistration, on_delete=models.CASCADE, related_name="sales_recons")
    period_start = models.DateField()
    status = models.CharField(max_length=16, choices=RunStatus.choices, default=RunStatus.DRAFT)
    #: The returns as fetched, encrypted: they name every buyer.
    portal_enc = models.BinaryField()
    fetched_at = models.DateTimeField()
    fetched_by = models.ForeignKey(User, null=True, on_delete=models.PROTECT, related_name="+")
    #: Whether the portal listed each return as filed when it was fetched.
    gstr1_filed = models.BooleanField(default=False)
    gstr3b_filed = models.BooleanField(default=False)
    signed_enc = models.BinaryField(null=True, blank=True)
    signed_off_by = models.ForeignKey(User, null=True, blank=True, on_delete=models.PROTECT, related_name="+")
    signed_off_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        db_table = "gst_sales_recon"
        ordering = ["-period_start"]
        constraints = [models.UniqueConstraint(fields=["registration", "period_start"], name="uniq_gst_sales_recon_per_period")]


class SalesDecisionKind(models.TextChoices):
    ACCEPT = "accept", "Leave it as it is"
    AMEND = "amend", "Amend it in a later GSTR-1"
    ADD_LATER = "add_later", "Add it in a later GSTR-1"
    CORRECT_3B = "correct_3b", "Put it right in a later GSTR-3B"
    FIX_BOOKS = "fix_books", "Correct the books"
    NOTE = "note", "Note"
    SIGN_OFF = "sign_off", "Signed off the period"


class GstSalesDecision(UUIDModel, FirmScopedModel):
    """What a person decided about one difference. Append-only; the latest for a line wins.

    ``line_key`` is a blind index of what the line is (an invoice's number, a state and rate) and ``figures_key`` of the figures that
    were decided on: when either side changes, the decision no longer covers the line and a person looks again.
    """

    recon = models.ForeignKey(GstSalesRecon, on_delete=models.CASCADE, related_name="decisions")
    line_key = models.CharField(max_length=64, blank=True, default="", db_index=True)
    figures_key = models.CharField(max_length=64, blank=True, default="")
    kind = models.CharField(max_length=16, choices=SalesDecisionKind.choices)
    note = models.TextField(blank=True, default="")
    decided_by = models.ForeignKey(User, on_delete=models.PROTECT, null=True, related_name="+")

    class Meta:
        db_table = "gst_sales_decision"
        ordering = ["created_at"]
