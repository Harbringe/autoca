"""What the platform costs, to the paisa, and who it was spent on.

The provider's bill is the total. What each client used (``UsageDay``, ``UsageEvent``, all measured) only decides how a bill is
divided, in whole paise by largest remainder, so the parts always add up to the bill. What cannot be divided fairly, because
nobody in particular caused it or because nothing was measured, is kept as its own amount and is never spread silently.

AI is the one cost known before its bill: each call is priced from the provider's list as it is made. Those days count as an
estimate until an AI bill covers them; then the bill is the total and the calls only divide it, so AI is never counted twice.
"""

from __future__ import annotations

import datetime
import re
from collections import defaultdict
from dataclasses import dataclass, field
from decimal import ROUND_HALF_UP, Decimal
from functools import cached_property

from django.conf import settings
from django.core.cache import cache
from django.db.models import Count, Q, Sum
from django.db.models.functions import TruncMonth
from django.utils import timezone

from platform_admin import usage
from platform_admin.http import Refused
from platform_admin.meter import NO_CLIENT
from platform_admin.models import BusinessDetails, CostLine, CostRunning, UsageDay
from usage.models import Outcome, UsageEvent

#: category -> (what it is called, how it is divided unless the bill says otherwise)
CATEGORIES = {
    "ai": ("AI", "ai"), "server": ("Server", "compute"), "storage": ("File storage", "storage"), "network": ("Network", "traffic"),
    "gst": ("GST lookups", "gst"), "overhead": ("Support and tools", "none"), "tax": ("Tax", "none"),
}
#: rule -> (measures added up for each client, in words)
MEASURES = {
    "compute": (("cpu_ms", "job_cpu_ms", "db_ms"), "Processor and database time"),
    "storage": (("stored_bytes",), "Files stored each day"),
    "traffic": (("bytes_out",), "Data sent"),
    "gst": (("gst_calls",), "GST lookups made"),
}
RULES = {"ai": "What each AI call cost", **{k: words for k, (_m, words) in MEASURES.items()}, "clients": "Billable clients",
         "firm": "One firm", "none": "Not divided"}
MONTHS = 12


def usd_rate() -> Decimal:
    own = BusinessDetails.objects.filter(pk=1).values_list("usd_rate", flat=True).first()
    return Decimal(own or str(getattr(settings, "USD_INR_RATE", 90)))


def nearest(amount) -> int:
    return int(Decimal(amount).quantize(Decimal(1), ROUND_HALF_UP))


def allocate(total: int, weights: dict) -> dict:
    """``total`` paise divided by whole-number weights. The parts add up to it exactly; the odd paise go to the largest remainders."""
    whole = sum(weights.values())
    if not total or whole <= 0:
        return {}
    parts = {k: divmod(abs(total) * w, whole) for k, w in weights.items() if w > 0}
    spare = abs(total) - sum(q for q, _r in parts.values())
    first = set(sorted(parts, key=lambda k: (-parts[k][1], str(k)))[:spare])
    sign = 1 if total > 0 else -1
    return {k: sign * (q + (k in first)) for k, (q, _r) in parts.items()}


def portion(total: int, start: datetime.date, end: datetime.date, low: datetime.date, high: datetime.date) -> int:
    """The part of a bill for ``start`` to ``end`` that falls in the days from ``low`` up to ``high``. A bill's months add up to it."""
    days = (end - start).days + 1

    def until(day):
        return nearest(Decimal(total) * min(max((day - start).days, 0), days) / days)

    return until(high) - until(low)


@dataclass
class Line:
    id: str
    vendor: str
    service: str
    category: str
    split: str
    gross: int
    credit: int
    kind: str  # billed, running (a provider's own figure for an open month) or estimated (from list prices)
    original: str = ""
    start: datetime.date | None = None
    end: datetime.date | None = None
    reference: str = ""
    firm: str = ""
    rate: str = ""  # what a dollar was taken as, when that is a guess
    dollar: Decimal = Decimal(1)  # rupees to a dollar for this line: the bill's own rate, or the usual one for a bill in rupees
    models: list = field(default_factory=list)
    replaces: bool = False  # its days and models are no longer estimated
    weights: dict = field(default_factory=dict)
    shares: dict = field(default_factory=dict)  # (firm, client) -> (gross, credit)

    @property
    def why_whole(self) -> str:
        """Why it was not divided."""
        if self.split == "none":
            return "Nobody in particular caused it."
        if self.weights:
            return "Work that belonged to no firm."
        return "Nothing was measured to divide it by."


