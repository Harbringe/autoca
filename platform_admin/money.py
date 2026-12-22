"""The admin's API for costs, income, alerts, firm logs and a firm's data."""

from __future__ import annotations

import re
from decimal import Decimal

from django.http import FileResponse, JsonResponse
from django.utils import timezone

from core.db.session import firm_context
from core.models import Client
from platform_admin import billing, costs, export, insight, meter, usage
from platform_admin.console import REASON, firm_or_404, rate
from platform_admin.http import NotFound, Refused, body, endpoint, text
from platform_admin.models import AlertDismissal, CostLine, CostRunning, FirmLog, UsageDay
from platform_admin.record import record
from superadmin.models import PlatformFirmStats
from usage.models import UsageEvent


def _month(value: str) -> str:
    value = value or f"{timezone.localdate():%Y-%m}"
    try:
        start, _end = usage.bounds(value)
    except ValueError as exc:
        raise Refused("Give a month as YYYY-MM.") from exc
    if start > timezone.localdate():
        raise Refused("That month has not begun.")
    return value


def _firms():
    return list(PlatformFirmStats.objects.all().order_by("name"))


def _cents(amount: Decimal) -> float:
    """Kept to a fraction of a cent, so a column of them adds up to the total before it is rounded to be shown."""
    return float(round(amount, 4))


def _net(row: dict) -> dict:
    return {"gross_paise": row["gross"], "credit_paise": row["credit"], "net_paise": row["gross"] - row["credit"], "by": row["by"],
            "gross_cents": _cents(row["usd"]), "credit_cents": _cents(row["usd_credit"]), "net_cents": _cents(row["usd"] - row["usd_credit"]),
            "by_cents": {k: _cents(v) for k, v in row["usd_by"].items()}}


def _trend(month: str, firm_id=None) -> list[dict]:
    """Twelve months to this one. For one firm each month is divided first; for the platform the bills alone are enough."""
    out, months = [], costs.months_back(month)
    window, invoiced = costs.Window(months), billing.invoiced_by_month(months)
    for m in months:
        billed = invoiced[m]
        if firm_id:
            row = costs.by_firm(costs.divided(m, window)).get(str(firm_id)) or costs._tally()
            came = billed.get(str(firm_id), 0)
        else:
            row, came = costs.whole(costs.lines(m, window)), sum(billed.values())
        out.append({"month": m, **_net(row), "invoiced_paise": came})
    return out


@endpoint("GET")
def overview(request):
    month = _month(request.GET.get("month", ""))
    meter.snapshot_storage()
    start, end = usage.bounds(month)
    lines, billed, firms = costs.divided(month), billing.invoiced(start, end), _firms()
    spent, rest, total = costs.by_firm(lines), costs.unsplit(lines), costs.whole(lines)
    names = {str(f.id): f.name for f in firms}
    rows = [{"firm_id": k, "name": names.get(k, "A removed firm"), **_net(spent.get(k) or costs._tally()), "invoiced_paise": billed.get(k, 0)}
            for k in {*names, *spent, *billed}]
    since = UsageDay.objects.order_by("day").values_list("day", flat=True).first()
    running = CostRunning.objects.filter(month=start).first()
    return JsonResponse({
        "month": month, "total": _net(total), "unsplit": _net(rest), "invoiced_paise": sum(billed.values()),
        "firms": sorted(rows, key=lambda r: (-r["gross_paise"], r["name"], r["firm_id"])), "lines": [costs.line_row(x) for x in lines],
        "trend": _trend(month), "ai": costs.ai_detail(month, lines), "rate": str(costs.usd_rate().normalize()),
        "since": since.isoformat() if since else None, "open": end > timezone.localdate(),
        "aws": "billed" if CostLine.objects.filter(source="aws", start=start).exists() else "running" if running else "none",
        "aws_taken_at": running.taken_at.isoformat() if running else None,
        "categories": [{"key": k, "name": name} for k, (name, _rule) in costs.CATEGORIES.items()],
    })


@endpoint("GET")
def aws_credits(request):
    return JsonResponse(costs.credits())


