"""Plans, invoices and payments. Amounts are whole paise throughout; percentages round half up, once, per amount shown.

An invoice for a month charges each client the meter saw a person change something for in that month (usage.BILLABLE). The names
are frozen into the invoice, so what was charged for can always be read back, whatever happens to the client later.
"""

from __future__ import annotations

import datetime
import re
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation

from django.db import connection
from django.db.models import Count, Min, Q, Sum
from django.db.models.functions import Coalesce
from django.utils import timezone

from core.db.session import firm_context
from core.identifiers import is_valid_gstin
from core.models import Client, Firm
from platform_admin import usage
from platform_admin.http import NotFound, Refused
from platform_admin.meter import NO_CLIENT
from platform_admin.models import (
    BusinessDetails,
    CostLine,
    Invoice,
    Payment,
    Plan,
    Subscription,
    UsageDay,
)

GST_PERCENT = 18
MODES = ("bank", "upi", "cheque", "cash", "card")
_LOCK = 749_01  # one invoice is numbered at a time


def paise(value, label: str, *, minimum: int = 0) -> int:
    """Rupees as typed ("1,500.50") to paise. Refuses what is not an amount rather than guessing."""
    try:
        amount = Decimal(str(value if value not in (None, "") else "0").replace(",", "").strip()) * 100
    except InvalidOperation as exc:
        raise Refused(f"{label} must be an amount in rupees.") from exc
    if not amount.is_finite() or amount != amount.to_integral_value():
        raise Refused(f"{label} can have at most two decimals.")
    if not minimum <= amount <= 10**12:
        raise Refused(f"{label} must be {'more than zero' if minimum else 'zero or more'}.")
    return int(amount)


def percent(amount: int, rate: int) -> int:
    return int((Decimal(amount) * rate / 100).quantize(Decimal(1), ROUND_HALF_UP))


def whole(value, label: str, *, low: int = 0, high: int = 1_000_000) -> int:
    try:
        number = int(str(value if value not in (None, "") else 0))
    except ValueError as exc:
        raise Refused(f"{label} must be a whole number.") from exc
    if not low <= number <= high:
        raise Refused(f"{label} must be between {low} and {high}.")
    return number


def date(value, label: str, *, required: bool = False) -> datetime.date | None:
    if not value:
        if required:
            raise Refused(f"{label} is needed.")
        return None
    try:
        return datetime.date.fromisoformat(str(value))
    except ValueError as exc:
        raise Refused(f"{label} must be a date.") from exc


def gstin(value: str) -> str:
    value = value.replace(" ", "").upper()
    if value and not is_valid_gstin(value):
        raise Refused("That is not a valid GSTIN. Check it against the registration certificate.")
    return value


def state_code(value: str, tax_number: str) -> str:
    """Two digits, taken from the GSTIN when there is one: the number itself says which state it is registered in."""
    if tax_number:
        return tax_number[:2]
    if value and not re.fullmatch(r"\d{2}", value):
        raise Refused("The state code is two digits, such as 27 for Maharashtra.")
    return value


def business() -> BusinessDetails:
    return BusinessDetails.objects.filter(pk=1).first() or BusinessDetails()


def financial_year(day: datetime.date) -> str:
    start = day.year if day.month >= 4 else day.year - 1
    return f"{start}-{(start + 1) % 100:02d}"


# ---------------------------------------------------------------------------
# What a month comes to
# ---------------------------------------------------------------------------


def billable_ids(firm_id, start, end) -> list[str]:
    return [str(i) for i in UsageDay.objects.filter(target_firm=firm_id, day__gte=start, day__lt=end, measure__in=usage.BILLABLE)
            .exclude(target_client=NO_CLIENT).values_list("target_client", flat=True).distinct()]


def billable_names(firm_id, start, end) -> list[str]:
    ids = billable_ids(firm_id, start, end)
    with firm_context(firm_id):
        names = {str(pk): name for pk, name in Client.objects.filter(firm_id=firm_id, pk__in=ids).values_list("id", "name")}
    return sorted(names.get(i, "A removed client") for i in ids)


def charge(plan: Plan, clients: int) -> tuple[int, int, int]:
    """(clients charged for, their price, what brings it up to the minimum)."""
    charged = max(clients - plan.included_clients, 0)
    amount = charged * plan.per_client_paise
    return charged, amount, max(plan.minimum_paise - amount, 0)


def on_trial(firm_id, end: datetime.date) -> bool:
    """A month whose last day is still inside the trial is free."""
    with firm_context(firm_id):
        ends = Firm.objects.filter(pk=firm_id).values_list("trial_ends_at", flat=True).first()
    return trial_covers(ends, end)


