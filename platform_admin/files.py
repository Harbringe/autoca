"""Screenshots, recordings and documents sent with a support message.

What a file is comes from its bytes, never from its name. Pictures and video are shown on the page; anything else can only be
downloaded, so nothing a person sends is ever opened as a page of ours.
"""

from __future__ import annotations

import contextlib
import datetime
import logging
import re
import uuid
from dataclasses import dataclass

from django.db.models import Sum
from django.http import HttpResponse
from django.utils import timezone
from django.utils.http import content_disposition_header

from integrations.files import CSV, DOCX, PDF, XLSX, sniff
from integrations.registry import get_storage
from platform_admin.models import TicketFile

logger = logging.getLogger("autoca.admin")
MB = 1024 * 1024
MAX_FILES = 5
MAX_BYTES = {"image": 10 * MB, "video": 50 * MB, "file": 25 * MB}
#: All the files of one message: they are held in memory together while they are checked and stored.
MESSAGE_BYTES = 60 * MB
#: What one firm may send in 30 days, so storage cannot be filled through here.
FIRM_BYTES = 2048 * MB
#: The most sent in answer to one request for part of a file. A player asks for the next part itself.
PART = 4 * MB
_VIDEO_BRANDS = (b"isom", b"iso2", b"iso4", b"iso5", b"iso6", b"mp41", b"mp42", b"avc1", b"M4V ", b"MSNV", b"3gp4", b"3gp5", b"qt  ")
_TEXT = {".csv", ".txt", ".log", ".xml", ".json"}


class Unfit(Exception):
    """The file cannot be taken. The message says why, for the person."""


@dataclass(frozen=True)
class Kept:
    id: uuid.UUID
    name: str
    content_type: str
    size: int
    key: str


def _type(head: bytes, whole: bytes, name: str) -> str | None:
    if head.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if head.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    if head.startswith((b"GIF87a", b"GIF89a")):
        return "image/gif"
    if head.startswith(b"RIFF") and head[8:12] == b"WEBP":
        return "image/webp"
    if head.startswith(b"\x1aE\xdf\xa3"):
        return "video/webm" if b"webm" in head else None
    if head[4:8] == b"ftyp":
        return "video/mp4" if head[8:12] in _VIDEO_BRANDS else None
    ending = re.search(r"\.\w+$", name.lower())
    if ending and ending[0] in _TEXT:
        return "text/plain" if b"\x00" not in whole[:4096] or whole.startswith((b"\xff\xfe", b"\xfe\xff")) else None
    if head.startswith(b"\xd0\xcf\x11\xe0") and ending and ending[0] in (".xls", ".doc"):
        return "application/octet-stream"
    return {PDF: "application/pdf", XLSX: "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            DOCX: "application/vnd.openxmlformats-officedocument.wordprocessingml.document", CSV: "text/plain"}.get(sniff(whole, name))


def shown_as(content_type: str) -> str:
    kind = content_type.split("/")[0]
    return kind if kind in ("image", "video") else "file"


def _checked(upload) -> tuple[str, str, bytes]:
    name = re.sub(r'[\x00-\x1f\x7f<>:"/\\|?*]+', "_", upload.name or "").strip()[-120:] or "file"
    if upload.size > max(MAX_BYTES.values()):
        raise Unfit(f"{name} is too large. A recording can be up to {MAX_BYTES['video'] // MB} MB.")
    data = upload.read()
    if not data:
        raise Unfit(f"{name} is empty.")
    kind = _type(data[:64], data, name)
    if kind is None:
        heic = " Send the photo as JPG or PNG." if name.lower().endswith((".heic", ".heif")) else ""
        raise Unfit(f"{name} cannot be sent.{heic or ' Send a picture, a recording (MP4 or WebM), a PDF, or an Excel, Word, CSV, XML or text file.'}")
    most = MAX_BYTES[shown_as(kind)]
    if len(data) > most:
        raise Unfit(f"{name} is too large. The most is {most // MB} MB.")
    return name, kind, data


@contextlib.contextmanager
def stored(firm_id, uploads):
    """Checks every file, then puts them in the firm's own part of storage. If what follows fails, they are taken out again.
    Call it before the ticket is locked: a slow upload must not hold up the conversation."""
    if len(uploads) > MAX_FILES:
        raise Unfit(f"Send up to {MAX_FILES} files at a time.")
    if sum(u.size for u in uploads) > MESSAGE_BYTES:
        raise Unfit(f"These files are too large together. Send up to {MESSAGE_BYTES // MB} MB in one message, and the rest in the next.")
    checked = [_checked(u) for u in uploads]
    if checked:
        month = TicketFile.objects.filter(target_firm=firm_id, at__gte=timezone.now() - datetime.timedelta(days=30))
        if (month.aggregate(n=Sum("size"))["n"] or 0) + sum(len(d) for _, _, d in checked) > FIRM_BYTES:
            raise Unfit("Too many large files have been sent this month. Send the message without them and we will arrange it.")
    kept: list[Kept] = []
    try:
        for name, kind, data in checked:
            one = uuid.uuid4()
            storage = get_storage()
            key = storage.tenant_key(firm_id, "support", str(one))
            try:
                storage.put(key, data, kind)
            except Exception as exc:
                logger.exception("a support file could not be stored")
                raise Unfit(f"{name} could not be stored. Try again, or send the message without it.") from exc
            kept.append(Kept(one, name, kind, len(data), key))
        yield kept
    except BaseException:
        for one in kept:
            with contextlib.suppress(Exception):
                get_storage().delete(one.key)
        raise


def described(entry_files) -> list[dict]:
    return [{"id": str(f.pk), "name": f.name, "size": f.size, "kind": shown_as(f.content_type)} for f in entry_files]


def respond(request, row: TicketFile) -> HttpResponse:
    storage = get_storage()
    key = storage.verify_tenant_key(row.key, row.target_firm)
    asked = re.fullmatch(r"bytes=(\d+)-(\d*)", request.headers.get("Range", ""))
    try:
        if asked:
            first = int(asked[1])
            last = min(int(asked[2] or row.size - 1), row.size - 1, first + PART - 1)
            if first > last:
                return HttpResponse(status=416, headers={"Content-Range": f"bytes */{row.size}"})
            answer = HttpResponse(storage.get_range(key, first, last), status=206, content_type=row.content_type)
            answer["Content-Range"] = f"bytes {first}-{last}/{row.size}"
        else:
            answer = HttpResponse(storage.get(key), content_type=row.content_type)
    except Exception:  # noqa: BLE001 -- a store that is away, or refused on this computer
        logger.warning("support file %s could not be read", row.pk, exc_info=True)
        return HttpResponse("This file could not be opened from here.", status=503, content_type="text/plain")
    answer["Accept-Ranges"] = "bytes"
    answer["Content-Disposition"] = content_disposition_header(shown_as(row.content_type) == "file", row.name)
    answer["Content-Security-Policy"] = "default-src 'none'; sandbox"
    answer["Cache-Control"] = "private, max-age=300"
    return answer