def _money(currency: str, amount: Decimal) -> str:
    text = f"{amount:,.10f}".rstrip("0")
    whole, _dot, part = text.partition(".")
    return f"{'₹' if currency == 'INR' else '$'}{whole}.{part.ljust(2, '0')}"


def _ai_days(start, end):
    """(day, model, firm, client, micro-dollars) for the calls that have a price."""
    return UsageEvent.objects.filter(**usage.moments(start, end), cost_micro_usd__gt=0).order_by().values_list(
        "at__date", "model", "firm_id", "client_id").annotate(cost=Sum("cost_micro_usd")).iterator(chunk_size=2000)


def _who(firm_id, client_id) -> tuple[str, str]:
    return str(firm_id or NO_CLIENT), str(client_id or NO_CLIENT)


BEDROCK = re.compile(r"^(bedrock/|(in|us|eu|apac|global)\.|(anthropic|amazon|meta|mistral|openai|qwen|deepseek|cohere)\.)")


def _fits(line: Line, day, model: str) -> bool:
    """Whether an AI bill is for this day's calls to this model. "bedrock" stands for whatever is called through AWS."""
    if line.category != "ai" or not line.start <= day <= line.end:
        return False
    return not line.models or model in line.models or ("bedrock" in line.models and bool(BEDROCK.match(model)))


class Window:
    """What several months in a row are worked out from, read once instead of once a month."""

    def __init__(self, months: list[str]):
        self.start, self.end = usage.bounds(months[0])[0], usage.bounds(months[-1])[1]
        self.rate = usd_rate()
        self.undone = set(CostLine.objects.filter(reverses__isnull=False).values_list("reverses", flat=True))
        self.bills = list(CostLine.objects.filter(start__lt=self.end, end__gte=self.start))
        self.running = {r.month: r for r in CostRunning.objects.filter(month__gte=self.start, month__lt=self.end)}
        self.calls = defaultdict(list)
        for call in _ai_days(self.start, self.end):
            self.calls[call[0].replace(day=1)].append(call)

    @cached_property
    def used(self) -> dict:
        """{first of the month: [(measure, firm, client, total)]}. Only a month divided between firms needs it."""
        out = defaultdict(list)
        needed = {*usage.BILLABLE, *(m for measures, _words in MEASURES.values() for m in measures)}
        for month, *rest in UsageDay.objects.filter(day__gte=self.start, day__lt=self.end, measure__in=needed).order_by().values_list(
                TruncMonth("day"), "measure", "target_firm", "target_client").annotate(total=Sum("value")).iterator(chunk_size=2000):
            out[month].append(rest)
        return out


def lines(month: str, window: Window | None = None) -> list[Line]:
    """Everything the month cost, before it is divided."""
    window = window or Window([month])
    start, end = usage.bounds(month)
    today, rate, out, undone = timezone.localdate(), window.rate, [], window.undone
    rows = [r for r in window.bills if r.start < end and r.end >= start]
    calls = window.calls.get(start, [])
    for r in rows:
        line = Line(
            id=str(r.pk), vendor=r.vendor, service=r.service, category=r.category, split=r.split, kind="billed", start=r.start, end=r.end,
            gross=portion(r.gross_paise, r.start, r.end, start, end), credit=portion(r.credit_paise, r.start, r.end, start, end),
            original=_money(r.currency, r.gross), reference=r.reference, firm=str(r.target_firm or ""), models=r.ai_models,
            dollar=r.rate if r.currency == "USD" and r.rate else rate,
            rate=f"{r.rate.normalize():f}" if r.rate_assumed else "", replaces=r.reverses_id is None and r.pk not in undone)
        out.append(line)
    if not any(r.source == "aws" for r in rows):
        running = window.running.get(start)
        for service, (gross, credit) in sorted((running.services if running else {}).items()):
            category = aws_category(service)
            if Decimal(gross) or Decimal(credit):
                out.append(Line(
                    id=f"aws:{service}", vendor="AWS", replaces=True, models=["bedrock"] if category == "ai" else [], rate=f"{rate.normalize():f}", dollar=rate, service=service, category=category, split=CATEGORIES[category][1], kind="running",
                    gross=nearest(Decimal(gross) * rate * 100), credit=nearest(Decimal(credit) * rate * 100),
                    original=_money("USD", Decimal(gross)), start=start, end=min(end - datetime.timedelta(days=1), today)))
    models: dict[str, dict] = defaultdict(dict)
    for day, model, firm, client, cost in calls:
        bills = [x for x in out if _fits(x, day, model)]
        for x in bills:
            if x.split == "ai":
                x.weights[_who(firm, client)] = x.weights.get(_who(firm, client), 0) + cost
        if not any(x.replaces for x in bills):
            models[model][_who(firm, client)] = models[model].get(_who(firm, client), 0) + cost
    for model, weights in sorted(models.items()):
        micro = sum(weights.values())
        out.append(Line(
            id=f"ai:{model}", vendor="AI calls", service=model or "Unnamed model", category="ai", split="ai", kind="estimated", weights=weights, rate=f"{rate.normalize():f}", dollar=rate,
            gross=nearest(Decimal(micro) * rate / 10_000), credit=0, original=_money("USD", Decimal(micro) / 1_000_000), start=start,
            end=min(end - datetime.timedelta(days=1), today)))
    return out


