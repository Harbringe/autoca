"""How the firms and the platform are doing: health, income, and what needs the owner now. Everything is worked out when asked."""

from __future__ import annotations

import datetime

from django.db.models import Count, Q, Sum
from django.utils import timezone

from core.models import JobStatus
from platform_admin import billing, costs, usage
from platform_admin.models import (
    AdminAction,
    AlertDismissal,
    CostLine,
    FirmLog,
    Subscription,
    Ticket,
    UsageDay,
)
from superadmin.models import PlatformClient, PlatformJob, PlatformMembership
from usage.models import Outcome, UsageEvent

QUIET_DAYS, TREND_DAYS = 14, 28


def _changes(start, end) -> dict[str, int]:
    """Uploads, edits and deletions by firm. Looking around is not use."""
    return {str(f): n for f, n in UsageDay.objects.filter(day__gte=start, day__lt=end, measure__in=usage.BILLABLE).order_by().values_list(
        "target_firm").annotate(n=Sum("value"))}


def health(firms) -> dict[str, dict]:
    """Each firm's setup steps, whether its use is rising or falling, and in words what is wrong. No score: the reasons are the answer."""
    now, today = timezone.now(), timezone.localdate()
    split = today - datetime.timedelta(days=TREND_DAYS)
    recent = _changes(split, today + datetime.timedelta(days=1))
    earlier = _changes(split - datetime.timedelta(days=TREND_DAYS), split)
    since = UsageDay.objects.order_by("day").values_list("day", flat=True).first()
    comparable = since is not None and since <= split - datetime.timedelta(days=TREND_DAYS)
    owners = {str(f) for f in PlatformMembership.objects.filter(is_owner=True, is_active=True).values_list("firm_id", flat=True)}
    books = {str(r["firm_id"]): r for r in PlatformClient.objects.order_by().values("firm_id").annotate(
        accounts=Sum("bank_account_count"), statements=Sum("statement_count"))}
    overdue: dict[str, int] = {}
    for r in billing.invoice_rows():
        if r["state"] == "overdue":
            overdue[r["firm_id"]] = overdue.get(r["firm_id"], 0) + r["left_paise"]
    problems = dict(FirmLog.objects.filter(kind="problem", settled_at__isnull=True).order_by().values_list("target_firm").annotate(Count("id")))
    out = {}
    for f in firms:
        key = str(f.id)
        mine = books.get(key, {})
        steps = [("Owner has joined", key in owners, "The owner has not joined"), ("Added a client", f.clients > 0, "Has not added a client"),
                 ("Added a bank account", bool(mine.get("accounts")), "Has not added a bank account"),
                 ("Uploaded a statement", bool(mine.get("statements")), "Has not uploaded a statement")]
        used, before = recent.get(key, 0), earlier.get(key, 0) if comparable else None
        reasons, grave = [], 0
        if overdue.get(key):
            reasons.append(("overdue", "Has an overdue invoice"))
            grave += 1
        if f.last_activity is None:
            reasons.append(("unused", "Has never been used"))
            grave += 1
        elif f.last_activity < now - datetime.timedelta(days=QUIET_DAYS):
            reasons.append(("quiet", f"Quiet since {timezone.localtime(f.last_activity):%d %b %Y}"))
            grave += 1
        if before and before >= 20 and used < before / 2:
            reasons.append(("falling", f"Did {round((1 - used / before) * 100)}% less than in the {TREND_DAYS} days before"))
            grave += 1
        if f.failed_jobs_30d >= 3:
            reasons.append(("jobs", f"{f.failed_jobs_30d} jobs failed in 30 days"))
        if problems.get(f.id):
            reasons.append(("problems", f"{problems[f.id]} open {'problem' if problems[f.id] == 1 else 'problems'}"))
        undone = [missing for _name, done, missing in steps if not done]
        if undone and f.last_activity is not None:
            reasons.append(("setup", undone[0]))
        state = "off" if not f.is_active else "risk" if grave >= 2 else "watch" if reasons else "good"
        out[key] = {"state": state, "reasons": [words for _code, words in reasons], "codes": [code for code, _words in reasons], "steps": [{"name": n, "done": d} for n, d, _m in steps], "changes": used, "changes_before": before}
    return out


