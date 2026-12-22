"""The admin's API for access, announcements, notes, billing, security and the state of the system. Firms and people are in views.py."""

from __future__ import annotations

import datetime
from collections import Counter
from decimal import Decimal, InvalidOperation

from django.conf import settings
from django.contrib.sessions.models import Session
from django.db import connection
from django.db.models import Count, Max, Q, Sum
from django.http import JsonResponse
from django.utils import timezone
from django_otp.plugins.otp_totp.models import TOTPDevice

from core.models import JobStatus, User
from platform_admin import billing, control
from platform_admin.http import NotFound, Refused, body, endpoint, text
from platform_admin.models import (
    AccountControl,
    BusinessDetails,
    FirmNote,
    Notice,
    Plan,
    Subscription,
    UsageDay,
)
from platform_admin.record import record
from platform_admin.sessions import end_sessions
from superadmin.models import PlatformFirmStats, PlatformJob, PlatformMembership
from usage.models import Outcome, UsageEvent

REASON = "Give a reason. It is kept permanently."


def firm_or_404(firm_id):
    row = PlatformFirmStats.objects.filter(id=firm_id).first()
    if row is None:
        raise NotFound("That firm does not exist.")
    return row


def access_row(firm_id) -> dict:
    row = control.restriction(firm_id)
    return {"state": row.state if row else AccountControl.ACTIVE, "message": row.message if row else "",
            "until": row.until.isoformat() if row and row.until else None}


# --- access, notes, sessions, announcements


@endpoint("POST")
def firm_access(request, firm_id):
    data = body(request)
    firm, reason = firm_or_404(firm_id), text(data, "reason", required=REASON)
    state = text(data, "state")
    if state not in (AccountControl.ACTIVE, AccountControl.READ_ONLY):
        raise Refused("Choose what the firm may do.")
    limited = state == AccountControl.READ_ONLY
    until = billing.date(data.get("until"), "The last day") if limited else None
    if until and until < timezone.localdate():
        raise Refused("The last day has already passed.")
    before = access_row(firm_id)
    AccountControl.objects.create(target_firm=firm_id, state=state, message=text(data, "message") if limited else "", until=until)
    record(request, "firm.access", target_type="firm", target_id=firm_id, target_label=firm.name, firm=firm_id, before=before,
           after=access_row(firm_id), reason=reason)
    return JsonResponse({})


@endpoint("POST")
def firm_sessions(request, firm_id):
    firm, reason = firm_or_404(firm_id), text(body(request), "reason", required=REASON)
    ended = sum(end_sessions(u) for u in User.objects.filter(pk__in=PlatformMembership.objects.filter(firm_id=firm_id).values_list("user_id", flat=True)))
    record(request, "firm.sessions", target_type="firm", target_id=firm_id, target_label=firm.name, firm=firm_id,
           after={"sessions_ended": ended}, reason=reason)
    return JsonResponse({"ended": ended})


@endpoint("POST")
def firm_note(request, firm_id):
    firm, words = firm_or_404(firm_id), text(body(request), "text", limit=5000)
    FirmNote.objects.update_or_create(target_firm=firm_id, defaults={"text": words})
    record(request, "firm.note", target_type="firm", target_id=firm_id, target_label=firm.name, firm=firm_id)
    return JsonResponse({})


@endpoint("GET", "POST")
def notices(request):
    if request.method == "GET":
        names = dict(PlatformFirmStats.objects.values_list("id", "name"))
        today = timezone.localdate()
        return JsonResponse({"notices": [
            {"id": str(n.pk), "message": n.message, "firm_name": names.get(n.target_firm, "A removed firm") if n.target_firm else None,
             "at": n.at.isoformat(), "until": n.until.isoformat(), "live": n.ended_at is None and n.until >= today}
            for n in Notice.objects.order_by("-at")[:200]]})
    data = body(request)
    message = text(data, "message", required="Write the message.")
    until = billing.date(data.get("until"), "The last day", required=True)
    if until < timezone.localdate():
        raise Refused("The last day has already passed.")
    firm = firm_or_404(data["firm_id"]) if data.get("firm_id") else None
    made = Notice.objects.create(message=message, until=until, target_firm=firm.id if firm else None)
    record(request, "notice.create", target_type="notice", target_id=made.pk, target_label=firm.name if firm else "Every firm",
           firm=firm.id if firm else None, after={"message": message, "until": until.isoformat()})
    return JsonResponse({"id": str(made.pk)}, status=201)