def _weights(start, end, rule: str, window: Window | None = None) -> dict:
    if window and start.day == 1 and end == usage.bounds(f"{start:%Y-%m}")[1]:
        out: dict = {}
        for measure, f, c, total in window.used.get(start, []):
            if rule == "clients":
                if measure in usage.BILLABLE and str(c) != str(NO_CLIENT):
                    out[_who(f, c)] = 1
            elif measure in MEASURES[rule][0]:
                out[_who(f, c)] = out.get(_who(f, c), 0) + total
        return {k: v for k, v in out.items() if v}
    counted = UsageDay.objects.filter(day__gte=start, day__lt=end)
    if rule == "clients":
        return {_who(f, c): 1 for f, c in counted.filter(measure__in=usage.BILLABLE).exclude(target_client=NO_CLIENT).order_by().values_list(
            "target_firm", "target_client").distinct()}
    return {_who(f, c): total for f, c, total in counted.filter(measure__in=MEASURES[rule][0]).order_by().values_list(
        "target_firm", "target_client").annotate(total=Sum("value")) if total}


def divided(month: str, window: Window | None = None) -> list[Line]:
    """The month's lines, each with its shares. A line with none stays whole."""
    start, end = usage.bounds(month)
    out, known = lines(month, window), {}
    for line in out:
        if line.split == "firm":
            line.weights = {(line.firm, str(NO_CLIENT)): 1}
        elif line.split not in ("ai", "none"):
            # The days the line itself covers, so a bill for half a month is divided by that half's use.
            low = max(start, line.start or start)
            high = min(end, (line.end or end) + datetime.timedelta(days=1))
            key = (line.split, low, high)
            if key not in known:
                known[key] = _weights(low, high, line.split, window)
            line.weights = known[key]
        # Use by nobody (a command run by hand) is part of the whole but belongs to no firm.
        gross, credit = allocate(line.gross, line.weights), allocate(line.credit, line.weights)
        line.shares = {k: (gross.get(k, 0), credit.get(k, 0)) for k in {*gross, *credit} if k[0] != str(NO_CLIENT)}
    return out


def _tally():
    return {"gross": 0, "credit": 0, "by": dict.fromkeys(CATEGORIES, 0),
            "usd": Decimal(0), "usd_credit": Decimal(0), "usd_by": dict.fromkeys(CATEGORIES, Decimal(0))}


def _put(row: dict, line: Line, gross: int, credit: int) -> None:
    row["gross"] += gross
    row["credit"] += credit
    row["by"][line.category] += gross
    # Paise over rupees to the dollar is cents. Each line has its own rate, so a corrected one still gives back what the provider wrote.
    row["usd"] += gross / line.dollar
    row["usd_credit"] += credit / line.dollar
    row["usd_by"][line.category] += gross / line.dollar


def by_firm(month_lines: list[Line]) -> dict[str, dict]:
    rows: dict[str, dict] = {}
    for line in month_lines:
        for (firm, _client), (gross, credit) in line.shares.items():
            _put(rows.setdefault(firm, _tally()), line, gross, credit)
    return rows