def trial_covers(ends, end: datetime.date) -> bool:
    return ends is not None and timezone.localtime(ends).date() >= end - datetime.timedelta(days=1)


def taxes(taxable: int, seller: dict, buyer: dict) -> dict:
    if not seller.get("gstin"):
        return {"cgst_paise": 0, "sgst_paise": 0, "igst_paise": 0}
    if (buyer.get("state_code") or seller["gstin"][:2]) == seller["gstin"][:2]:
        half = percent(taxable, GST_PERCENT // 2)
        return {"cgst_paise": half, "sgst_paise": half, "igst_paise": 0}
    return {"cgst_paise": 0, "sgst_paise": 0, "igst_paise": percent(taxable, GST_PERCENT)}


def draft(firm, *, month: str = "", extra: str = "", extra_paise: int = 0) -> dict:
    """What an invoice would say, worked out from the records as they are now. ``problem`` says why it cannot be issued yet."""
    subscription = Subscription.objects.select_related("plan").filter(target_firm=firm.id).first()
    own = business()
    seller = {"legal_name": own.legal_name, "address": own.address, "gstin": own.gstin, "sac": own.sac, "email": own.email}
    buyer = {"legal_name": (subscription and subscription.legal_name) or firm.name, "address": subscription.address if subscription else "",
             "gstin": subscription.gstin if subscription else "", "state_code": subscription.state_code if subscription else "",
             "email": subscription.email if subscription else ""}
    lines, clients, warnings, problem, start = [], [], [], "", None
    if month:
        try:
            start, end = usage.bounds(month)
        except ValueError as exc:
            raise Refused("Give a month as YYYY-MM.") from exc
        today, since = timezone.localdate(), UsageDay.objects.aggregate(first=Min("day"))["first"]
        clients = billable_names(firm.id, start, end)
        if subscription is None:
            problem = "Put the firm on a plan first."
        elif since is None or since >= end:
            problem = "Usage was not being counted in that month, so there is nothing to charge from."
        elif end > today:
            problem = "The month has not ended. This is what it comes to so far."
        elif already := month_invoice(firm.id, start):
            problem = f"{already.number} already charges for this month. Credit it in full before issuing another."
        if since and start < since < end:
            warnings.append(f"Usage was only counted from {since:%d %b %Y}, so earlier work in the month is not in this.")
        if subscription is not None:
            plan = subscription.plan
            if on_trial(firm.id, end):
                lines.append({"text": f"{len(clients)} clients, free during the trial", "amount_paise": 0})
            else:
                charged, amount, topping = charge(plan, len(clients))
                free = f" ({plan.included_clients} more included)" if plan.included_clients and len(clients) > plan.included_clients else ""
                lines.append({"text": f"{charged} billable clients at ₹{Decimal(plan.per_client_paise) / 100:,.2f}{free}", "amount_paise": amount})
                if topping:
                    lines.append({"text": f"Up to the minimum monthly charge of ₹{Decimal(plan.minimum_paise) / 100:,.2f}", "amount_paise": topping})
                if subscription.discount_percent and (subscription.discount_until is None or subscription.discount_until >= end - datetime.timedelta(days=1)):
                    lines.append({"text": f"Discount, {subscription.discount_percent}%",
                                  "amount_paise": -percent(amount + topping, subscription.discount_percent)})
    if extra or extra_paise:
        if not extra or not extra_paise:
            raise Refused("An extra line needs both a description and an amount.")
        lines.append({"text": extra, "amount_paise": extra_paise})
    if not lines and not problem:
        raise Refused("Choose a month, or add a line to charge for.")
    taxable = sum(line["amount_paise"] for line in lines)
    tax = taxes(taxable, seller, buyer)
    if not problem and taxable <= 0:
        problem = "There is nothing to charge."
    if not problem and not own.legal_name:
        problem = "Fill in your business name under Settings first: an invoice has to say who it is from."
    return {"month": start, "lines": lines, "clients": clients, "seller": seller, "buyer": buyer, "taxable_paise": taxable, **tax,
            "total_paise": taxable + sum(tax.values()), "warnings": warnings, "problem": problem}


# ---------------------------------------------------------------------------
# Issuing, crediting, being paid
# ---------------------------------------------------------------------------


def _numbered(kind: str, day: datetime.date) -> str:
    """The next number of the financial year, with no gaps. The lock is held until the invoice commits, so two cannot share one."""
    with connection.cursor() as cursor:
        cursor.execute("SELECT pg_advisory_xact_lock(%s)", [_LOCK])
    stem = f"{'AC' if kind == Invoice.INVOICE else 'CN'}/{financial_year(day)}/"
    return f"{stem}{Invoice.objects.filter(number__startswith=stem).count() + 1:04d}"


def month_invoice(firm_id, start):
    """The invoice that already charges the firm for the month, unless it has been credited in full."""
    for row in Invoice.objects.filter(target_firm=firm_id, kind=Invoice.INVOICE, month=start):
        if credited(row) < row.total_paise:
            return row
    return None


def credited(invoice) -> int:
    return invoice.credits.aggregate(t=Sum("total_paise"))["t"] or 0


def settled(invoice) -> int:
    sums = invoice.payments.aggregate(cash=Sum("amount_paise"), tds=Sum("tds_paise"))
    return (sums["cash"] or 0) + (sums["tds"] or 0)


def issue(firm, **what) -> Invoice:
    day = timezone.localdate()
    number = _numbered(Invoice.INVOICE, day)  # the lock comes first, so the check for an earlier invoice is still true when this one is written
    made = draft(firm, **what)
    if made["problem"]:
        raise Refused(made["problem"])
    del made["problem"], made["warnings"]
    return Invoice.objects.create(kind=Invoice.INVOICE, number=number, issued_on=day, target_firm=firm.id, firm_name=firm.name,
                                  due_on=day + datetime.timedelta(days=business().due_days), **made)


def find(invoice_id) -> Invoice:
    row = Invoice.objects.filter(pk=invoice_id).first()
    if row is None:
        raise NotFound("That invoice does not exist.")
    return row


def credit(invoice: Invoice, amount: int, reason: str) -> Invoice:
    if invoice.kind != Invoice.INVOICE:
        raise Refused("Only an invoice can be credited.")
    day = timezone.localdate()
    number = _numbered(Invoice.CREDIT, day)
    left = invoice.total_paise - credited(invoice)
    if amount > left:
        raise Refused(f"At most ₹{Decimal(left) / 100:,.2f} of this invoice is left to credit.")
    # The credit takes back tax in the proportion the invoice charged it; the taxable part takes the rounding.
    share = {name: int((Decimal(amount) * getattr(invoice, name) / invoice.total_paise).quantize(Decimal(1), ROUND_HALF_UP))
             for name in ("cgst_paise", "sgst_paise", "igst_paise")}
    return Invoice.objects.create(
        kind=Invoice.CREDIT, number=number, issued_on=day, target_firm=invoice.target_firm, firm_name=invoice.firm_name,
        month=invoice.month, against=invoice, seller=invoice.seller, buyer=invoice.buyer,
        lines=[{"text": f"Credit against {invoice.number}: {reason}", "amount_paise": amount - sum(share.values())}],
        taxable_paise=amount - sum(share.values()), total_paise=amount, **share)


def pay(invoice: Invoice, *, amount: int, tds: int, on: datetime.date, mode: str, reference: str) -> Payment:
    if invoice.kind != Invoice.INVOICE:
        raise Refused("A payment is recorded against an invoice.")
    if mode not in MODES:
        raise Refused("Choose how it was paid.")
    if on > timezone.localdate():
        raise Refused("That date has not come yet.")
    with connection.cursor() as cursor:  # two payments at once must not both fit into what is left
        cursor.execute("SELECT pg_advisory_xact_lock(%s)", [_LOCK])
    left = invoice.total_paise - credited(invoice) - settled(invoice)
    if amount + tds <= 0:
        raise Refused("Enter what was received.")
    if amount + tds > left:
        raise Refused(f"Only ₹{Decimal(max(left, 0)) / 100:,.2f} is outstanding on this invoice.")
    return Payment.objects.create(invoice=invoice, amount_paise=amount, tds_paise=tds, received_on=on, mode=mode, reference=reference)


def reverse(payment_id) -> Payment:
    row = Payment.objects.select_related("invoice").filter(pk=payment_id).first()
    if row is None:
        raise NotFound("That payment does not exist.")
    if row.reverses_id or Payment.objects.filter(reverses=row).exists():
        raise Refused("That payment has already been reversed.")
    return Payment.objects.create(invoice=row.invoice, amount_paise=-row.amount_paise, tds_paise=-row.tds_paise,
                                  received_on=timezone.localdate(), mode=row.mode, reference=row.reference, reverses=row)


# ---------------------------------------------------------------------------
# Reading it back
# ---------------------------------------------------------------------------


def _day(value):
    return value.isoformat() if value else None


def plan_row(p: Plan) -> dict:
    return {"id": str(p.pk), "name": p.name, "version": p.version, "per_client_paise": p.per_client_paise,
            "minimum_paise": p.minimum_paise, "included_clients": p.included_clients, "at": p.at.isoformat()}


def subscription_row(s: Subscription | None) -> dict | None:
    return s and {"plan": plan_row(s.plan), "discount_percent": s.discount_percent, "discount_until": _day(s.discount_until),
                  "legal_name": s.legal_name, "gstin": s.gstin, "state_code": s.state_code, "address": s.address, "email": s.email}


def business_row() -> dict:
    b = business()
    return {"legal_name": b.legal_name, "address": b.address, "gstin": b.gstin, "sac": b.sac, "email": b.email, "due_days": b.due_days,
            "usd_rate": str(b.usd_rate.normalize()) if b.usd_rate else ""}


def invoice_rows(**where) -> list[dict]:
    """Invoices and credit notes, newest first, each invoice with what has been settled. Three queries however many there are."""
    rows = list(Invoice.objects.filter(**where).select_related("against"))
    mine = [r.pk for r in rows]
    back = dict(Invoice.objects.filter(against__in=mine).values_list("against").annotate(Sum("total_paise")))
    paid = {r["invoice"]: r for r in Payment.objects.filter(invoice__in=mine).values("invoice").annotate(cash=Sum("amount_paise"), tds=Sum("tds_paise"))}
    today, out = timezone.localdate(), []
    for r in rows:
        sums = paid.get(r.pk, {"cash": 0, "tds": 0})
        left = 0 if r.kind == Invoice.CREDIT else r.total_paise - back.get(r.pk, 0) - sums["cash"] - sums["tds"]
        state = ("credit" if r.kind == Invoice.CREDIT else "credited" if back.get(r.pk, 0) >= r.total_paise and left == 0 else
                 "refund_due" if left < 0 else "paid" if left == 0 else "overdue" if r.due_on and r.due_on < today else "due")
        out.append({"id": str(r.pk), "kind": r.kind, "number": r.number, "firm_id": str(r.target_firm), "firm_name": r.firm_name,
                    "month": _day(r.month), "issued_on": _day(r.issued_on), "due_on": _day(r.due_on), "taxable_paise": r.taxable_paise,
                    "tax_paise": r.cgst_paise + r.sgst_paise + r.igst_paise, "total_paise": r.total_paise,
                    "credited_paise": back.get(r.pk, 0), "paid_paise": sums["cash"], "tds_paise": sums["tds"], "left_paise": left,
                    "against": r.against.number if r.against_id else None, "state": state})
    return out


def payment_rows(**where) -> list[dict]:
    rows = Payment.objects.filter(**where).select_related("invoice", "reverses")
    undone = set(Payment.objects.filter(reverses__isnull=False).values_list("reverses", flat=True))
    return [{"id": str(p.pk), "invoice": p.invoice.number, "firm_id": str(p.invoice.target_firm), "firm_name": p.invoice.firm_name,
             "received_on": _day(p.received_on), "amount_paise": p.amount_paise, "tds_paise": p.tds_paise, "mode": p.mode,
             "reference": p.reference, "reversal": p.reverses_id is not None, "reversed": p.pk in undone} for p in rows]


def invoiced(start: datetime.date, end: datetime.date) -> dict[str, int]:
    """What each firm was invoiced for the month before tax, less credits. A one-off invoice belongs to the month it was issued in."""
    return _invoiced(start, end).get(start, {})


def invoiced_by_month(months: list[str]) -> dict[str, dict[str, int]]:
    """The same for months in a row, read once."""
    rows = _invoiced(usage.bounds(months[0])[0], usage.bounds(months[-1])[1])
    return {m: rows.get(usage.bounds(m)[0], {}) for m in months}


def _invoiced(start: datetime.date, end: datetime.date) -> dict[datetime.date, dict[str, int]]:
    out: dict[datetime.date, dict[str, int]] = {}
    for r in Invoice.objects.filter(Q(month__gte=start, month__lt=end) | Q(month__isnull=True, issued_on__gte=start, issued_on__lt=end)):
        month = out.setdefault(r.month or r.issued_on.replace(day=1), {})
        month[str(r.target_firm)] = month.get(str(r.target_firm), 0) + (r.taxable_paise if r.kind == Invoice.INVOICE else -r.taxable_paise)
    return out


def by_firm(month: str, firms) -> list[dict]:
    """Each firm's month: its plan, what it comes to before tax, what was invoiced, and what the firm cost (platform_admin.costs)."""
    from platform_admin import costs

    start, end = usage.bounds(month)
    plans = {str(s.target_firm): s for s in Subscription.objects.select_related("plan")}
    active = {str(r["target_firm"]): r["n"] for r in UsageDay.objects.filter(day__gte=start, day__lt=end, measure__in=usage.BILLABLE)
              .exclude(target_client=NO_CLIENT).values("target_firm").annotate(n=Count("target_client", distinct=True))}
    spent, billed, left = costs.by_firm(costs.divided(month)), invoiced(start, end), {}
    for r in invoice_rows():
        left[r["firm_id"]] = left.get(r["firm_id"], 0) + r["left_paise"]
    out = []
    for f in firms:
        key, s = str(f.id), plans.get(str(f.id))
        clients, cost = active.get(key, 0), spent[key]["gross"] if key in spent else 0
        estimate = None
        if s is not None:
            _n, amount, topping = charge(s.plan, clients)
            estimate = 0 if trial_covers(f.trial_ends_at, end) else amount + topping
            if estimate and s.discount_percent and (s.discount_until is None or s.discount_until >= end - datetime.timedelta(days=1)):
                estimate -= percent(estimate, s.discount_percent)
        out.append({"firm_id": key, "name": f.name, "plan": str(s.plan) if s else None, "billable_clients": clients, "estimate_paise": estimate,
                    "invoiced_paise": billed.get(key), "cost_paise": cost, "left_paise": left.get(key, 0)})
    return out


def ledger(year: str) -> list[dict]:
    """Every invoice, credit note and payment of a financial year, oldest first, straight from their own records."""
    if not re.fullmatch(r"\d{4}-\d{2}", year):
        raise Refused("Give a financial year such as 2026-27.")
    start, end = datetime.date(int(year[:4]), 4, 1), datetime.date(int(year[:4]) + 1, 4, 1)
    rows = []
    for r in Invoice.objects.filter(issued_on__gte=start, issued_on__lt=end):
        sign = 1 if r.kind == Invoice.INVOICE else -1
        rows.append({"id": str(r.pk), "on": r.issued_on.isoformat(), "at": r.at.isoformat(), "firm_name": r.firm_name, "entry": r.kind, "evidence": r.number,
                     "billed_paise": sign * r.total_paise, "in_paise": 0, "tds_paise": 0, "out_paise": 0})
    for p in Payment.objects.filter(received_on__gte=start, received_on__lt=end).select_related("invoice"):
        rows.append({"id": str(p.pk), "on": p.received_on.isoformat(), "at": p.at.isoformat(), "firm_name": p.invoice.firm_name,
                     "entry": "reversal" if p.reverses_id else "payment", "evidence": " ".join(x for x in (p.invoice.number, p.reference) if x),
                     "billed_paise": 0, "in_paise": p.amount_paise, "tds_paise": p.tds_paise, "out_paise": 0})
    return sorted(rows, key=lambda r: (r["on"], r["at"]))


def cost_ledger(year: str) -> list[dict]:
    """The year's bill lines at what was paid after credits, and AI calls no bill covers yet at what they are worked out to cost."""
    from platform_admin import costs

    start, end = datetime.date(int(year[:4]), 4, 1), datetime.date(int(year[:4]) + 1, 4, 1)

    def row(key, on, entry, evidence, out):
        return {"id": key, "on": on, "at": "", "firm_name": "", "entry": entry, "evidence": evidence, "billed_paise": 0, "in_paise": 0,
                "tds_paise": 0, "out_paise": out}

    # A bill belongs to the day it was paid, whatever months it is spread over; one with no such day, to the end of its own.
    kept = CostLine.objects.annotate(on=Coalesce("paid_on", "end")).filter(on__gte=start, on__lt=end)
    out = [row(f"cost:{r.pk}", r.on.isoformat(), "cost", " ".join(x for x in (r.vendor, r.service, r.reference) if x), r.gross_paise - r.credit_paise)
           for r in kept if r.gross_paise != r.credit_paise]
    months, month = [], start
    while month < min(end, timezone.localdate() + datetime.timedelta(days=1)):
        months.append(month)
        month = (month + datetime.timedelta(days=32)).replace(day=1)
    window = costs.Window([f"{m:%Y-%m}" for m in months]) if months else None
    for month in months:
        for x in costs.lines(f"{month:%Y-%m}", window):
            if x.kind == "estimated" and x.gross:
                out.append(row(f"ai:{month}:{x.service}", x.end.isoformat(), "ai_cost", f"{x.service}, calls in {month:%b %Y}", x.gross))
    return out
