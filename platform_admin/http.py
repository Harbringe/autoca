"""One shape for every admin endpoint: JSON in, JSON out, one transaction, rules refused in words."""

from __future__ import annotations

import functools
import json

from django.core.exceptions import ValidationError
from django.db import transaction
from django.views.decorators.http import require_http_methods

from platform_admin.access import owner_only, refuse


class NotFound(Exception):
    pass


class Refused(Exception):
    pass


def body(request) -> dict:
    if (request.content_type or "").startswith("multipart/"):
        return request.POST.dict()  # a message with files: every value is text
    try:
        data = json.loads(request.body or b"{}")
    except (ValueError, TypeError):
        return {}
    return data if isinstance(data, dict) else {}


def text(data: dict, key: str, *, required: str = "", limit: int = 500) -> str:
    value = str(data.get(key) or "").strip()[:limit]
    if required and not value:
        raise Refused(required)
    return value


def endpoint(*methods, gate=owner_only):
    """For the owner alone unless ``gate`` says otherwise."""

    def wrap(view):
        @functools.wraps(view)
        def run(request, *args, **kwargs):
            try:
                # The change and its AdminAction are written together or not at all.
                with transaction.atomic():
                    return view(request, *args, **kwargs)
            except NotFound as exc:
                return refuse("not_found", str(exc) or "That no longer exists.", 404)
            except Refused as exc:
                return refuse("refused", str(exc), 400)
            except ValidationError as exc:
                return refuse("refused", "; ".join(exc.messages), 400)

        return require_http_methods(list(methods))(gate(run))

    return wrap