def by_client(month_lines: list[Line], firm_id) -> dict[str, dict]:
    rows: dict[str, dict] = {}
    for line in month_lines:
        for (firm, client), (gross, credit) in line.shares.items():
            if firm == str(firm_id):
                _put(rows.setdefault(client, _tally()), line, gross, credit)
    return rows


def leftover(line: Line) -> tuple[int, int]:
    return line.gross - sum(g for g, _c in line.shares.values()), line.credit - sum(c for _g, c in line.shares.values())


def whole(month_lines: list[Line]) -> dict:
    row = _tally()
    for line in month_lines:
        _put(row, line, line.gross, line.credit)
    return row


def unsplit(month_lines: list[Line]) -> dict:
    row = _tally()
    for line in month_lines:
        _put(row, line, *leftover(line))
    return row


def line_row(line: Line, firm_id=None) -> dict:
    gross, credit = leftover(line)
    mine = sum(g for (f, _c), (g, _x) in line.shares.items() if f == str(firm_id)) if firm_id else None
    return {
        "id": line.id, "vendor": line.vendor, "service": line.service, "category": line.category, "kind": line.kind, "original": line.original, "rate": line.rate,
        "gross_paise": line.gross, "credit_paise": line.credit, "net_paise": line.gross - line.credit, "split": RULES[line.split],
        "unsplit_paise": gross, "why": line.why_whole if gross else "", "reference": line.reference, "share_paise": mine,
        "start": line.start.isoformat() if line.start else None, "end": line.end.isoformat() if line.end else None,
    }


def months_back(month: str, count: int = MONTHS) -> list[str]:
    start, _end = usage.bounds(month)
    out = []
    for _ in range(count):
        out.append(f"{start:%Y-%m}")
        start = (start - datetime.timedelta(days=1)).replace(day=1)
    return out[::-1]


def ai_detail(month: str, month_lines: list[Line]) -> dict:
    """Where the AI money went: which work, which model, each day, and how the calls compare with the bill."""
    start, end = usage.bounds(month)
    calls, rate = UsageEvent.objects.filter(**usage.moments(start, end)).order_by(), usd_rate()

    def paise(micro):
        return nearest(Decimal(micro or 0) * rate / 10_000)

    group = {"calls": Count("id"), "failed": Count("id", filter=~Q(outcome=Outcome.OK)), "unpriced": Count("id", filter=Q(priced=False, outcome=Outcome.OK)),
             "cost": Sum("cost_micro_usd"), "tokens_in": Sum("input_tokens"), "tokens_out": Sum("output_tokens")}
    billed = [x for x in month_lines if x.category == "ai" and x.kind == "billed" and x.replaces]
    recorded = sum(cost for day, model, _f, _c, cost in _ai_days(start, end) if any(_fits(x, day, model) for x in billed)) if billed else 0
    return {
        "work": [{"purpose": r["purpose"], "model": r["model"], "calls": r["calls"], "failed": r["failed"], "unpriced": r["unpriced"],
                  "tokens_in": r["tokens_in"] or 0, "tokens_out": r["tokens_out"] or 0, "cost_paise": paise(r["cost"])}
                 for r in calls.values("purpose", "model").annotate(**group).order_by("-cost")],
        "days": [{"day": r["at__date"].isoformat(), "cost_paise": paise(r["cost"])} for r in calls.values("at__date").annotate(cost=Sum("cost_micro_usd")).order_by("at__date")],
        "billed_paise": sum(x.gross for x in billed) if billed else None, "recorded_paise": paise(recorded) if billed else None,
    }


# --- entering bills


AWS_CATEGORIES = (("Tax", "tax"), ("Bedrock", "ai"), ("Simple Storage", "storage"), ("Data Transfer", "network"), ("Virtual Private Cloud", "network"),
                  ("Elastic Compute", "server"), ("EC2", "server"), ("Relational Database", "server"), ("ElastiCache", "server"))


def aws_category(service: str) -> str:
    return next((category for words, category in AWS_CATEGORIES if words in service), "overhead")


