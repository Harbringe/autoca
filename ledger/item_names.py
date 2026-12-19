"""One tidy way to write a product's name, with its size and its packs told apart.

Bills print the same product in many ways: ``Namuna Gold Soyabean Ref.Oil 1 Ltr Pp (12 Pack)``, ``NAMUNA GOLD SOYABEAN REF OIL 12X1 LTR``.
``tidy`` writes both as ``Namuna Gold Soyabean Ref Oil 1 Ltr 12 Pack`` and says the size is ``1 Ltr`` and a unit holds 12 of them.

Used for a *new* stock item's name and to compare names. A name already on a client's list, or brought from Tally, is never rewritten.
Text only: nothing here reads the books.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from core.names import normalise

_UNITS = {
    "Ltr": ("l", "lt", "lit", "ltr", "ltrs", "litre", "litres", "liter", "liters"),
    "ml": ("ml", "mls"),
    "Kg": ("kg", "kgs", "kilo", "kilos"),
    "Gm": ("g", "gm", "gms", "gram", "grams"),
}
_UNIT_OF = {spelling: unit for unit, spellings in _UNITS.items() for spelling in spellings}
_UNIT = "|".join(sorted(_UNIT_OF, key=len, reverse=True))
_SIZE = rf"(\d+(?:\.\d+)?)\s*({_UNIT})(?![a-z])\.?"
_COUNT = r"(?:packs?|pkts?|pcs?|pouch(?:es)?|bottles?)(?![a-z])\.?"

#: "12 x 1 Ltr", then "1 Ltr x 12", then a size with the count said in words on either side, then a size alone.
_SHAPES = (
    (re.compile(rf"(?<![\w.])(\d+)\s*[x×*]\s*{_SIZE}", re.I), (2, 3, 1)),
    (re.compile(rf"(?<![\w.]){_SIZE}\s*[x×*]\s*(\d+)(?![\w.])(?:\s*{_COUNT})?", re.I), (1, 2, 3)),
    (re.compile(rf"(?<![\w.]){_SIZE}", re.I), (1, 2, None)),
)
_COUNTED = re.compile(rf"(?<![\w.])(?:(\d+)\s*-?\s*{_COUNT}|pack\s+of\s+(\d+))", re.I)
#: What the packet is made of, which says nothing of the product when the size is there too.
_PACKING = frozenset({"pp", "hdpe", "ldpe", "bopp"})
_INITIALS = re.compile(r"^(?:[A-Za-z]\.)+[A-Za-z]?\.?$")
#: Sizes measured the same way, so 500 ml and 0.5 Ltr are one size.
_BASE = {"Ltr": ("l", 1000), "ml": ("l", 1), "Kg": ("kg", 1000), "Gm": ("kg", 1)}


@dataclass(frozen=True)
class ItemName:
    name: str
    #: As written in the name: "1 Ltr". Blank when the bill does not say.
    size: str = ""
    #: How many of that size one unit (a box, usually) holds.
    packs: int | None = None


def _size_in(text: str):
    """``(match, number, unit, packs)`` for the one size in ``text``; None for no size, or for two different ones."""
    for shape, (number, unit, packs) in _SHAPES:
        found = list(shape.finditer(text))
        if len(found) == 1:
            match = found[0]
            return match, f"{float(match[number]):g}", _UNIT_OF[match[unit].lower()], int(match[packs]) if packs else None
        if found:
            return None
    return None


def _plain(text: str) -> str:
    """Brackets, commas and the dots of abbreviations as spaces. A decimal point and initials (M.S.) stay."""
    words = []
    for word in re.sub(r"[()\[\]{},;\"“”]+", " ", str(text or "")).split():
        words.append(word if _INITIALS.match(word) else re.sub(r"(?<!\d)\.|\.(?!\d)", " ", word))
    return " ".join(" ".join(words).split())


def tidy(description: str) -> ItemName:
    """The product's name written the one way, its size, and how many of that size a unit holds."""
    text = _plain(description)
    found = _size_in(text)
    if found is None:
        return ItemName(normalise(text))
    match, number, unit, packs = found
    rest = f"{text[: match.start()]} {text[match.end():]}"
    counted = list(_COUNTED.finditer(rest)) if packs is None else []
    if len(counted) == 1:
        packs = int(counted[0][1] or counted[0][2])
        rest = f"{rest[: counted[0].start()]} {rest[counted[0].end():]}"
    words = [w.strip("-–/") for w in rest.split()]
    words = [w for i, w in enumerate(words) if w and (i == 0 or not all(p.lower() in _PACKING for p in w.split("/")))]
    if not words:
        return ItemName(normalise(text))
    size = f"{number} {unit}"
    packs = packs if packs and packs > 1 else None
    name = " ".join([normalise(" ".join(words)), size, *([f"{packs} Pack"] if packs else [])])
    return ItemName(name, size, packs)


@dataclass(frozen=True)
class Parts:
    """A product's name taken apart: "Namuna Gold Soyabean Ref Oil", "15 Ltr", "Tin Patti Pack A+", and how many a box holds."""

    product: str
    size: str = ""
    packing: str = ""
    packs: int | None = None


#: Words for what a product comes in. Taken off the end of a name that has a size, never down to a single word ("Water Bottle").
_COMES_IN = frozenset(
    "tin tins jar jars pouch pouches bottle bottles can cans box bag bags carton bucket drum sachet pack packet packing patti shrink pet "
    "colour color a+ pp hdpe ldpe bopp".split()
)


def parts(description: str) -> Parts:
    """The product alone, its size, what it comes in, and how many one box holds. The whole name when it says no size."""
    tidied = tidy(description)
    if not tidied.size:
        return Parts(tidied.name)
    tail = " ".join([tidied.size, *([f"{tidied.packs} Pack"] if tidied.packs else [])])
    words = tidied.name.removesuffix(tail).split()
    end = len(words)
    while end > 2 and words[end - 1].lower() in _COMES_IN:
        end -= 1
    # The container first ("Tin Patti Pack"), then a grade ("A+"), which is only an adjective of it.
    packing = sorted(words[end:], key=lambda w: w.lower() == "a+")
    return Parts(" ".join(words[:end]), tidied.size, " ".join(packing), tidied.packs)


def size_of(description: str) -> tuple[str, float] | None:
    """The size in one measure (``("l", 500.0)`` for 500 ml), or None."""
    found = _size_in(_plain(description))
    if found is None:
        return None
    _, number, unit, _ = found
    kind, times = _BASE[unit]
    return kind, float(number) * times


def sizes_differ(a: str, b: str) -> bool:
    """Both names say a size and it is not the same one: 500 ml and 1 Ltr of an oil are two products."""
    left, right = size_of(a), size_of(b)
    return left is not None and right is not None and left != right
