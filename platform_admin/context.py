"""What goes along with a ticket so that support can find the fault: what the browser noted, and what the server saw.

Copied onto the ticket when it is made, because a support agent cannot read a firm's records. Addresses and codes only: no client
names, no figures, and nothing about a colleague. The person who asks is shown the same list.
"""

from __future__ import annotations

import datetime
import os
import re

from django.utils import timezone

from core.models import AuditLog, Job, JobStatus
from platform_admin.models import AccountControl

#: What the browser may say, and how much of it is kept.
WORDS = {"steps": 2000, "expected": 1000, "often": 40, "where": 300, "page": 300, "browser": 400, "screen": 40, "window": 40,
         "language": 40, "timezone": 60, "build": 80, "theme": 20}
FAILURE = {"at": 40, "method": 8, "path": 300, "status": 4, "code": 60, "id": 64}


def _bare(path) -> str:
    return str(path).split("?")[0].split("#")[0]


def from_browser(said) -> dict:
    if not isinstance(said, dict):
        return {}
    kept = {k: str(said[k]).strip()[:n] for k, n in WORDS.items() if isinstance(said.get(k), str | int) and str(said[k]).strip()}
    if "page" in kept:
        kept["page"] = _bare(kept["page"])
    listed = {k: said[k] for k in ("trail", "failures", "crashes") if isinstance(said.get(k), list)}
    kept["trail"] = [_bare(p)[:300] for p in listed.get("trail", [])[-10:] if isinstance(p, str)]
    kept["crashes"] = [c[:300] for c in listed.get("crashes", [])[-5:] if isinstance(c, str)]
    kept["failures"] = [{k: (_bare(f[k]) if k == "path" else str(f[k]))[:n] for k, n in FAILURE.items() if f.get(k) not in (None, "")}
                        for f in listed.get("failures", [])[-10:] if isinstance(f, dict)]
    return {k: v for k, v in kept.items() if v}


#: Where in the file it stopped. The rest of the message can quote the client's own statement, so only this is taken from it.
PLACE = re.compile(r"\b(page|row|line|sheet)\s+(\d{1,6})\b", re.IGNORECASE)


def _job(j) -> dict:
    name = str((j.payload or {}).get("filename") or j.message)
    kind = os.path.splitext(name)[1].lower().lstrip(".")
    took = (j.finished_at - j.started_at).total_seconds() if j.finished_at and j.started_at else None
    said = {"at": j.created_at.isoformat(), "kind": j.kind, "code": j.error_code, "id": str(j.pk),
            "place": ", ".join(dict.fromkeys(f"{what.lower()} {n}" for what, n in PLACE.findall(j.error)[:3])),
            "file": kind if re.fullmatch(r"[a-z0-9]{2,5}", kind) else "", "seconds": round(took) if took is not None else None}
    return {k: v for k, v in said.items() if v not in ("", None)}


def from_server(request) -> dict:
    """Inside the firm's own context. Only this person's own requests and jobs."""
    now, me = timezone.now(), request.user
    refused = AuditLog.objects.filter(user=me, status_code__gte=400, created_at__gte=now - datetime.timedelta(hours=2)).exclude(
        path__startswith="/api/v1/support/").order_by("-created_at")[:10]
    jobs = Job.objects.filter(created_by=me, status=JobStatus.FAILED, created_at__gte=now - datetime.timedelta(days=1)).order_by("-created_at")[:5]
    control = AccountControl.objects.filter(target_firm=request.firm.pk).values_list("state", flat=True).first()
    return {
        "role": request.membership.get_role_display(), "account": control or "open",
        "refused": [{"at": r.created_at.isoformat(), "method": r.method, "path": _bare(r.path), "status": str(r.status_code), "id": r.request_id} for r in refused],
        "jobs": [_job(j) for j in jobs],
    }