def fetch_aws(month: str) -> tuple[dict, bool]:
    """({service: (price, credit)}, still open) from Cost Explorer. AWS charges about $0.01 for asking, so only a person's click does it."""
    import boto3
    from botocore.exceptions import BotoCoreError, ClientError, NoCredentialsError, ProfileNotFound

    start, end = usage.bounds(month)
    services: dict[str, list[Decimal]] = {}
    query = {"TimePeriod": {"Start": start.isoformat(), "End": min(end, timezone.localdate() + datetime.timedelta(days=1)).isoformat()},
             "Granularity": "MONTHLY", "Metrics": ["UnblendedCost"],
             "GroupBy": [{"Type": "DIMENSION", "Key": "SERVICE"}, {"Type": "DIMENSION", "Key": "RECORD_TYPE"}]}
    still_open = end > timezone.localdate()
    try:
        client = boto3.Session(profile_name=getattr(settings, "COST_AWS_PROFILE", "") or None).client("ce", region_name="us-east-1")
        while True:
            answer = client.get_cost_and_usage(**query)
            for period in answer["ResultsByTime"]:
                still_open = still_open or period["Estimated"]
                for g in period["Groups"]:
                    amount = g["Metrics"]["UnblendedCost"]
                    if amount["Unit"] != "USD":
                        raise Refused(f"AWS answered in {amount['Unit']}, which is not handled. Enter the bill by hand.")
                    service, record = g["Keys"]
                    row = services.setdefault(service, [Decimal(0), Decimal(0)])
                    if record in ("Credit", "Refund"):
                        row[1] -= Decimal(amount["Amount"])
                    else:
                        row[0] += Decimal(amount["Amount"])
            if not answer.get("NextPageToken"):
                break
            query["NextPageToken"] = answer["NextPageToken"]
    except (ProfileNotFound, NoCredentialsError) as exc:
        raise Refused("No AWS access is set up where this admin runs, so AWS did not give the bill.") from exc
    except (BotoCoreError, ClientError) as exc:
        code = getattr(exc, "response", {}).get("Error", {}).get("Code", exc.__class__.__name__)
        raise Refused(f"AWS did not give the bill ({code}). The AWS account used here needs permission to read Cost Explorer.") from exc
    return {k: (g, c) for k, (g, c) in services.items() if g or c}, still_open


CREDITS_KEY = "platform_admin:aws_credits"


def fetch_credits() -> Decimal | None:
    """Dollars of credit AWS says are left on the account, or None if it does not say. Free to ask, unlike the bill."""
    import boto3
    from botocore.config import Config
    from botocore.exceptions import BotoCoreError, ClientError

    try:
        client = boto3.Session(profile_name=getattr(settings, "COST_AWS_PROFILE", "") or None).client(
            "freetier", region_name="us-east-1", config=Config(connect_timeout=5, read_timeout=8, retries={"total_max_attempts": 2}))
        left = client.get_account_plan_state().get("accountPlanRemainingCredits")
    except (BotoCoreError, ClientError):
        return None
    return Decimal(str(left["amount"])) if left and left.get("unit") == "USD" else None


def credits_left() -> Decimal | None:
    """``fetch_credits``, asked at most once an hour: AWS takes most of a second, and the figure moves once a day. No answer is kept for less."""
    kept = cache.get(CREDITS_KEY)
    if kept is None:
        left = fetch_credits()
        kept = "" if left is None else str(left)
        cache.set(CREDITS_KEY, kept, 600 if left is None else 3600)
    return Decimal(kept) if kept else None


def credits() -> dict:
    """What is left of the AWS credits, what has been used, and when they would run out at the latest pace."""
    today, rate, left = timezone.localdate(), usd_rate(), credits_left()
    this = today.replace(day=1)
    before = (this - datetime.timedelta(days=1)).replace(day=1)
    used = {r["start"]: r["c"] for r in CostLine.objects.filter(source="aws").order_by().values("start").annotate(c=Sum("credit"))}
    running = {r.month: r for r in CostRunning.objects.all() if r.month not in used}
    used.update({m: sum((Decimal(c) for _g, c in r.services.values()), Decimal(0)) for m, r in running.items()})
    # The first days of a month say little, so until a week of it has been read the month before gives the pace.
    days = timezone.localdate(running[this].taken_at).day if this in running else 0
    month, days = (this, days) if days >= 7 else (before, (this - before).days)
    pace = used.get(month, Decimal(0)) / days
    lasts = int(left / pace) if left is not None and pace > 0 else None

    def both(usd):
        return None if usd is None else {"cents": nearest(usd * 100), "paise": nearest(usd * rate * 100)}

    return {"left": both(left), "used": both(sum(used.values(), Decimal(0))), "daily": both(pace) if pace > 0 else None,
            "pace_month": f"{month:%Y-%m}", "until": (today + datetime.timedelta(days=lasts)).isoformat() if lasts is not None and lasts < 3650 else None}