@endpoint("POST")
def notice_end(request, notice_id):
    row = Notice.objects.filter(pk=notice_id, ended_at__isnull=True).first()
    if row is None:
        raise NotFound("That announcement is no longer showing.")
    row.ended_at = timezone.now()
    row.save(update_fields=["ended_at"])
    record(request, "notice.end", target_type="notice", target_id=row.pk, target_label=row.message[:120], firm=row.target_firm)
    return JsonResponse({})


# --- billing


@endpoint("GET")
def billing_overview(request):
    month = request.GET.get("month") or timezone.localdate().strftime("%Y-%m")
    try:
        firms = billing.by_firm(month, PlatformFirmStats.objects.all().order_by("name"))
    except ValueError as exc:
        raise Refused("Give a month as YYYY-MM.") from exc
    since = UsageDay.objects.order_by("day").values_list("day", flat=True).first()
    return JsonResponse({
        "month": month, "since": since.isoformat() if since else None, "firms": firms,
        "invoices": billing.invoice_rows(), "payments": billing.payment_rows(), "plans": [billing.plan_row(p) for p in Plan.objects.all()],
        "business": billing.business_row(),
    })


@endpoint("GET")
def firm_billing(request, firm_id):
    firm_or_404(firm_id)
    row = Subscription.objects.select_related("plan").filter(target_firm=firm_id).first()
    return JsonResponse({
        "subscription": billing.subscription_row(row), "plans": [billing.plan_row(p) for p in Plan.objects.all()],
        "invoices": billing.invoice_rows(target_firm=firm_id), "payments": billing.payment_rows(invoice__target_firm=firm_id),
    })


@endpoint("GET")
def ledger(request):
    year = request.GET.get("year") or billing.financial_year(timezone.localdate())
    rows = billing.ledger(year)  # refuses a year that is not one
    return JsonResponse({"year": year, "rows": sorted(rows + billing.cost_ledger(year), key=lambda r: r["on"], reverse=True)})


@endpoint("POST")
def plans(request):
    data = body(request)
    name = text(data, "name", required="Give the plan a name.", limit=60)
    latest = Plan.objects.filter(name__iexact=name).order_by("-version").first()
    made = Plan.objects.create(
        name=latest.name if latest else name, version=latest.version + 1 if latest else 1,
        per_client_paise=billing.paise(data.get("per_client"), "The price per client"),
        minimum_paise=billing.paise(data.get("minimum"), "The minimum"),
        included_clients=billing.whole(data.get("included_clients"), "Clients included"))
    record(request, "plan.save", target_type="plan", target_id=made.pk, target_label=str(made),
           before={k: v for k, v in billing.plan_row(latest).items() if k.endswith(("paise", "clients"))} if latest else {},
           after={k: v for k, v in billing.plan_row(made).items() if k.endswith(("paise", "clients"))})
    return JsonResponse({"id": str(made.pk)}, status=201)


def _flat(row: dict | None) -> dict:
    return {} if row is None else {**row, "plan": f"{row['plan']['name']}, version {row['plan']['version']}"}


@endpoint("POST")
def subscription(request, firm_id):
    data = body(request)
    firm, reason = firm_or_404(firm_id), text(data, "reason", required=REASON)
    plan = Plan.objects.filter(pk=data.get("plan_id") or None).first()
    if plan is None:
        raise Refused("Choose a plan.")
    number = billing.gstin(text(data, "gstin", limit=20))
    before = billing.subscription_row(Subscription.objects.select_related("plan").filter(target_firm=firm_id).first())
    row, _new = Subscription.objects.update_or_create(target_firm=firm_id, defaults={
        "plan": plan, "discount_percent": billing.whole(data.get("discount_percent"), "The discount", high=100),
        "discount_until": billing.date(data.get("discount_until"), "The discount's last day"),
        "legal_name": text(data, "legal_name", limit=255), "gstin": number,
        "state_code": billing.state_code(text(data, "state_code", limit=5), number), "address": text(data, "address"),
        "email": text(data, "email", limit=254)})
    record(request, "subscription.set", target_type="firm", target_id=firm_id, target_label=firm.name, firm=firm_id,
           before=_flat(before), after=_flat(billing.subscription_row(row)), reason=reason)
    return JsonResponse({})


