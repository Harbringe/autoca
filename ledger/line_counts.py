"""How much a bill's line is, told apart: the count, what it is a count of, how many pieces one box holds, and the size of a piece.

``NAMUNA GOLD SOYABEAN REF.OIL 1 LTR PP (12 PACK)``, 125 boxes, 1,500 nos is one product (Namuna Gold Soyabean Ref Oil), of one size (1 Ltr),
in pouches, 12 to a box. A purchase is often counted in pieces and the sale of the same goods in boxes, so stock is only right when
both are turned to one unit (``pieces_or_boxes``).

Text and arithmetic only. What the page says wins; a number is worked out only where the page leaves it blank.
"""

from __future__ import annotations

import re
from decimal import Decimal

from ledger.item_names import parts, tidy

#: What a count can be of, by how the page may write it. A box holds pieces; a tin or a jar is one piece itself.
_WORDS = {
    "box": "box boxes bx ctn ctns carton cartons case cases peti petis बॉक्स बाॅक्स बोक्स बॉक्सेस पेटी पेट्या खोका खोके कार्टन",
    "tin": "tin tins टिन टीन टीना",
    "jar": "jar jars जार बरणी बरण्या",
    "dabba": "dabba dabbe daba dabe डबा डबे डब्बा डब्बे",
    "bag": "bag bags katta katte बॅग बॅगा बैग पोते पोती गोणी कट्टा कट्टे",
    "nos": "nos no's no’s no pcs pc piece pieces नग",
}
_UNIT_OF = {word: unit for unit, words in _WORDS.items() for word in words.split()}
_ANY = "|".join(sorted((re.escape(w) for w in _UNIT_OF), key=len, reverse=True))
_DIGITS = str.maketrans("०१२३४५६७८९", "0123456789")
#: "1 x 25 box" at the end of a line written by hand: 25 is the count, and box is what is counted.
_TAIL = re.compile(rf"[x×*]\s*(\d+(?:\.\d+)?)\s*({_ANY})\s*\.?\s*$", re.I)
BOX, PIECE = "box", "nos"


def unit_of(text: str) -> str:
    """The unit a word means ("NO'S" and "Pcs" are ``nos``), or blank for one not known here. Of "CTN/TIN" it is the piece, the tin."""
    said = [_UNIT_OF.get(word.strip(" ."), "") for word in str(text or "").casefold().split("/")]
    return next((u for u in reversed(said) if u and u != BOX), next((u for u in said if u), ""))


def _number(text) -> Decimal | None:
    match = re.search(r"\d[\d,]*(?:\.\d+)?", str(text or ""))
    return Decimal(match[0].replace(",", "")) if match else None


def written_count(text: str) -> tuple[str, str] | None:
    """``(count, unit)`` from a line that ends "x 25 box", or None."""
    match = _TAIL.search(str(text or "").translate(_DIGITS))
    return (f"{Decimal(match[1]):f}", _UNIT_OF[match[2].casefold()]) if match else None


def count_as_written(items: list[dict]) -> bool:
    """Take each line's count and unit from its own words, where they end in one. Returns whether a count read differently was changed."""
    changed = False
    for item in items:
        said = written_count(item.get("as_written", ""))
        if said is None:
            continue
        count, unit = said
        read = _number(item.get("quantity"))
        if read is not None and read != Decimal(count):
            changed = True
        if read != Decimal(count):
            item["quantity"], item["rate_paise"] = count, None  # the rate was for the other count
        item["unit"] = unit
        # The count is not part of the product's name.
        item["description"] = _TAIL.sub("", item.get("description", "")).strip() or item.get("description", "")
    return changed


def _whole(value: Decimal) -> str:
    return f"{value.normalize():f}"


def bought(batches: list[list[dict]]) -> dict[str, dict]:
    """``{tidy name: {"piece_paise", "per_box"}}`` from the lines of earlier purchases, newest first."""
    out: dict[str, dict] = {}
    for lines in batches:
        for raw in lines:
            line = dict(raw)
            settle(line)
            count, amount = _number(line.get("quantity")), line.get("amount_paise")
            per_box = int(line["per_box"]) if line["per_box"] else None
            if not count or not amount or line.get("unit") not in (PIECE, BOX, "tin", "jar"):
                continue
            pieces = count * per_box if line["unit"] == BOX and per_box else count
            known = out.setdefault(tidy(line.get("description", "")).name, {"piece_paise": int(amount / pieces), "per_box": per_box})
            known["per_box"] = known["per_box"] or per_box
    return out


def unit_by_price(item: dict, known: dict | None) -> None:
    """``डबा`` can be a box or the tin itself, and a hurried ``बॉक्स`` looks like it. What one of them costs says which: near the price of
    one piece, or near that of a boxful. Left alone when the price fits neither."""
    count, amount = _number(item.get("quantity")), item.get("amount_paise")
    unit = unit_of(item.get("unit", ""))
    container = unit_of(parts(item.get("description", "")).packing.split(" ")[0])
    if unit not in ("dabba", "tin", "jar") or not known or not count or not amount or not known["piece_paise"]:
        return
    times = float(amount / count) / known["piece_paise"]
    if 0.7 <= times <= 1.4:
        item["unit"] = container or PIECE
    elif known["per_box"] and 0.7 <= times / known["per_box"] <= 1.4:
        item["unit"] = BOX


#: How far a sale's price may be from what the goods cost before its size is doubted, and how near another size must be to be named.
PRICE_OFF, PRICE_NEAR = 0.08, 0.05


#: How far a price must be from every other product's, while within PRICE_NEAR of one, to say by itself which product a line is.
PRICE_APART = 0.10


