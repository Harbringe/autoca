"""One month's use, by firm and by client: the meter's counts, the AI calls and the files stored."""

from __future__ import annotations

import datetime

from django.db.models import Count, Min, Q, Sum
from django.utils import timezone

from core.db.session import firm_context
from core.models import Client
from documents.models import Document
from platform_admin.meter import NO_CLIENT
from platform_admin.models import TicketFile, UsageDay
from usage.models import Outcome, UsageEvent

#: measure in UsageDay -> name in the answer
COUNTS = {
    "requests": "requests", "errors": "errors", "cpu_ms": "cpu_ms", "db_ms": "db_ms", "db_queries": "db_queries",
    "bytes_in": "bytes_in", "bytes_out": "bytes_out", "jobs": "jobs", "jobs_failed": "jobs_failed", "job_ms": "job_ms",
    "job_cpu_ms": "job_cpu_ms", "act.upload": "uploads", "act.edit": "edits", "act.delete": "deletes",
}
#: A client with any of these in the month is billable for it.
BILLABLE = ("act.upload", "act.edit", "act.delete")


def bounds(month: str) -> tuple[datetime.date, datetime.date]:
    """``YYYY-MM`` to its first day and the first day of the next. ValueError for anything else."""
    if len(month) != 7 or month[4] != "-":
        raise ValueError(month)
    start = datetime.date(int(month[:4]), int(month[5:]), 1)
    return start, (start + datetime.timedelta(days=32)).replace(day=1)


def moments(start: datetime.date, end: datetime.date) -> dict:
    """The filter for AI calls from ``start`` up to ``end``, as moments rather than dates, so the index on ``at`` is used."""
    return {"at__gte": timezone.make_aware(datetime.datetime.combine(start, datetime.time())),
            "at__lt": timezone.make_aware(datetime.datetime.combine(end, datetime.time()))}


def blank() -> dict:
    return {**dict.fromkeys(COUNTS.values(), 0), "ai_calls": 0, "ai_failed": 0, "ai_tokens": 0, "ai_cost_micro_usd": 0, "storage_bytes": 0}


def _ai(start, end, *group):
    # Month boundaries in the deployment's time zone, as the meter's days are.
    rows = UsageEvent.objects.filter(**moments(start, end)).values(*group).annotate(
        calls=Count("id"), failed=Count("id", filter=~Q(outcome=Outcome.OK)), incoming=Sum("input_tokens"), outgoing=Sum("output_tokens"),
        cost=Sum("cost_micro_usd"))
    for row in rows:
        yield row, {"ai_calls": row["calls"], "ai_failed": row["failed"], "ai_tokens": (row["incoming"] or 0) + (row["outgoing"] or 0),
                    "ai_cost_micro_usd": row["cost"] or 0}


def _storage(firm_id) -> dict:
    """Bytes of stored documents by client, as they are now. Read inside the firm's context; only sizes come out."""
    with firm_context(firm_id):
        held = {str(r["client_id"]): r["size"] or 0
                for r in Document.objects.filter(firm_id=firm_id).values("client_id").annotate(size=Sum("byte_size"))}
        if sent := TicketFile.objects.filter(target_firm=firm_id).aggregate(size=Sum("size"))["size"]:
            held[str(NO_CLIENT)] = held.get(str(NO_CLIENT), 0) + sent  # files sent to support
        return held


def by_firm(month: str, firms) -> dict:
    """``firms`` is a list of (id, name)."""
    start, end = bounds(month)
    rows = {str(firm_id): {"firm_id": str(firm_id), "name": name, **blank(), "billable_clients": 0} for firm_id, name in firms}
    counted = UsageDay.objects.filter(day__gte=start, day__lt=end)
    for r in counted.values("target_firm", "measure").annotate(total=Sum("value")):
        row = rows.get(str(r["target_firm"]))
        if row and r["measure"] in COUNTS:
            row[COUNTS[r["measure"]]] = r["total"]
    active = counted.filter(measure__in=BILLABLE).exclude(target_client=NO_CLIENT).values("target_firm").annotate(
        n=Count("target_client", distinct=True))
    for r in active:
        if str(r["target_firm"]) in rows:
            rows[str(r["target_firm"])]["billable_clients"] = r["n"]
    for r, ai in _ai(start, end, "firm_id"):
        if str(r["firm_id"]) in rows:
            rows[str(r["firm_id"])].update(ai)
    for firm_id, row in rows.items():
        row["storage_bytes"] = sum(_storage(firm_id).values())

    days: dict[datetime.date, dict] = {}
    for r in counted.filter(measure__in=("requests", "cpu_ms", "job_ms")).values("day", "measure").annotate(total=Sum("value")):
        days.setdefault(r["day"], {})[r["measure"]] = r["total"]
    spent = dict(UsageEvent.objects.filter(**moments(start, end)).values_list("at__date").annotate(Sum("cost_micro_usd")))
    since = UsageDay.objects.aggregate(first=Min("day"))["first"]
    return {
        "month": month,
        "since": since.isoformat() if since else None,
        "firms": list(rows.values()),
        "days": [{"day": d.isoformat(), "requests": days.get(d, {}).get("requests", 0), "cpu_ms": days.get(d, {}).get("cpu_ms", 0),
                  "job_ms": days.get(d, {}).get("job_ms", 0), "ai_cost_micro_usd": spent.get(d) or 0}
                 for d in sorted(set(days) | set(spent))],
    }


def by_client(month: str, firm_id) -> list[dict]:
    start, end = bounds(month)
    with firm_context(firm_id):
        names = {str(pk): name for pk, name in Client.objects.filter(firm_id=firm_id).values_list("id", "name")}
    rows: dict[str, dict] = {}

    def row(client_id):
        key = str(client_id or NO_CLIENT)
        if key not in rows:
            # A client removed since it was counted keeps its line: it may still be billed for the month.
            label = names.get(key) or ("Not tied to a client" if key == str(NO_CLIENT) else "A removed client")
            rows[key] = {"client_id": key, "name": label, "billable": False, **blank()}
        return rows[key]

    for client_id in names:
        row(client_id)
    for r in UsageDay.objects.filter(target_firm=firm_id, day__gte=start, day__lt=end).values("target_client", "measure").annotate(total=Sum("value")):
        if r["measure"] in COUNTS:
            line = row(r["target_client"])
            line[COUNTS[r["measure"]]] = r["total"]
            if r["measure"] in BILLABLE and line["client_id"] != str(NO_CLIENT):
                line["billable"] = True
    for r, ai in _ai_for(firm_id, start, end):
        row(r["client_id"]).update(ai)
    for client_id, size in _storage(firm_id).items():
        row(client_id)["storage_bytes"] = size
    return sorted(rows.values(), key=lambda x: (-x["ai_cost_micro_usd"], -x["requests"], x["name"]))


def _ai_for(firm_id, start, end):
    rows = UsageEvent.objects.filter(firm_id=firm_id, **moments(start, end)).values("client_id").annotate(
        calls=Count("id"), failed=Count("id", filter=~Q(outcome=Outcome.OK)), incoming=Sum("input_tokens"), outgoing=Sum("output_tokens"),
        cost=Sum("cost_micro_usd"))
    for row in rows:
        yield row, {"ai_calls": row["calls"], "ai_failed": row["failed"], "ai_tokens": (row["incoming"] or 0) + (row["outgoing"] or 0),
                    "ai_cost_micro_usd": row["cost"] or 0}