def _wanted(data: dict) -> dict:
    return {"month": text(data, "month", limit=7), "extra": text(data, "extra", limit=200),
            "extra_paise": billing.paise(data.get("extra_amount"), "The extra amount")}


@endpoint("POST")
def invoice_preview(request, firm_id):
    made = billing.draft(firm_or_404(firm_id), **_wanted(body(request)))
    return JsonResponse({**made, "month": made["month"].isoformat() if made["month"] else None})


@endpoint("POST")
def invoice_issue(request, firm_id):
    data = body(request)
    made = billing.issue(firm_or_404(firm_id), **_wanted(data))
    if data.get("total_paise") != made.total_paise:
        # Work done since the preview changed the bill. Rolled back, so no number is used up.
        raise Refused("The total has changed since you previewed it. Preview it again.")
    record(request, "invoice.issue", target_type="invoice", target_id=made.pk, target_label=f"{made.number}, {made.firm_name}", firm=firm_id,
           after={"total_paise": made.total_paise})
    return JsonResponse({"id": str(made.pk), "number": made.number}, status=201)


@endpoint("GET")
def invoice(request, invoice_id):
    row = billing.find(invoice_id)
    return JsonResponse({**billing.invoice_rows(pk=row.pk)[0], "lines": row.lines, "clients": row.clients, "seller": row.seller, "buyer": row.buyer,
                         "cgst_paise": row.cgst_paise, "sgst_paise": row.sgst_paise, "igst_paise": row.igst_paise,
                         "payments": billing.payment_rows(invoice=row)})


@endpoint("POST")
def invoice_credit(request, invoice_id):
    data = body(request)
    row, reason = billing.find(invoice_id), text(data, "reason", required=REASON, limit=200)
    made = billing.credit(row, billing.paise(data.get("amount"), "The credit", minimum=1), reason)
    record(request, "invoice.credit", target_type="invoice", target_id=made.pk, target_label=f"{made.number} against {row.number}",
           firm=row.target_firm, after={"total_paise": made.total_paise}, reason=reason)
    return JsonResponse({"number": made.number}, status=201)


@endpoint("POST")
def payment(request, invoice_id):
    data, row = body(request), billing.find(invoice_id)
    made = billing.pay(row, amount=billing.paise(data.get("amount"), "The amount"), tds=billing.paise(data.get("tds"), "The TDS"),
                       on=billing.date(data.get("received_on"), "The date", required=True), mode=text(data, "mode"), reference=text(data, "reference", limit=80))
    record(request, "payment.record", target_type="invoice", target_id=row.pk, target_label=f"{row.number}, {row.firm_name}", firm=row.target_firm,
           after={"amount_paise": made.amount_paise, "tds_paise": made.tds_paise, "reference": made.reference})
    return JsonResponse({}, status=201)


@endpoint("POST")
def payment_reverse(request, payment_id):
    reason = text(body(request), "reason", required=REASON)
    made = billing.reverse(payment_id)
    record(request, "payment.reverse", target_type="invoice", target_id=made.invoice_id, target_label=f"{made.invoice.number}, {made.invoice.firm_name}",
           firm=made.invoice.target_firm, after={"amount_paise": made.amount_paise, "tds_paise": made.tds_paise}, reason=reason)
    return JsonResponse({}, status=201)


def rate(value):
    """Rupees to the dollar as typed, or None for the rate in settings."""
    if value in (None, ""):
        return None
    try:
        number = Decimal(str(value))
    except InvalidOperation as exc:
        raise Refused("The dollar rate must be a number, such as 88.50.") from exc
    if not number.is_finite() or not 20 <= number <= 500:
        raise Refused("That does not look like a dollar rate in rupees.")
    return number


