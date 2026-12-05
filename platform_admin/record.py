"""Writing an AdminAction. Called inside the same transaction as the change it describes."""

from __future__ import annotations

from core.http import client_ip, request_id
from platform_admin.models import AdminAction


def record(request, action: str, *, target_type="", target_id="", target_label="", firm=None, before=None, after=None, reason=""):
    return AdminAction.objects.create(
        actor_id=request.user.pk,
        actor_email=request.user.email,
        action=action,
        target_type=target_type,
        target_id=str(target_id or ""),
        target_label=str(target_label or "")[:255],
        target_firm=firm,
        before=before or {},
        after=after or {},
        reason=reason,
        ip_address=client_ip(request),
        request_id=request_id(request)[:64],
    )
