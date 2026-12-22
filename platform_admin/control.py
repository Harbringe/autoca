"""What a firm may do, enforced inside the firm app.

Reached only through settings (``MIDDLEWARE``, ``FIRMS_PAUSED``, ``FIRM_NOTICES``), so removing the admin removes it. A firm
nobody has set anything for is active. A disabled firm is refused earlier, by the tenancy middleware.
"""

from __future__ import annotations

from django.db.models import Q
from django.http import JsonResponse
from django.utils import timezone

from platform_admin.models import AccountControl, Notice

READ_ONLY_WORDS = "Your firm's account is read-only for now. You can look at everything and download reports, but not change anything."
_UNSAFE = {"POST", "PUT", "PATCH", "DELETE"}


def _in_force(row) -> bool:
    return row.state == AccountControl.READ_ONLY and (row.until is None or row.until >= timezone.localdate())


def restriction(firm_id) -> AccountControl | None:
    """The restriction the firm is under today, or None."""
    row = AccountControl.objects.filter(target_firm=firm_id).order_by("-at").first()
    return row if row is not None and _in_force(row) else None


def restricted() -> dict[str, AccountControl]:
    newest = AccountControl.objects.order_by("target_firm", "-at").distinct("target_firm")
    return {str(row.target_firm): row for row in newest if _in_force(row)}


def paused_firms() -> set[str]:
    """Firms whose background work waits. It is kept, and carries on when the restriction is lifted."""
    return set(restricted())


def live_notices():
    return Notice.objects.filter(ended_at__isnull=True, until__gte=timezone.localdate())


def notices(firm) -> list[str]:
    """What the firm's people are told at the top of every page."""
    row = restriction(firm.pk)
    told = [row.message or READ_ONLY_WORDS] if row else []
    return told + list(live_notices().filter(Q(target_firm=None) | Q(target_firm=firm.pk)).order_by("at").values_list("message", flat=True))


class AccessMiddleware:
    """Refuses changes from a read-only firm. Inside the tenancy middleware, so the firm is known, and inside the audit one, so
    the refusal is on record."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        return self.get_response(request)

    def process_view(self, request, view, args, kwargs):
        firm = getattr(request, "firm", None)
        if firm is None or request.method not in _UNSAFE or request.path_info.startswith("/auth/"):
            return None  # signing in and out, and the second step, always work
        if "preview" in (request.resolver_match.url_name or ""):
            return None  # looks at a file and saves nothing
        if request.path_info.startswith("/api/v1/support/"):
            return None  # a read-only firm must be able to ask why
        row = restriction(firm.pk)
        if row is None:
            return None
        return JsonResponse({"code": "firm_read_only", "detail": row.message or READ_ONLY_WORDS}, status=403)