def income(firms) -> dict:
    """What comes in each month from firms on a plan, how trials ended, and what was invoiced in each of the last twelve months."""
    today = timezone.localdate()
    month = f"{today.replace(day=1) - datetime.timedelta(days=1):%Y-%m}"
    monthly = {r["firm_id"]: r["estimate_paise"] or 0 for r in billing.by_firm(month, firms)}
    on_plan = {str(i) for i in Subscription.objects.values_list("target_firm", flat=True)}
    now = timezone.now()
    active = [f for f in firms if f.is_active]
    paying = [f for f in active if str(f.id) in on_plan and not (f.trial_ends_at and f.trial_ends_at > now)]
    ended = [f for f in firms if f.trial_ends_at and f.trial_ends_at <= now]
    months = costs.months_back(f"{today:%Y-%m}")
    lost = AdminAction.objects.filter(action="firm.disable", at__date__gte=today - datetime.timedelta(days=365)).order_by().values_list("target_firm", flat=True)
    off = {f.id for f in firms if not f.is_active}
    return {
        "recurring_paise": sum(monthly.get(str(f.id), 0) for f in paying), "from_month": month, "paying": len(paying),
        "trials": len([f for f in active if f.trial_ends_at and f.trial_ends_at > now]), "no_plan": len([f for f in active if str(f.id) not in on_plan]),
        "trials_ended": len(ended), "trials_kept": len([f for f in ended if f.is_active and str(f.id) in on_plan]),
        "lost": len({f for f in lost if f in off}),
        "months": [{"month": m, "invoiced_paise": sum(billed.values())} for m, billed in billing.invoiced_by_month(months).items()],
    }