@endpoint("GET")
def firm_costs(request, firm_id):
    month = _month(request.GET.get("month", ""))
    firm_or_404(firm_id)
    start, end = usage.bounds(month)
    lines = costs.divided(month)
    with firm_context(firm_id):
        names = {str(pk): name for pk, name in Client.objects.filter(firm_id=firm_id).values_list("id", "name")}
    names[str(meter.NO_CLIENT)] = "Not tied to a client"
    total = costs.by_firm(lines).get(str(firm_id)) or costs._tally()
    return JsonResponse({
        "month": month, "total": _net(total), "invoiced_paise": billing.invoiced(start, end).get(str(firm_id), 0),
        "clients": sorted(({"client_id": k, "name": names.get(k, "A removed client"), **_net(r)} for k, r in costs.by_client(lines, firm_id).items()),
                          key=lambda r: (-r["gross_paise"], r["name"])),
        "lines": [r for r in (costs.line_row(x, firm_id) for x in lines) if r["share_paise"]], "trend": _trend(month, firm_id),
        "categories": [{"key": k, "name": name} for k, (name, _rule) in costs.CATEGORIES.items()],
    })


@endpoint("GET", "POST")
def bills(request):
    if request.method == "GET":
        undone = set(CostLine.objects.filter(reverses__isnull=False).values_list("reverses", flat=True))
        names = {f.id: f.name for f in _firms()}
        return JsonResponse({"bills": [{
            "id": str(r.pk), "source": r.source, "vendor": r.vendor, "service": r.service, "category": r.category,
            "split": f"{names.get(r.target_firm, 'A removed firm')} only" if r.split == "firm" else costs.RULES[r.split],
            "start": r.start.isoformat(), "end": r.end.isoformat(), "original": costs._money(r.currency, r.gross), "rate": f"{r.rate.normalize():f}" if r.rate_assumed else "",
            "paid_on": r.paid_on.isoformat() if r.paid_on else None, "gross_paise": r.gross_paise,
            "credit_paise": r.credit_paise, "net_paise": r.gross_paise - r.credit_paise, "reference": r.reference,
            "state": "reversal" if r.reverses_id else "reversed" if r.pk in undone else "kept"} for r in CostLine.objects.all()[:1000]],
            "models": sorted(m for m in UsageEvent.objects.order_by().values_list("model", flat=True).distinct() if m), "rules": costs.RULES, "categories": [{"key": k, "name": n, "split": s} for k, (n, s) in costs.CATEGORIES.items()],
            "vendors": sorted({*CostLine.objects.order_by().values_list("vendor", flat=True).distinct(), "OpenAI", "Sandbox"} - {"AWS"})})
    data = body(request)
    category = text(data, "category")
    if category not in costs.CATEGORIES:
        raise Refused("Choose what the bill is for.")
    split = text(data, "split") or costs.CATEGORIES[category][1]
    if split not in costs.RULES:
        raise Refused("Choose how to divide it.")
    firm = firm_or_404(data["firm_id"]) if split == "firm" and data.get("firm_id") else None
    if split == "firm" and firm is None:
        raise Refused("Choose the firm it was for.")
    start, end = billing.date(data.get("start"), "The first day", required=True), billing.date(data.get("end"), "The last day", required=True)
    if not start <= end or (end - start).days > 1100:
        raise Refused("The last day must come after the first, and within three years of it.")
    models = [m.strip() for m in text(data, "ai_models", limit=400).split(",") if m.strip()]
    if category == "ai" and not models:
        raise Refused("Say which AI models the bill is for, or type all.")
    models = [] if category != "ai" or [m.lower() for m in models] == ["all"] else models
    unknown = [m for m in models if not UsageEvent.objects.filter(model=m).exists()]
    if unknown:
        raise Refused(f"No call to {unknown[0]} has been counted. Check the name, or type all.")
    paid_on = billing.date(data.get("paid_on"), "The day it was paid", required=True)
    currency = text(data, "currency") or "INR"
    if currency not in ("INR", "USD"):
        raise Refused("Give the bill in rupees or dollars.")
    gross = Decimal(billing.paise(data.get("gross"), "The price", minimum=1)) / 100
    credit = Decimal(billing.paise(data.get("credit"), "The credit")) / 100
    if credit > gross:
        raise Refused("Credits cannot be more than the price.")
    used, net, assumed = Decimal(1), gross - credit, False
    if currency == "USD":
        charged = billing.paise(data.get("charged"), "What your bank took")
        if charged and not net:
            raise Refused("Credits covered the whole bill, so your bank took nothing.")
        # What the bank took is exact; without it, or a rate, the usual rate is only a guess and the line says so.
        given = rate(data.get("rate"))
        assumed = not charged and given is None
        used = Decimal(charged) / 100 / net if charged else given or costs.usd_rate()
        credit_paise = costs.nearest(credit * used * 100)
        gross_paise = charged + credit_paise if charged else costs.nearest(gross * used * 100)
    else:
        gross_paise, credit_paise = int(gross * 100), int(credit * 100)
    made = CostLine.objects.create(
        vendor=text(data, "vendor", required="Say who the bill is from.", limit=60), service=text(data, "service", limit=120), category=category,
        split=split, target_firm=firm.id if firm else None, start=start, end=end, currency=currency, gross=gross, credit=credit,
        rate=used, gross_paise=gross_paise, credit_paise=credit_paise, rate_assumed=assumed,
        ai_models=models, paid_on=paid_on, reference=text(data, "reference", limit=80))
    record(request, "cost.add", target_type="cost", target_id=made.pk, target_label=f"{made.vendor}, {start:%b %Y}", firm=made.target_firm,
           after={"gross_paise": gross_paise, "credit_paise": credit_paise, "reference": made.reference})
    return JsonResponse({"id": str(made.pk)}, status=201)


