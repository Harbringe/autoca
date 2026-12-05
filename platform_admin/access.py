"""Who may use the admin: a superuser who belongs to no firm and has passed the second step in this session."""

from __future__ import annotations

import functools

from django.http import JsonResponse

from core.db.session import user_context
from superadmin.models import is_superadmin


def refuse(code: str, detail: str, status: int) -> JsonResponse:
    return JsonResponse({"code": code, "detail": detail}, status=status)


def sign_in_allowed(user) -> bool:
    # Memberships are under row-level security: without the person's own context every account looks firmless.
    with user_context(user.pk):
        return is_superadmin(user)


def owner_only(view):
    @functools.wraps(view)
    def gated(request, *args, **kwargs):
        user = request.user
        if not user.is_authenticated:
            return refuse("not_signed_in", "Sign in first.", 401)
        # The tenancy middleware has set this request's user context, so the membership lookup sees the truth.
        if not is_superadmin(user):
            return refuse("not_owner", "This is for the platform owner only.", 403)
        # Checked here too, so no setting that relaxes the second step elsewhere can relax it here.
        if not user.is_verified():
            return refuse("mfa_required" if user.has_mfa else "mfa_enrolment_required", "Complete the second sign-in step.", 403)
        return view(request, *args, **kwargs)

    return gated
