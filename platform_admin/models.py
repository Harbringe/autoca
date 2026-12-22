"""The permanent record of what the platform owner did. Insert-only in the database (migration 0001)."""

from __future__ import annotations

import uuid

from django.conf import settings
from django.db import models
from django.utils import timezone


class UsageDay(models.Model):
    """How much of one thing one firm's client used on one day. Written by platform_admin.meter."""

    target_firm = models.UUIDField()
    target_client = models.UUIDField()  # all zeros: not tied to a client
    day = models.DateField()
    measure = models.CharField(max_length=24)
    value = models.BigIntegerField(default=0)

    class Meta:
        db_table = "platform_usage_day"
        constraints = [models.UniqueConstraint(fields=["target_firm", "target_client", "day", "measure"], name="uq_usage_day")]
        indexes = [models.Index(fields=["day", "target_firm"], name="idx_usage_day_firm")]

    def __str__(self) -> str:
        return f"{self.day} {self.measure} {self.value}"


class AdminAction(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    at = models.DateTimeField(default=timezone.now, db_index=True)
    actor_id = models.UUIDField()
    # Copies, not links: the record must read the same after the person or firm is gone.
    actor_email = models.EmailField()
    action = models.CharField(max_length=40)
    target_type = models.CharField(max_length=20, blank=True, default="")
    target_id = models.CharField(max_length=64, blank=True, default="")
    target_label = models.CharField(max_length=255, blank=True, default="")
    # Deliberately not named firm_id: this is the platform's table, not one firm's.
    target_firm = models.UUIDField(null=True, blank=True, db_index=True)
    before = models.JSONField(default=dict, blank=True)
    after = models.JSONField(default=dict, blank=True)
    reason = models.TextField(blank=True, default="")
    ip_address = models.GenericIPAddressField(null=True, blank=True)
    request_id = models.CharField(max_length=64, blank=True, default="")

    class Meta:
        db_table = "platform_admin_action"
        ordering = ["-at"]

    def __str__(self) -> str:
        return f"{self.action} {self.target_label}"


class AccountControl(models.Model):
    """What a firm may do. Insert-only: the newest row is the current state, the rest are its history."""

    ACTIVE, READ_ONLY = "active", "read_only"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    at = models.DateTimeField(default=timezone.now)
    target_firm = models.UUIDField()
    state = models.CharField(max_length=12)
    message = models.CharField(max_length=500, blank=True, default="")
    #: The last day it applies; it lifts by itself after. Empty: until someone lifts it.
    until = models.DateField(null=True, blank=True)

    class Meta:
        db_table = "platform_account_control"
        indexes = [models.Index(fields=["target_firm", "-at"], name="idx_control_firm_at")]

    def __str__(self) -> str:
        return f"{self.target_firm} {self.state}"


class Notice(models.Model):
    """An announcement shown at the top of the firm app. No firm means every firm."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    at = models.DateTimeField(default=timezone.now)
    message = models.CharField(max_length=500)
    target_firm = models.UUIDField(null=True, blank=True)
    until = models.DateField()
    ended_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        db_table = "platform_notice"

    def __str__(self) -> str:
        return self.message[:60]


class FirmNote(models.Model):
    """The platform owner's private note about a firm. Never sent to the firm app."""

    target_firm = models.UUIDField(primary_key=True)
    text = models.TextField(blank=True, default="")
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = "platform_firm_note"

    def __str__(self) -> str:
        return str(self.target_firm)


# --- Billing. All amounts are whole paise. Plans, invoices and payments are insert-only: a mistake is corrected by a new row.


class Plan(models.Model):
    """One version of a plan's price. A firm keeps the version it was put on until someone moves it."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    at = models.DateTimeField(default=timezone.now)
    name = models.CharField(max_length=60)
    version = models.PositiveIntegerField()
    per_client_paise = models.BigIntegerField()
    minimum_paise = models.BigIntegerField(default=0)
    included_clients = models.PositiveIntegerField(default=0)

    class Meta:
        db_table = "platform_plan"
        ordering = ["name", "-version"]
        constraints = [models.UniqueConstraint(fields=["name", "version"], name="uq_plan_version")]

    def __str__(self) -> str:
        return f"{self.name}, version {self.version}"


class Subscription(models.Model):
    """Which plan a firm is on, and who its invoices are made out to. Every change is an AdminAction."""

    target_firm = models.UUIDField(primary_key=True)
    plan = models.ForeignKey(Plan, on_delete=models.PROTECT, related_name="+")
    discount_percent = models.PositiveSmallIntegerField(default=0)
    discount_until = models.DateField(null=True, blank=True)
    legal_name = models.CharField(max_length=255, blank=True, default="")
    gstin = models.CharField(max_length=15, blank=True, default="")
    state_code = models.CharField(max_length=2, blank=True, default="")
    address = models.CharField(max_length=500, blank=True, default="")
    email = models.EmailField(blank=True, default="")

    class Meta:
        db_table = "platform_subscription"

    def __str__(self) -> str:
        return str(self.target_firm)


class BusinessDetails(models.Model):
    """Whose invoices these are. One row. With no GSTIN, invoices carry no GST."""

    id = models.PositiveSmallIntegerField(primary_key=True, default=1)
    legal_name = models.CharField(max_length=255, blank=True, default="")
    address = models.CharField(max_length=500, blank=True, default="")
    gstin = models.CharField(max_length=15, blank=True, default="")
    sac = models.CharField(max_length=8, blank=True, default="")
    email = models.EmailField(blank=True, default="")
    due_days = models.PositiveSmallIntegerField(default=15)
    #: Rupees to the dollar for what no bill has priced yet. Empty: the rate in settings.
    usd_rate = models.DecimalField(max_digits=10, decimal_places=4, null=True, blank=True)

    class Meta:
        db_table = "platform_business"

    def __str__(self) -> str:
        return self.legal_name


class Invoice(models.Model):
    """An invoice or a credit note, as issued. Everything needed to print it again is copied in, so nothing later changes it."""

    INVOICE, CREDIT = "invoice", "credit"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    at = models.DateTimeField(default=timezone.now)
    kind = models.CharField(max_length=8)
    number = models.CharField(max_length=16, unique=True)
    issued_on = models.DateField()
    due_on = models.DateField(null=True, blank=True)
    target_firm = models.UUIDField(db_index=True)
    firm_name = models.CharField(max_length=255)
    #: First day of the month charged for; empty for a one-off invoice.
    month = models.DateField(null=True, blank=True)
    against = models.ForeignKey("self", null=True, blank=True, on_delete=models.PROTECT, related_name="credits")
    #: [{"text", "amount_paise"}], and the clients charged for by name.
    lines = models.JSONField(default=list)
    clients = models.JSONField(default=list, blank=True)
    seller = models.JSONField(default=dict)
    buyer = models.JSONField(default=dict)
    taxable_paise = models.BigIntegerField()
    cgst_paise = models.BigIntegerField(default=0)
    sgst_paise = models.BigIntegerField(default=0)
    igst_paise = models.BigIntegerField(default=0)
    total_paise = models.BigIntegerField()

    class Meta:
        db_table = "platform_invoice"
        ordering = ["-at"]

    def __str__(self) -> str:
        return self.number


class Payment(models.Model):
    """Money received against an invoice. A reversal is a second row with the amounts negated."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    at = models.DateTimeField(default=timezone.now)
    invoice = models.ForeignKey(Invoice, on_delete=models.PROTECT, related_name="payments")
    received_on = models.DateField()
    amount_paise = models.BigIntegerField()
    #: Tax the firm deducted and paid to the government for us: settles the invoice without being cash.
    tds_paise = models.BigIntegerField(default=0)
    mode = models.CharField(max_length=12)
    reference = models.CharField(max_length=80, blank=True, default="")
    reverses = models.OneToOneField("self", null=True, blank=True, on_delete=models.PROTECT, related_name="reversed_by")

    class Meta:
        db_table = "platform_payment"
        ordering = ["-at"]

    def __str__(self) -> str:
        return f"{self.received_on} {self.amount_paise}"


# --- What the platform costs. Bill lines are insert-only: a mistake, or a provider's later change, is another row.


class CostLine(models.Model):
    """One line of a bill as the provider wrote it, and what it came to in rupees. Credits are kept beside the price, never netted
    away: what credits pay for today is what has to be paid for once they run out."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    at = models.DateTimeField(default=timezone.now)
    source = models.CharField(max_length=8, default="manual")
    vendor = models.CharField(max_length=60)
    service = models.CharField(max_length=120, blank=True, default="")
    category = models.CharField(max_length=12)
    #: How it is divided between firms (platform_admin.costs.RULES).
    split = models.CharField(max_length=8)
    target_firm = models.UUIDField(null=True, blank=True)
    start = models.DateField(db_index=True)
    end = models.DateField()
    currency = models.CharField(max_length=3, default="INR")
    #: The bill's own figures, every decimal kept: some lines are fractions of a cent.
    gross = models.DecimalField(max_digits=20, decimal_places=10)
    credit = models.DecimalField(max_digits=20, decimal_places=10, default=0)
    rate = models.DecimalField(max_digits=14, decimal_places=8, default=1)
    gross_paise = models.BigIntegerField()
    credit_paise = models.BigIntegerField(default=0)
    #: Nobody said what the bank charged, so ``rate`` is only the usual one.
    rate_assumed = models.BooleanField(default=False)
    #: For AI: the models the bill is for. Their calls stop being estimated and divide the bill. Empty: every model.
    ai_models = models.JSONField(default=list)
    #: When the money left. Empty for a bill that falls in its own month.
    paid_on = models.DateField(null=True, blank=True)
    reference = models.CharField(max_length=80, blank=True, default="")
    reverses = models.OneToOneField("self", null=True, blank=True, on_delete=models.PROTECT, related_name="reversed_by")

    class Meta:
        db_table = "platform_cost_line"
        ordering = ["-start", "vendor", "-gross_paise", "at"]

    def __str__(self) -> str:
        return f"{self.vendor} {self.service} {self.start:%b %Y}"


class CostRunning(models.Model):
    """A provider's figures for a month that has not closed. Replaced at each fetch, and unused once the month has its bill."""

    month = models.DateField(primary_key=True)
    taken_at = models.DateTimeField()
    #: {service: [price, credit]} in dollars, as text so no decimal is lost.
    services = models.JSONField(default=dict)

    class Meta:
        db_table = "platform_cost_running"

    def __str__(self) -> str:
        return f"{self.month:%b %Y} so far"


class AlertDismissal(models.Model):
    """An alert the owner has dealt with. The key names the occasion, so the same trouble next month is a new alert."""

    key = models.CharField(max_length=160, primary_key=True)
    at = models.DateTimeField(default=timezone.now)
    reason = models.CharField(max_length=500, blank=True, default="")

    class Meta:
        db_table = "platform_alert_dismissal"

    def __str__(self) -> str:
        return self.key


class FirmLog(models.Model):
    """A call, an email or a problem with a firm, dated. Private to the platform owner."""

    KINDS = ("call", "email", "problem", "note")

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    at = models.DateTimeField(default=timezone.now)
    target_firm = models.UUIDField(db_index=True)
    kind = models.CharField(max_length=8)
    text = models.TextField()
    #: For a problem: when it was settled. Empty while it is open.
    settled_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        db_table = "platform_firm_log"
        ordering = ["-at"]

    def __str__(self) -> str:
        return self.text[:60]


class SupportAgent(models.Model):
    """An account that may answer tickets and see nothing else. It belongs to no firm and is not a superuser."""

    user = models.OneToOneField(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, primary_key=True, related_name="support_agent")
    is_active = models.BooleanField(default=True)
    added_at = models.DateTimeField(default=timezone.now)

    class Meta:
        db_table = "platform_support_agent"

    def __str__(self) -> str:
        return str(self.user_id)


class Ticket(models.Model):
    """What a firm asked support. The id is the number people quote. Row security (migration 0006): the firm it belongs to, or the desk."""

    #: Open: waiting for us. Waiting: we answered and it is the firm's turn.
    OPEN, WAITING, RESOLVED = "open", "waiting", "resolved"
    STATES = (OPEN, WAITING, RESOLVED)
    PRIORITIES = ("low", "normal", "high", "urgent")
    TOPICS = ("problem", "question", "billing", "request")

    id = models.BigAutoField(primary_key=True)
    target_firm = models.UUIDField(db_index=True)
    # Copies: a support agent cannot read the list of firms, and the ticket must read the same after someone leaves.
    firm_name = models.CharField(max_length=255)
    opened_by = models.UUIDField()
    opened_by_name = models.CharField(max_length=255)
    opened_by_email = models.EmailField()
    subject = models.CharField(max_length=160)
    topic = models.CharField(max_length=12)
    priority = models.CharField(max_length=8, default="normal")
    state = models.CharField(max_length=8, default=OPEN)
    assigned_to = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name="+")
    created_at = models.DateTimeField(default=timezone.now)
    #: The last reply or change of state the firm can see. A private note does not move it.
    updated_at = models.DateTimeField(default=timezone.now)
    #: Since when the firm has been waiting for us. Empty while it is not our turn.
    waiting_since = models.DateTimeField(null=True, blank=True, default=timezone.now)
    first_reply_at = models.DateTimeField(null=True, blank=True)
    last_reply_at = models.DateTimeField(null=True, blank=True)
    resolved_at = models.DateTimeField(null=True, blank=True)
    #: When the person who asked last looked.
    seen_at = models.DateTimeField(null=True, blank=True)
    #: What was sent along to find the fault (context.py). Written once, when the ticket is made.
    details = models.JSONField(default=dict, db_default={}, blank=True)

    class Meta:
        db_table = "platform_ticket"
        ordering = ["-updated_at"]
        indexes = [models.Index(fields=["state", "-updated_at"], name="idx_ticket_state")]

    def __str__(self) -> str:
        return f"#{self.pk} {self.subject}"


