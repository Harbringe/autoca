"""Who may use the admin. The platform owner: a superuser who belongs to no firm. A support agent: an account the owner added, which
also belongs to no firm and reaches the support pages only. Both must have passed the second step in this session."""

from __future__ import annotations

import functools

from django.http import JsonResponse

from core.db.session import user_context
from core.models import FirmMembership
from platform_admin.models import SupportAgent
from superadmin.firmless import allow_firmless as owner_firmless
from superadmin.models import is_superadmin


def refuse(code: str, detail: str, status: int) -> JsonResponse:
    return JsonResponse({"code": code, "detail": detail}, status=status)


OWNER, SUPPORT = "owner", "support"
#: All a support agent's session can reach. Each view checks again; anything not named here is refused before a view runs.
SUPPORT_PATHS = ("/auth/csrf/", "/auth/logout/", "/auth/mfa/", "/auth/reset/", "/admin-api/me", "/admin-api/support/")


def role_of(user) -> str | None:
    """Call inside a request, or with the user context set: memberships are under row-level security."""
    if is_superadmin(user):
        return OWNER
    if not user.is_authenticated or not user.is_active or user.is_superuser:
        return None
    if not SupportAgent.objects.filter(user=user, is_active=True).exists():
        return None
    return None if FirmMembership.objects.filter(user=user, is_active=True).exists() else SUPPORT


def allow_firmless(request, membership) -> bool:
    """``settings.FIRMLESS_ACCESS`` for the admin: the requests served to an account that belongs to no firm."""
    if membership is not None:
        return False
    if request.path == "/auth/reset/":
        return True  # a link opened in a browser that is still signed in
    return owner_firmless(request, membership) or (request.path.startswith(SUPPORT_PATHS) and role_of(request.user) == SUPPORT)


def sign_in_allowed(user) -> bool:
    # Without the person's own context every account looks firmless.
    with user_context(user.pk):
        return role_of(user) is not None


def _admit(view, roles):
    @functools.wraps(view)
    def gated(request, *args, **kwargs):
        user = request.user
        if not user.is_authenticated:
            return refuse("not_signed_in", "Sign in first.", 401)
        # The tenancy middleware has set this request's user context, so the membership lookup sees the truth.
        role = role_of(user)
        if role not in roles:
            return refuse("not_owner", "This is for the platform owner only.", 403)
        # Checked here too, so no setting that relaxes the second step elsewhere can relax it here.
        if not user.is_verified():
            return refuse("mfa_required" if user.has_mfa else "mfa_enrolment_required", "Complete the second sign-in step.", 403)
        request.admin_role = role
        if request.method == "GET" and request.GET.get("quiet") == "1":
            # The page asking by itself, with nobody at it. Every request renews this session, and these must not, or a computer
            # left open would stay signed in for ever.
            request.session.save = lambda *a, **k: None
        return view(request, *args, **kwargs)

    return gated


def owner_only(view):
    return _admit(view, {OWNER})


def desk(view):
    """The owner and support agents."""
    return _admit(view, {OWNER, SUPPORT})
