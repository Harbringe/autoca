"""Ending a person's open sessions, so a reset takes effect now and not when their cookie expires."""

from __future__ import annotations

from django.contrib.sessions.models import Session
from django.utils import timezone


def end_sessions(user) -> int:
    # Sessions are not indexed by person; the table is small (they last hours), so reading the live ones is cheap enough.
    mine = [s.pk for s in Session.objects.filter(expire_date__gt=timezone.now()).iterator()
            if s.get_decoded().get("_auth_user_id") == str(user.pk)]
    Session.objects.filter(pk__in=mine).delete()
    return len(mine)