@endpoint("POST")
def bill_reverse(request, line_id):
    reason = text(body(request), "reason", required=REASON)
    row = CostLine.objects.filter(pk=line_id).first()
    if row is None:
        raise NotFound("That line does not exist.")
    made = costs.reverse(row, reason)
    record(request, "cost.reverse", target_type="cost", target_id=made.pk, target_label=f"{row.vendor}, {row.start:%b %Y}", firm=row.target_firm,
           after={"gross_paise": made.gross_paise}, reason=reason)
    return JsonResponse({}, status=201)


@endpoint("POST")
def read_aws(request):
    data = body(request)
    month = _month(text(data, "month", limit=7))
    done = costs.import_aws(month, rate(data.get("rate")))
    record(request, "cost.aws", target_type="cost", target_label=month, after=done)
    return JsonResponse(done)


@endpoint("GET")
def income(request):
    return JsonResponse(insight.income(_firms()))


@endpoint("GET")
def health(request):
    return JsonResponse({"firms": insight.health(_firms())})


@endpoint("GET", "POST")
def alerts(request):
    if request.method == "GET":
        return JsonResponse({"alerts": insight.alerts(_firms())})
    data = body(request)
    key = text(data, "key", limit=160)
    row = next((a for a in insight.alerts(_firms()) if a["key"] == key), None)
    if row is None:
        raise NotFound("That alert is no longer there.")
    reason = text(data, "reason", required="Say why it can be put away.")
    AlertDismissal.objects.create(key=key, reason=reason)
    record(request, "alert.dismiss", target_type="alert", target_id=key[:64], target_label=f"{row['title']}: {row['detail']}", firm=row["firm_id"], reason=reason)
    return JsonResponse({})


def _log_row(r: FirmLog) -> dict:
    return {"id": str(r.pk), "at": r.at.isoformat(), "kind": r.kind, "text": r.text, "settled_at": r.settled_at.isoformat() if r.settled_at else None}


@endpoint("GET", "POST")
def firm_log(request, firm_id):
    firm = firm_or_404(firm_id)
    if request.method == "GET":
        return JsonResponse({"log": [_log_row(r) for r in FirmLog.objects.filter(target_firm=firm_id)[:500]]})
    data = body(request)
    kind = text(data, "kind")
    if kind not in FirmLog.KINDS:
        raise Refused("Choose what it was.")
    made = FirmLog.objects.create(target_firm=firm_id, kind=kind, text=text(data, "text", required="Write what happened.", limit=5000))
    record(request, "firm.log", target_type="firm", target_id=firm_id, target_label=firm.name, firm=firm_id, after={"kind": kind})
    return JsonResponse({"id": str(made.pk)}, status=201)


@endpoint("POST")
def log_settle(request, firm_id, log_id):
    changed = FirmLog.objects.filter(pk=log_id, target_firm=firm_id, kind="problem", settled_at__isnull=True).update(settled_at=timezone.now())
    if not changed:
        raise NotFound("That problem is not open.")
    record(request, "firm.log_settled", target_type="firm", target_id=firm_id, target_label=firm_or_404(firm_id).name, firm=firm_id)
    return JsonResponse({})


@endpoint("POST")
def firm_export(request, firm_id):
    firm, reason = firm_or_404(firm_id), text(body(request), "reason", required=REASON)
    name, archive, counts = export.build(firm_id)
    record(request, "firm.export", target_type="firm", target_id=firm_id, target_label=firm.name, firm=firm_id, after=counts, reason=reason)
    stem = re.sub(r"[^A-Za-z0-9]+", "-", name).strip("-").lower() or "firm"
    return FileResponse(archive, as_attachment=True, filename=f"{stem}-{timezone.localdate()}.zip", content_type="application/zip")
