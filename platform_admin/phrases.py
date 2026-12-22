"""A request from the firm app, in words: "Added parties", "Statements: upload". Taken from the route's own name, so a new screen reads sensibly
without anyone adding it here."""

from __future__ import annotations

import functools
import re

from django.urls import Resolver404, resolve

_UUID = re.compile(r"[0-9a-fA-F]{8}(?:-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12}")
_NIL = "00000000-0000-0000-0000-000000000000"
_VERBS = {"GET": "Opened", "HEAD": "Opened", "POST": "Added to", "PUT": "Changed", "PATCH": "Changed", "DELETE": "Removed from"}
_WORDS = {"gst": "GST", "tds": "TDS", "gstr3b": "GSTR-3B", "gstin": "GSTIN", "boms": "bills of material", "otp": "OTP"}
_NAMED = {"client-list": "clients", "client-detail": "client", "client-profile": "client profile"}


def phrase(method: str, path: str) -> str:
    # Ids are the only part that differs between two calls of one route, so what is remembered stays small.
    return _phrase(method, _UUID.sub(_NIL, path.split("?", 1)[0]))


@functools.lru_cache(maxsize=1024)
def _phrase(method: str, path: str) -> str:
    try:
        name = resolve(path, urlconf="config.urls").url_name or ""
    except Resolver404:
        return ""
    whole = re.sub(r"-(list|detail)$", "", name)
    bare = _NAMED.get(name) or " ".join(_WORDS.get(w, w) for w in whole.removeprefix("client-").split("-"))
    if name in _NAMED or whole != name or method not in ("POST",):
        return f"{_VERBS.get(method, method)} {bare}"
    return bare[:1].upper() + bare[1:]