def _share_out(values: dict[str, Decimal], rate: Decimal) -> dict[str, int]:
    """Each service in paise, adding up to the whole bill's paise rather than to a sum of roundings."""
    exact = {k: v * rate * 100 for k, v in values.items()}
    low = {k: int(v // 1) for k, v in exact.items()}
    spare = nearest(sum(exact.values(), Decimal(0))) - sum(low.values())
    for k in sorted(exact, key=lambda k: (low[k] - exact[k], k))[:max(spare, 0)]:
        low[k] += 1
    return low


def import_aws(month: str, rate: Decimal | None = None) -> dict:
    """Read a month from AWS. A closed month is kept for good; reading it again adds only what AWS has changed since."""
    start, end = usage.bounds(month)
    if start > timezone.localdate():
        raise Refused("That month has not begun.")
    services, still_open = fetch_aws(month)
    cache.delete(CREDITS_KEY)
    if still_open:
        CostRunning.objects.update_or_create(month=start, defaults={
            "taken_at": timezone.now(), "services": {k: [str(g), str(c)] for k, (g, c) in services.items()}})
        return {"open": True, "added": 0}
    had = {r["service"]: r for r in CostLine.objects.filter(source="aws", start=start).order_by().values("service").annotate(
        g=Sum("gross"), c=Sum("credit"), gp=Sum("gross_paise"), cp=Sum("credit_paise"))}
    assumed = False
    if rate is None:  # the last rate given for this month still stands
        last = CostLine.objects.filter(source="aws", start=start).order_by("rate_assumed", "-at").first()
        rate, assumed = (last.rate, last.rate_assumed) if last else (usd_rate(), True)
    gross = _share_out({k: g for k, (g, _c) in services.items()}, rate)
    credit = _share_out({k: c for k, (_g, c) in services.items()}, rate)
    fresh = []
    for service in sorted({*services, *had}):
        g, c = services.get(service, (Decimal(0), Decimal(0)))
        old = had.get(service, {"g": 0, "c": 0, "gp": 0, "cp": 0})
        change = (g - old["g"], c - old["c"], gross.get(service, 0) - old["gp"], credit.get(service, 0) - old["cp"])
        if any(change):
            category = aws_category(service)
            fresh.append(CostLine(
                source="aws", vendor="AWS", service=service, category=category, split=CATEGORIES[category][1], start=start,
                end=end - datetime.timedelta(days=1), currency="USD", gross=change[0], credit=change[1], rate=rate, gross_paise=change[2],
                credit_paise=change[3], rate_assumed=assumed, ai_models=["bedrock"] if category == "ai" else [],
                reference="Cost Explorer" if service not in had else "Changed by AWS since" if change[0] or change[1] else "Dollar rate corrected"))
    CostLine.objects.bulk_create(fresh)
    return {"open": False, "added": len(fresh), "rate": f"{rate.normalize():f}", "assumed": assumed}


def reverse(line: CostLine, reason: str) -> CostLine:
    if line.reverses_id or CostLine.objects.filter(reverses=line).exists():
        raise Refused("That line has already been reversed.")
    if line.source == "aws":
        raise Refused("AWS lines follow AWS. Read the month again to pick up a change.")
    return CostLine.objects.create(
        source=line.source, vendor=line.vendor, service=line.service, category=line.category, split=line.split, target_firm=line.target_firm,
        start=line.start, end=line.end, currency=line.currency, gross=-line.gross, credit=-line.credit, rate=line.rate, gross_paise=-line.gross_paise,
        credit_paise=-line.credit_paise, rate_assumed=line.rate_assumed, ai_models=line.ai_models, paid_on=timezone.localdate(),
        reference=f"Reversed: {reason}"[:80], reverses=line)