def alerts(firms) -> list[dict]:
    """What needs the owner, worst first. Each names its occasion, so dismissing one never hides the next."""
    now, today = timezone.now(), timezone.localdate()
    this = f"{today:%Y-%m}"
    before = f"{today.replace(day=1) - datetime.timedelta(days=1):%Y-%m}"
    names, out = {str(f.id): f.name for f in firms}, []

    def add(key, tone, title, detail, firm="", go=""):
        out.append({"key": key[:160], "tone": tone, "title": title, "detail": detail, "firm_id": firm or None, "firm_name": names.get(firm), "go": go})

    for r in billing.invoice_rows():
        if r["state"] == "overdue":
            add(f"overdue:{r['number']}", "bad", "Invoice overdue", f"{r['number']} was due on {datetime.date.fromisoformat(r['due_on']):%d %b %Y}", r["firm_id"], f"invoices/{r['id']}")
        elif r["state"] == "refund_due":
            add(f"refund:{r['number']}", "bad", "Refund due", f"{r['number']} was credited after it was paid", r["firm_id"], f"invoices/{r['id']}")
    for f in firms:
        key = str(f.id)
        if f.is_active and f.trial_ends_at:
            ends = timezone.localtime(f.trial_ends_at).date()
            if ends < today and not Subscription.objects.filter(target_firm=f.id).exists():
                add(f"trial-over:{key}:{ends}", "bad", "Trial over, no plan", f"It ended on {ends:%d %b %Y} and nothing is being charged", key, f"firms/{key}/billing")
            elif today <= ends <= today + datetime.timedelta(days=7):
                add(f"trial:{key}:{ends}", "warn", "Trial ending", f"It ends on {ends:%d %b %Y}", key, f"firms/{key}/billing")
    for key, h in health(firms).items():
        for code, reason in zip(h["codes"], h["reasons"], strict=True):
            if h["state"] == "risk" and code != "overdue":  # an overdue invoice has its own alert
                add(f"health:{key}:{this}:{code}", "warn", "May be slipping away", reason, key, f"firms/{key}")
    failing = PlatformJob.objects.filter(status=JobStatus.FAILED, created_at__gt=now - datetime.timedelta(hours=24)).order_by().values_list("firm_id").annotate(n=Count("id"))
    for firm, n in failing:
        if n >= 3:
            add(f"jobs:{firm}:{today}", "bad", "Jobs keep failing", f"{n} failed in the last 24 hours", str(firm), "system")
    stuck = PlatformJob.objects.filter(status=JobStatus.PENDING, created_at__lt=now - datetime.timedelta(hours=1)).count()
    if stuck:
        add(f"stuck:{today}", "bad", "Jobs are not being picked up", f"{stuck} have waited for more than an hour", go="system")

    for t in Ticket.objects.filter(state=Ticket.OPEN, waiting_since__isnull=False).order_by("waiting_since"):
        waited, who = now - t.waiting_since, f"#{t.pk} {t.subject}"
        # Named by when the wait began, so putting one away does not hide the firm's next message.
        key = f"ticket:{t.pk}:{t.waiting_since:%Y%m%d%H%M%S}"
        if t.priority == "urgent" and t.assigned_to_id is None:
            add(key, "bad", "Urgent ticket, nobody on it", who, str(t.target_firm), f"tickets/{t.pk}")
        elif waited > datetime.timedelta(hours=24):
            add(key, "bad", "Ticket waiting over a day", who, str(t.target_firm), f"tickets/{t.pk}")
        elif t.assigned_to_id is None and waited > datetime.timedelta(hours=4):
            add(key, "warn", "Ticket nobody has taken", who, str(t.target_firm), f"tickets/{t.pk}")

    fortnight = dict(UsageEvent.objects.filter(at__date__gte=today - datetime.timedelta(days=14)).order_by().values_list("at__date").annotate(Sum("cost_micro_usd")))
    now_spent = fortnight.pop(today, 0) or 0
    usual = sum(v or 0 for v in fortnight.values()) / 14
    if now_spent > max(3 * usual, 200_000):  # a fifth of a dollar: below that a jump is noise
        add(f"ai-jump:{today}", "warn", "AI cost has jumped", f"${now_spent / 1e6:.2f} today, against ${usual / 1e6:.2f} on a usual day", go="costs")
    calls = UsageEvent.objects.filter(at__date__gte=today.replace(day=1)).aggregate(
        n=Count("id"), failed=Count("id", filter=~Q(outcome=Outcome.OK)), unpriced=Count("id", filter=Q(priced=False, outcome=Outcome.OK)))
    if calls["unpriced"]:
        add(f"unpriced:{this}", "warn", "AI calls with no price", f"{calls['unpriced']} this month. Add the model's price, or enter the bill", go="costs")
    if calls["n"] >= 20 and calls["failed"] > calls["n"] / 10:
        add(f"ai-failed:{this}", "warn", "Many AI calls are failing", f"{calls['failed']} of {calls['n']} this month", go="costs")

    start, end = usage.bounds(before)
    divided = costs.divided(before)
    spent = costs.by_firm(divided)
    billed = billing.invoiced(start, end)
    for key, row in spent.items():
        if billed.get(key) and row["gross"] > billed[key]:
            add(f"loss:{key}:{before}", "bad", "Costs more than it pays", f"{start:%B %Y}: cost ₹{row['gross'] / 100:,.2f}, invoiced ₹{billed[key] / 100:,.2f}", key, f"firms/{key}/costs")
    if today.day >= 5 and not CostLine.objects.filter(vendor="AWS", start__lte=start, end__gte=start).exists():
        add(f"aws-missing:{before}", "warn", "AWS bill not in yet", f"{start:%B %Y} is not in Costs, so its server cost is missing", go="costs")
    ai = costs.ai_detail(before, divided)
    if ai["billed_paise"] and abs(ai["billed_paise"] - ai["recorded_paise"]) > max(ai["billed_paise"] / 10, 1000):
        add(f"ai-gap:{before}", "warn", "The AI bill and our count differ",
            f"{start:%B %Y}: billed ₹{ai['billed_paise'] / 100:,.2f}, counted ₹{ai['recorded_paise'] / 100:,.2f}", go="costs")
    done = set(AlertDismissal.objects.filter(key__in=[a["key"] for a in out]).values_list("key", flat=True))
    return sorted((a for a in out if a["key"] not in done), key=lambda a: a["tone"] != "bad")