@endpoint("GET", "POST")
def business(request):
    if request.method == "POST":
        data, before = body(request), billing.business_row()
        BusinessDetails.objects.update_or_create(pk=1, defaults={
            "legal_name": text(data, "legal_name", limit=255), "address": text(data, "address"), "gstin": billing.gstin(text(data, "gstin", limit=20)),
            "sac": text(data, "sac", limit=8), "email": text(data, "email", limit=254),
            "due_days": billing.whole(data.get("due_days"), "Days to pay", high=180), "usd_rate": rate(data.get("usd_rate"))})
        record(request, "billing.settings", target_type="settings", target_label="Business details", before=before, after=billing.business_row())
    return JsonResponse({"business": billing.business_row(), "gst_percent": billing.GST_PERCENT})


# --- security and system


@endpoint("GET")
def security(request):
    """Everyone's second step, last sign-in and open sessions. A session is counted, never shown."""
    now = timezone.now()
    open_sessions = Counter(s.get_decoded().get("_auth_user_id") for s in Session.objects.filter(expire_date__gt=now).iterator())
    people = list(PlatformMembership.objects.all().order_by("firm_name", "email"))
    accounts = {u.pk: u for u in User.objects.filter(pk__in=[p.user_id for p in people])}
    enrolled = set(TOTPDevice.objects.filter(confirmed=True).values_list("user_id", flat=True))
    return JsonResponse({
        "people": [{
            "membership_id": str(p.id), "email": p.email, "full_name": p.full_name, "firm_id": str(p.firm_id), "firm_name": p.firm_name,
            "role": "OWNER" if p.is_owner else p.role, "is_active": p.is_active, "two_step": p.user_id in enrolled,
            "last_login": accounts[p.user_id].last_login.isoformat() if p.user_id in accounts and accounts[p.user_id].last_login else None,
            "sessions": open_sessions.get(str(p.user_id), 0),
        } for p in people],
        "operators": [{"email": u.email, "two_step": u.pk in enrolled, "last_login": u.last_login.isoformat() if u.last_login else None,
                       "sessions": open_sessions.get(str(u.pk), 0)}
                      for u in User.objects.filter(is_superuser=True, is_active=True).order_by("email")],
    })


@endpoint("GET")
def system(request):
    now, today = timezone.now(), timezone.localdate()
    with connection.cursor() as cursor:
        cursor.execute("SELECT pg_database_size(current_database())")
        size = cursor.fetchone()[0]
        cursor.execute(
            "SELECT relname, pg_total_relation_size(relid), greatest(n_live_tup, 0) FROM pg_stat_user_tables "
            "WHERE schemaname = 'public' ORDER BY 2 DESC LIMIT 25")
        tables = [{"name": name, "bytes": total, "rows": rows} for name, total, rows in cursor.fetchall()]
    recent = PlatformJob.objects.filter(created_at__gt=now - datetime.timedelta(days=30))
    waiting = PlatformJob.objects.filter(status=JobStatus.PENDING).order_by("created_at").first()
    failures = recent.filter(status=JobStatus.FAILED).values("kind", "error_code").annotate(
        times=Count("id"), firms=Count("firm_id", distinct=True), last=Max("finished_at")).order_by("-times")
    ai = UsageEvent.objects.filter(at__gte=timezone.localtime().replace(day=1, hour=0, minute=0, second=0, microsecond=0))
    spent = ai.aggregate(today=Sum("cost_micro_usd", filter=Q(at__date=today)), month=Sum("cost_micro_usd"),
                         failed=Count("id", filter=~Q(outcome=Outcome.OK)), unpriced=Count("id", filter=Q(priced=False)))
    return JsonResponse({
        "database_bytes": size, "tables": tables,
        "jobs": {"waiting": PlatformJob.objects.filter(status=JobStatus.PENDING).count(),
                 "running": PlatformJob.objects.filter(status=JobStatus.RUNNING).count(),
                 "failed_30d": recent.filter(status=JobStatus.FAILED).count(), "oldest_waiting": waiting.created_at.isoformat() if waiting else None},
        "failures": [{"kind": f["kind"], "error_code": f["error_code"], "times": f["times"], "firms": f["firms"],
                      "last": f["last"].isoformat() if f["last"] else None} for f in failures],
        "ai": {"today_micro_usd": spent["today"] or 0, "month_micro_usd": spent["month"] or 0, "failed": spent["failed"], "unpriced": spent["unpriced"],
               "budget_usd": getattr(settings, "LLM_MONTHLY_BUDGET_USD", 0)},
    })