def price_off(item: dict, known: dict | None) -> float | None:
    """How far one of the line's goods is from what the client pays for a piece or a boxful of ``known``; None when either price is not known."""
    count, amount = _number(item.get("quantity")), item.get("amount_paise")
    if not count or not amount or not known or not known["piece_paise"]:
        return None
    each = float(amount / count)
    return min(abs(each / price - 1) for price in (known["piece_paise"], known["piece_paise"] * (known["per_box"] or 1)))


def which_product(item: dict, fits: dict[str, dict | None]) -> str:
    """The one of several products a line fits equally well that its price points to, or blank when the price does not settle it.

    ``fits`` is each product with what it was last bought for. Every one must have a price: a product never bought could be it.
    """
    off = {name: price_off(item, known) for name, known in fits.items()}
    if any(distance is None for distance in off.values()):
        return ""
    near = min(off, key=lambda name: off[name])
    others = [distance for name, distance in off.items() if name != near]
    return near if off[near] <= PRICE_NEAR and all(distance >= PRICE_APART for distance in others) else ""


def size_by_price(item: dict, before: dict[str, dict]) -> str:
    """A handwritten ``4 kg`` can be read as ``15 kg``, and the bill still adds up. What one costs says otherwise: too far from what the
    client pays for the size read, and close to what it pays for another size of the same product. Said in words; the size is not changed."""
    count, amount, name = _number(item.get("quantity")), item.get("amount_paise"), tidy(item.get("description", "")).name
    if not count or not amount or not name:
        return ""
    each, said = float(amount / count), parts(name)

    def off(known: dict) -> tuple[float, int | None]:
        """How far one is from the price of a piece or of a boxful, whichever is nearer, and the pieces in that box."""
        ways = [(known["piece_paise"], None)] + ([(known["piece_paise"] * known["per_box"], known["per_box"])] if known["per_box"] else [])
        return min((abs(each / price - 1), packs) for price, packs in ways if price) if known["piece_paise"] else (9.0, None)

    if name not in before or off(before[name])[0] <= PRICE_OFF:
        return ""
    others = []
    for other, known in before.items():
        its = parts(other)
        if its.product == said.product and its.size and its.size != said.size:
            distance, packs = off(known)
            others.append((distance, its.size, packs))
    if not others or min(others, key=lambda o: o[0])[0] > PRICE_NEAR:
        return ""
    _, size, packs = min(others, key=lambda o: o[0])
    boxful = f", {packs} to a box" if packs else ""
    return f"{said.product}: the size was read as {said.size}, but the price fits {size}{boxful}. Check the size on the bill."


def settle(item: dict, packs: int | None = None) -> str:
    """Put the size, the packing, the pieces to a box and the counts of one line in their own places. ``packs`` is what the client's
    product list says a box of it holds. Returns what does not agree, in words, or blank.
    """
    said = parts(item.get("description", ""))
    # "4 kg x 10 डबा": the ten are how many were sold, not how many a box holds.
    printed = parts(_TAIL.sub("", str(item.get("read_description") or "").translate(_DIGITS)))
    size, packing = said.size or printed.size, said.packing or printed.packing
    if size:
        item["pack_size"] = size
    elif re.fullmatch(r"[\d\sx×*]*", str(item.get("pack_size") or "").lower()):
        item["pack_size"] = ""  # "1", or "1X1": a size without its unit says nothing
    item["packing"] = packing
    unit = unit_of(item.get("unit", ""))
    if unit:
        item["unit"] = unit

    count, boxes, pieces = _number(item.get("quantity")), _number(item.get("boxes")), _number(item.get("pieces"))
    if unit == PIECE and pieces is None and boxes:
        pieces = count
    # What is printed as "x 10" and is also the count is the count.
    per_box = said.packs or packs or (printed.packs if printed.packs != count else None)
    if per_box is None and boxes and pieces and pieces > boxes and pieces % boxes == 0:
        per_box = int(pieces / boxes)
    item["per_box"] = str(per_box) if per_box and per_box > 1 else ""
    if unit == BOX and count:
        boxes = count
        if per_box:
            pieces = count * per_box
    item["boxes"] = _whole(boxes) if boxes else ""
    # A tin in a box of its own is one count, not two.
    item["pieces"] = _whole(pieces) if pieces and pieces != boxes else ""
    if per_box and per_box > 1 and boxes and pieces and boxes * per_box != pieces:
        return f"{_whole(boxes)} boxes of {per_box} make {_whole(boxes * per_box)}, and the line says {_whole(pieces)}."
    return ""


def one_stray_unit(items: list[dict]) -> None:
    """A table counts every line in one column. A line that says another unit was taken from a column beside it.

    Only for "bags" on goods that come in a tin or a jar, or are measured by the litre, and for a "box" of one among lines counted by
    the piece (it is the same count): a mixed bill is left as it is.
    """
    for item in items:
        if item.get("unit") == BOX and not item.get("per_box") and any(i.get("unit") == PIECE for i in items):
            item["unit"] = PIECE
    said = [i.get("unit", "") for i in items]
    for item in items:
        others = {u for u in said if u != item.get("unit")}
        odd = said.count(item.get("unit", "")) == 1 and len(said) > 2 and len(others) == 1
        if odd and item.get("unit") == "bag" and (item.get("packing") or "Ltr" in item.get("pack_size", "")):
            item["unit"] = others.pop()


def pieces_or_boxes(quantity: Decimal, unit: str, wanted: str, per_box: int | None) -> Decimal | None:
    """``quantity`` counted in ``wanted`` in place of ``unit``, when one is boxes and the other pieces; None when it cannot be."""
    have, want = unit_of(unit), unit_of(wanted)
    if not per_box or per_box < 2 or {have, want} != {BOX, PIECE}:
        return None
    return quantity * per_box if have == BOX else (quantity / per_box).quantize(Decimal("0.001"))