class TicketEntry(models.Model):
    """One line of a ticket's story. Insert-only, so who had it and when is never lost."""

    #: The firm sees replies and states. Notes and changes at the desk are ours alone, and row security says so too.
    REPLY, STATE, NOTE, CHANGE = "reply", "state", "note", "change"
    PUBLIC = (REPLY, STATE)

    ticket = models.ForeignKey(Ticket, on_delete=models.PROTECT, related_name="entries")
    target_firm = models.UUIDField()
    at = models.DateTimeField(default=timezone.now)
    kind = models.CharField(max_length=8)
    from_firm = models.BooleanField(default=False)
    author = models.UUIDField()
    author_name = models.CharField(max_length=255)
    text = models.TextField()

    class Meta:
        db_table = "platform_ticket_entry"
        ordering = ["at", "id"]

    def __str__(self) -> str:
        return self.text[:60]


class TicketFile(models.Model):
    """A picture, recording or document sent with a line of a ticket. Insert-only, and it lives in the firm's part of storage."""

    id = models.UUIDField(primary_key=True)
    entry = models.ForeignKey(TicketEntry, on_delete=models.PROTECT, related_name="files")
    ticket = models.ForeignKey(Ticket, on_delete=models.PROTECT, related_name="files")
    target_firm = models.UUIDField(db_index=True)
    #: Sent with a private note: row security hides it from the firm.
    private = models.BooleanField(default=False)
    name = models.CharField(max_length=120)
    content_type = models.CharField(max_length=100)
    size = models.BigIntegerField()
    key = models.CharField(max_length=255)
    at = models.DateTimeField(default=timezone.now)

    class Meta:
        db_table = "platform_ticket_file"
        ordering = ["at", "id"]

    def __str__(self) -> str:
        return self.name


class TicketPresence(models.Model):
    """Who on each side has the ticket open just now, and whether they are writing. Out of date after seconds; never history."""

    ticket = models.ForeignKey(Ticket, on_delete=models.CASCADE, related_name="+")
    target_firm = models.UUIDField()
    from_firm = models.BooleanField()
    name = models.CharField(max_length=255)
    at = models.DateTimeField()
    typing_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        db_table = "platform_ticket_presence"
        constraints = [models.UniqueConstraint(fields=["ticket", "from_firm"], name="uniq_ticket_presence_side")]

    def __str__(self) -> str:
        return self.name
