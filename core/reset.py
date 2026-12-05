"""Using a password reset link. The link is made by the platform owner (platform_admin) and shown to them once; this is where
the person it is for chooses a new password. Their second step is not touched, so the link alone does not open the account."""

from __future__ import annotations

import json
import logging

from django.contrib.auth.password_validation import validate_password
from django.contrib.auth.tokens import default_token_generator
from django.core.exceptions import ValidationError
from django.http import JsonResponse
from django.utils.http import urlsafe_base64_decode
from django.views.decorators.http import require_POST

from core import throttle
from core.http import client_ip
from core.models import User

security_log = logging.getLogger("autoca.security")

_DEAD = "This link no longer works. Ask for a new one."


def _owner_of(token: str) -> tuple[User | None, str]:
    uid, _, secret = token.partition(".")
    try:
        user = User.objects.filter(pk=urlsafe_base64_decode(uid).decode(), is_active=True, is_superuser=False).first()
    except (ValueError, TypeError, UnicodeDecodeError, ValidationError):
        return None, secret
    return user, secret


@require_POST
def reset_password(request):
    address = client_ip(request) or ""
    try:
        throttle.check("password_reset", address)
    except throttle.Throttled as exc:
        return JsonResponse({"code": "too_many_attempts", "detail": "Too many attempts. Try again later."}, status=429,
                            headers={"Retry-After": str(exc.retry_after)})
    try:
        data = json.loads(request.body or b"{}")
        token, password = str(data.get("token", ""))[:300], str(data.get("password", ""))[:200]
    except (ValueError, TypeError, AttributeError):
        token, password = "", ""
    user, secret = _owner_of(token)
    if user is None or not default_token_generator.check_token(user, secret):
        throttle.record_failure("password_reset", address)
        return JsonResponse({"code": "dead_link", "detail": _DEAD}, status=400)
    try:
        validate_password(password, user)
    except ValidationError as exc:
        return JsonResponse({"code": "weak_password", "detail": " ".join(exc.messages)}, status=400)
    user.set_password(password)  # changes the hash the link was made from, so it works once
    user.save(update_fields=["password"])
    security_log.info("password reset by link user=%s ip=%s", user.pk, address)
    return JsonResponse({"detail": "Password changed. Sign in with it."})
