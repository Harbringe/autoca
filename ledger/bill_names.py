"""A second, closer look at a shop's name written by hand in its own script.

The first reading copies a whole page at once, and gets a handwritten name in Marathi or Hindi wrong far more often than a figure: a
figure is proved by the arithmetic and a name is not. So when the page writes a name in an Indian script, the head of the bill is sent
once more, enlarged, with one question: what is this name? The area the client trades in is given with it, because a customer's village
is nearly always near by.

One more model call, for such a bill only. No customer or supplier of the client is ever named to the model: the names it offers are
matched to the books here (``ledger.invoice_fill.match_party``). Off with ``INVOICE_NAME_LOOK``.
"""

from __future__ import annotations

import io
import json
import re
import time

from django.conf import settings

from integrations.llm.base import LLMError
from ledger.name_check import sounds_of, spelling_differs

#: The share of the page, from the top, that a bill's head is in; and how much it is enlarged.
HEAD_SHARE = 0.4
ENLARGE = 2
#: Wider than this after enlarging adds nothing a model can use.
WIDEST = 2400
#: Letters of the Indian scripts (Devanagari to Malayalam).
_INDIC = re.compile(r"[ऀ-ൿ]")

SYSTEM = "You copy handwriting exactly as it is written. Reply with one JSON object and nothing else."
ASK = (
    "The first image is a bill; the second is its upper part, enlarged. Near the top is the name of a shop or a person, usually with the "
    "kind of shop and the village or town after it. Copy that name letter by letter, in its own script. Do not swap a word for a commoner "
    "one: an unusual surname or village stays as it is written. Reply with {\"words\": [each word as written, in order], \"english\": the "
    "same words in English letters, spelled as they sound, \"other_readings\": [up to 3 other ways the whole name could be read, in its "
    "own script; empty if it is clear]}. Leave out the date, any number and the goods."
)
SCHEMA = {
    "type": "object",
    "additionalProperties": False,
    "properties": {
        "words": {"type": "array", "items": {"type": "string"}},
        "english": {"type": ["string", "null"]},
        "other_readings": {"type": "array", "items": {"type": "string"}},
    },
    "required": ["words", "english", "other_readings"],
}


def written_side(parsed) -> str:
    """``buyer_name`` or ``supplier_name``, whichever the page writes in an Indian script; blank for neither, or for both."""
    sides = [s for s in ("buyer_name", "supplier_name") if _INDIC.search(parsed.details.get(f"{s}_original", ""))]
    return sides[0] if len(sides) == 1 else ""


def area_of(client) -> str:
    """Where the client trades, in a line: its address on record, else the address its suppliers' bills print for it."""
    from ledger.invoice_intake import fields_of
    from ledger.models import BillKind, InvoiceReading

    if client is None:
        return ""
    address = " ".join(str(getattr(client, "address", "") or "").split())
    if not address:
        # A purchase not confirmed yet counts too: its kind is only suggested until the client's GSTIN is on record.
        read = InvoiceReading.objects.filter(firm_id=client.firm_id, client=client).exclude(kind=BillKind.SALES).order_by("-created_at")
        for reading in read[:30]:
            fields = fields_of(reading)
            if BillKind.PURCHASE in (reading.kind, fields.get("suggested_kind")):
                address = " ".join(str(fields.get("buyer_address") or "").split())
                if address:
                    break
    return address[:200]


def enlarged_head(page: bytes) -> bytes:
    from PIL import Image

    image = Image.open(io.BytesIO(page)).convert("RGB")
    head = image.crop((0, 0, image.width, max(1, int(image.height * HEAD_SHARE))))
    times = min(ENLARGE, max(1.0, WIDEST / head.width))
    head = head.resize((int(head.width * times), int(head.height * times)), Image.LANCZOS)
    out = io.BytesIO()
    head.save(out, format="PNG")
    return out.getvalue()


def question(area: str) -> str:
    if not area:
        return ASK
    return (
        f"{ASK} The business whose books these are is at: {area}. Those it trades with are mostly in the villages and towns around it, so "
        "weigh the real places of that district when the last word is hard to read; but when the letters plainly say another place, write that."
    )


def ask(pages: list[bytes], area: str, llm) -> tuple[dict, object]:
    reply = llm.complete_json_with_images(
        SYSTEM, question(area), [pages[0], enlarged_head(pages[0])], max_tokens=4096, schema=SCHEMA, effort=settings.INVOICE_READING_EFFORT
    )
    said = json.loads(reply.text)
    return (said if isinstance(said, dict) else {}), reply


def take(parsed, side: str, said: dict) -> None:
    """Put the closer reading in the form, keeping the first one and any other as readings the books may know the name by."""
    words = [" ".join(str(w).split()) for w in said.get("words") or [] if isinstance(w, str)]
    written = " ".join(w for w in words if w)[:120]
    english = said.get("english") or ""
    english = " ".join((" ".join(map(str, english)) if isinstance(english, list) else str(english)).split())[:120]
    if not _INDIC.search(written) or not english or spelling_differs(english, written):
        return
    first, first_written = getattr(parsed, side), parsed.details.get(f"{side}_original", "")
    others = [" ".join(str(o).split())[:120] for o in said.get("other_readings") or [] if isinstance(o, str)][:3]
    setattr(parsed, side, english)
    parsed.details[f"{side}_original"] = written
    parsed.name_readings = [o for o in dict.fromkeys([first_written, *others, first]) if o and o not in (written, english)]
    # The check was on the first spelling; this one was just checked.
    parsed.checks = [c for c in parsed.checks if c.name != "name_spelling"]
    if sounds_of(first_written) == sounds_of(written):
        parsed.unsure = [k for k in parsed.unsure if k != side]
    elif side not in parsed.unsure:
        parsed.unsure.append(side)


def look_closer(parsed, pages, llm, *, client=None) -> None:
    """``pages`` gives the page images, and is only called when they are wanted.

    Read a handwritten name again, closer. A failure leaves the first reading as it was: the bill is already read."""
    from ledger.invoice_vision import _record

    side = written_side(parsed)
    if not side or not getattr(settings, "INVOICE_NAME_LOOK", True):
        return
    started = time.monotonic()
    try:
        said, reply = ask(pages(), area_of(client), llm)
    except (LLMError, ValueError, OSError, IndexError):
        _record(client, "ERROR", None, started, 1)
        return
    _record(client, "OK", reply, started, 1)
    take(parsed, side, said)
