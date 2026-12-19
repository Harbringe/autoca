"""Filling an uploaded invoice from what the books already hold: the client's products, their customers and suppliers,
and the client's own cash sales.

Everything here only fills a form a person confirms. A figure or a name it supplies leaves the reading marked, and nothing is
booked because of it.
"""

from __future__ import annotations

import datetime
import difflib
import re
from collections import Counter

from classify.models import Party, PartyAlias, PartyRole
from core.names import normalise, tokens
from ledger import line_counts
from ledger.invoice_reader import Check
from ledger.item_memory import key_words
from ledger.item_names import size_of, tidy
from ledger.models import BillKind, InvoiceReading, StockItem
from ledger.name_check import sounds_of

#: The most product names sent with a reading, and the most earlier invoices looked through for them.
PRODUCT_LIMIT = 60
EARLIER_READINGS = 30
#: How alike two spellings of a party's name must be (0 to 1), and their first words, to be taken as the same party.
NAME_ALIKE = 0.8
FIRST_WORD_ALIKE = 0.7
LAST_WORD_ALIKE = 0.6


def known_products(client) -> list[str]:
    """Product names the client already deals in: its stock items and their other names, then what it buys most often."""
    from ledger.invoice_intake import fields_of

    names: list[str] = []
    bought: list[str] = []
    for item in StockItem.objects.filter(firm_id=client.firm_id, client=client).order_by("name")[:PRODUCT_LIMIT]:
        names += [item.name, *[str(a) for a in (item.aliases or [])]]
    # A purchase still waiting to be confirmed counts too: its kind is only suggested until the client's GSTIN is on record.
    readings = InvoiceReading.objects.filter(firm_id=client.firm_id, client=client).exclude(kind=BillKind.SALES).order_by("-created_at")
    for reading in readings[:EARLIER_READINGS]:
        fields = fields_of(reading)
        if BillKind.PURCHASE in (reading.kind, fields.get("suggested_kind")):
            bought += [str(i.get("description") or "") for i in fields.get("items", [])]
    often = [name for name, _ in Counter(" ".join(n.split())[:100] for n in bought).most_common()]
    seen: dict[str, str] = {}
    for name in names + often:
        name = " ".join(name.split())[:100]
        if name:
            seen.setdefault(name.lower(), name)
    return list(seen.values())[:PRODUCT_LIMIT]


_UNITS = {
    "l": "l", "ltr": "l", "ltrs": "l", "litre": "l", "litres": "l", "liter": "l", "kg": "kg", "kgs": "kg", "ml": "ml", "gm": "g", "g": "g",
    "लिटर": "l", "लीटर": "l", "ली": "l", "किलो": "kg", "मिली": "ml", "ग्रॅम": "g", "ग्राम": "g",
}
_UNIT = "|".join(sorted(_UNITS, key=len, reverse=True))
#: A pack size written either way round: "15 litre", or "litre 1" as a handwritten line has it.
_INDIC = re.compile(r"[\u0900-\u0dff]")
_DIGITS = str.maketrans("०१२३४५६७८९", "0123456789")
_PACK = re.compile(rf"(?<![\w.])(?:(\d+(?:\.\d+)?)\s*({_UNIT})(?![a-zऀ-ॿ])|(?<![a-zऀ-ॿ])({_UNIT})\s+(\d+(?:\.\d+)?)(?!\s*[x×\d]*[a-z0-9]*\s*(?:{_UNIT})))", re.I)


def pack_of(text: str) -> tuple[float, str] | None:
    """The pack size a description names, as (number, unit), or None."""
    match = _PACK.search(str(text or "").translate(_DIGITS))
    if not match:
        return None
    number, unit = (match[1], match[2]) if match[1] else (match[4], match[3])
    return float(number), _UNITS[unit.lower()]


#: A pack size with no unit, told by the count after it: "1 x 25 box".
_BARE_PACK = re.compile(r"(?<![\w.])(\d+(?:\.\d+)?)\s*[x×]\s*\d+")


def use_known_names(items: list[dict], products: list[str]) -> bool:
    """Give each handwritten line the client's own name for the product: the same brand word and the same pack size.

    ``products`` comes most bought first, so of two that fit, the usual one is taken. A line with no pack size, or that fits
    nothing, keeps what was read. What was read is kept beside it.

    The model is given the products, and may answer with one of them that is not what the page says. The size the line itself has
    (``as_written``) is the test: a product of another size is never kept. Returns whether one was changed for that, or could not be.
    """
    wrong = False
    for item in items:
        read, written = item.get("description", ""), item.get("as_written", "")
        seen, bare = pack_of(written), _BARE_PACK.search(written.translate(_DIGITS))
        size = pack_of(read)
        # "1 x 25 box" says the size without its unit, which is enough to see that a 15 litre tin is not it.
        clash = size is not None and (seen != size if seen else bare is not None and float(bare[1]) != size[0])
        if read in products and not clash:
            if written:
                item["read_description"] = written
            continue
        pack = seen or (None if clash else pack_of(item.get("pack_size", "")) or size)
        bare = bare or _BARE_PACK.search(read)
        # A name left in its own script has no English words to compare; the same words are said the same.
        said = key_words if key_words(read) and not _INDIC.search(read) else (lambda name: set(sounds_of(name)))
        words = said(read)
        sized = [(p, pack_of(p)) for p in products if words & said(p)]
        fits = [p for p, size in sized if size and (pack or bare) and (size == pack if pack else size[0] == float(bare[1]))]
        # Without a unit, "1" must mean one thing: not both a litre pack and a kilo pack.
        if fits and (pack or len({pack_of(p) for p in fits}) == 1):
            best = max(fits, key=lambda p: len(words & said(p)))
            item.update(read_description=written or read, description=best)
        elif clash:
            item.update(read_description=read, description=written)
        if clash:
            wrong = True
            item["unit"] = item["unit"] if item.get("unit", "").casefold() in written.casefold() else ""
            if item.get("pack_size") and pack_of(item["pack_size"]) != seen:
                item["pack_size"] = ""
    return wrong


def alike_products(written: str, chosen: str, products) -> list[str]:
    """The products a handwritten line fits as well as the one chosen for it, that one first; just that one when the line tells them apart.

    "Gold 1 litre x 25 box" fits the groundnut oil and the soyabean oil of that brand and size alike. ``products`` are the names as the
    client's list has them.
    """
    said, size = set(sounds_of(written)), size_of(chosen)
    if not said or size is None:
        return [chosen]
    heard = set(sounds_of(tidy(chosen).name))
    score = len(said & heard)
    out, seen = [chosen], {frozenset(heard)}
    for product in products:
        words = frozenset(sounds_of(tidy(product).name))
        if words not in seen and size_of(product) == size and score and len(said & words) >= score:
            seen.add(words)
            out.append(product)
    return out


def as_listed(name: str, products) -> str:
    """The client's own spelling of a product the reader spelled a little differently ("Soybean" for "Soyabean"), or the name as it is.

    The same words by sound, nearly the same letters, the same size and the same number to a box.
    """
    said = tidy(name)
    heard = sounds_of(said.name)
    for product in products:
        known = tidy(product)
        if (known.size, known.packs) != (said.size, said.packs) or sounds_of(known.name) != heard:
            continue
        if difflib.SequenceMatcher(None, known.name.lower(), said.name.lower()).ratio() >= 0.9:
            return product
    return name


#: How many days from a bill's date a purchase may be for its price to say which product was sold. Oil moves more than that in a season.
PRICE_DAYS = 31


def known_lines(client, around: datetime.date | None = None) -> dict[str, dict]:
    """What the client has bought before, by tidy name: the price of one piece and how many a box holds, from the newest bill of each.

    With ``around``, only from bills dated within ``PRICE_DAYS`` of it: an old price can be another product's price today.
    """
    from ledger.invoice_intake import fields_of

    readings = InvoiceReading.objects.filter(firm_id=client.firm_id, client=client).exclude(kind=BillKind.SALES).order_by("-created_at")
    batches = []
    for reading in readings[:EARLIER_READINGS]:
        fields = fields_of(reading)
        if around is not None and not _within(fields.get("invoice_date"), around):
            continue
        if BillKind.PURCHASE in (reading.kind, fields.get("suggested_kind")):
            batches.append(fields.get("items", []))
    return line_counts.bought(batches)


def _within(date, around: datetime.date) -> bool:
    try:
        return abs((datetime.date.fromisoformat(str(date or "")) - around).days) <= PRICE_DAYS
    except ValueError:
        return False


def rates_from_amounts(items: list[dict]) -> None:
    """A line with a count and an amount but no rate written gets the rate the two make."""
    for item in items:
        try:
            count = float(item.get("quantity") or 0)
        except ValueError:
            continue
        if count > 0 and item.get("amount_paise") and item.get("rate_paise") is None:
            item["rate_paise"] = round(item["amount_paise"] / count)


def deals_in(items: list[dict], products: list[str]) -> bool:
    """Whether some line names a product the client deals in: two identifying words shared, or said the same when it is left in its own script."""
    known = [key_words(p) for p in products]
    if any(len(key_words(i.get("description", "")) & words) >= 2 for i in items for words in known):
        return True
    own_script = [i["description"] for i in items if _INDIC.search(i.get("description") or "")]
    heard = [set(sounds_of(" ".join(words))) for words in known] if own_script else []
    return any(len(set(sounds_of(name)) & words) >= 2 for name in own_script for words in heard)


def _plain(name: str) -> str:
    return " ".join(re.findall(r"[a-z0-9ऀ-ॿ]+", str(name or "").lower()))


def match_party(client, kind: str, *names: str, readings=(), gstin: str = "") -> tuple[Party | None, str]:
    """The client's party these spellings name, and how it was told, surest first:

    * ``exact``: its name, or a spelling a person confirmed;
    * ``sound``: every word is said the same, in either script (Najeer, Nazir, नजीर), and no second party is;
    * ``reading``: not the name as read, but one of the other ways the handwriting could be read (``readings``) is a party here;
    * ``alike``: at least two words, a close whole name, a close first word, and no second party as close; or the one party
      whose whole name is how this one begins ("Vimal Kirana" for "Vimal Kirana Pune": the shop, filed without its village).

    A one-word name is only ever matched exactly. With a ``gstin`` read, a party known by another GSTIN is never the one.
    """
    roles = [PartyRole.CUSTOMER if kind == BillKind.SALES else PartyRole.VENDOR, PartyRole.BOTH]
    wanted = [w for w in (_plain(n) for n in names) if w]
    others = [w for w in (_plain(n) for n in readings) if w]
    if not wanted and not others:
        return None, ""
    parties = {p.pk: p for p in Party.objects.filter(firm_id=client.firm_id, client=client, role__in=roles, is_active=True)}
    if gstin:
        parties = {pk: p for pk, p in parties.items() if not p.gstin_hash}
    spellings = [(_plain(p.canonical_name), p) for p in parties.values()]
    spellings += [
        (_plain(a.alias_display), parties[a.party_id])
        for a in PartyAlias.objects.filter(firm_id=client.firm_id, client=client)
        if a.party_id in parties
    ]
    said = [(sounds_of(spelled), p) for spelled, p in spellings]

    def only(found) -> Party | None:
        one = {p.pk: p for p in found}
        return next(iter(one.values())) if len(one) == 1 else None

    def by_sound(tried: list[str]) -> Party | None:
        heard = {s for s in map(sounds_of, tried) if len(s) >= 2}
        if (party := only(p for s, p in said if s in heard)) is not None:
            return party
        # The same name with its words parted elsewhere: "Shiv Shankar" and "Shivshankar".
        run = {"".join(s) for s in heard}
        return only(p for s, p in said if len(s) >= 2 and len("".join(s)) >= 6 and "".join(s) in run)

    if (party := only(p for spelled, p in spellings if spelled in wanted)) is not None:
        return party, "exact"
    if (party := by_sound(wanted)) is not None:
        return party, "sound"
    if (party := only(p for spelled, p in spellings if spelled in others) or by_sound(others)) is not None:
        return party, "reading"
    scores: dict = {}
    for spelled, party in spellings:
        for name in wanted:
            left, right = name.split(), spelled.split()
            if len(left) < 2 or len(right) < 2:
                continue
            if difflib.SequenceMatcher(None, left[0], right[0]).ratio() < FIRST_WORD_ALIKE:
                continue
            # A shop and its village: two shops of one name in different villages are different customers.
            if min(len(left), len(right)) > 2 and difflib.SequenceMatcher(None, left[-1], right[-1]).ratio() < LAST_WORD_ALIKE:
                continue
            score = difflib.SequenceMatcher(None, name, spelled).ratio()
            if score >= NAME_ALIKE:
                scores[party.pk] = max(score, scores.get(party.pk, 0))
    if not scores:
        heard = [s for s in map(sounds_of, wanted) if len(s) > 2]
        begun = [(s, p) for s, p in said if any(len(s) >= 2 and h[: len(s)] == s for h in heard)]
        # Another branch of the same shop on file means the village decides, and this one's is not there.
        branches = {p.pk for s, p in said if any(s[: len(b)] == b for b, _ in begun)}
        party = only(p for _, p in begun)
        return (party, "alike") if party is not None and len(branches) == 1 else (None, "")
    best = max(scores, key=scores.get)
    if any(scores[best] - score < 0.03 for pk, score in scores.items() if pk != best):
        return None, ""
    return parties[best], "alike"


def is_own_cash_sale(client, parsed, products: list[str], own_gstins: set[str]) -> bool:
    """A handwritten bill from the client's own bill book: one name, written by hand under the date, for goods it deals in.

    Not when the page carries somebody else's GSTIN, has the name printed as the pad's own heading, names
    a party the client buys from, or names both sides.
    """
    name = parsed.buyer_name or parsed.supplier_name
    if not name or (parsed.buyer_name and parsed.supplier_name) or parsed.as_read.get("head_printed") is not False:
        return False
    if any(g not in own_gstins for g in parsed.gstins):
        return False
    if tokens(name) and tokens(name) <= tokens(client.name):
        return False
    if match_party(client, BillKind.PURCHASE, name)[0] is not None:
        return False
    return deals_in(parsed.items, products) or match_party(client, BillKind.SALES, name)[0] is not None


def take_as_own_sale(parsed) -> None:
    """Seat the name on the bill as the customer, and drop the checks a bill to an unregistered shop never meets."""
    if not parsed.buyer_name:
        parsed.buyer_name, parsed.supplier_name = parsed.supplier_name, ""
        parsed.buyer_address, parsed.supplier_address = parsed.supplier_address or parsed.buyer_address, ""
        original = parsed.details.pop("supplier_name_original", "")
        if original:
            parsed.details["buyer_name_original"] = original
        parsed.unsure = ["buyer_name" if k == "supplier_name" else k for k in parsed.unsure]
    parsed.client_role = "seller"
    parsed.checks = [c for c in parsed.checks if c.name != "gstin"]


def year_for(parsed, today: datetime.date | None = None) -> None:
    """A bill from the client's own book dated years ago is this year's: the day and month are kept, and it is said."""
    today = today or datetime.date.today()
    written = parsed.invoice_date
    if written is None or (today - written).days <= 400:
        return
    for year in (today.year, today.year - 1):
        try:
            meant = written.replace(year=year)
        except ValueError:
            continue
        if meant <= today:
            parsed.invoice_date = meant
            parsed.details["date_note"] = f"The date is written as {written:%d-%m-%Y}; read as {meant:%d-%m-%Y}."
            parsed.unsure.append("invoice_date")
            parsed.checks = [c for c in parsed.checks if c.name != "invoice_date"]
            parsed.checks.append(Check("invoice_date", False, parsed.details["date_note"]))
            return


def number_for(parsed) -> None:
    """A sale written with no bill number gets one from its date and customer, marked to check, so it can be saved."""
    if parsed.invoice_no or parsed.invoice_date is None:
        return
    words = re.findall(r"[A-Za-z]+", normalise(parsed.buyer_name))
    parsed.invoice_no = f"CS-{parsed.invoice_date:%d%m%y}-{words[0].upper() if words else 'CASH'}"[:64]
    parsed.details["number_note"] = "No bill number is written, so one was made from the date and the name."
    parsed.unsure.append("invoice_no")
    parsed.checks = [c for c in parsed.checks if c.name != "invoice_no"]


def number_taken(client, parsed) -> None:
    """Two customers' bills with one number (the page number of a bill book that starts again) are told apart by the customer's name.

    The same customer with the same number and total is the same bill uploaded again, so its number is left as it is and refused
    as a duplicate when it is booked.
    """
    from ledger.invoice_intake import fields_of

    if not parsed.invoice_no or not parsed.buyer_name:
        return
    sales = InvoiceReading.objects.filter(firm_id=client.firm_id, client=client).exclude(kind=BillKind.PURCHASE).exclude(status="DISCARDED")
    for earlier in sales.order_by("-created_at")[:200]:
        fields = fields_of(earlier)
        if str(fields.get("invoice_no") or "") != parsed.invoice_no or BillKind.SALES not in (earlier.kind, fields.get("suggested_kind")):
            continue
        if fields.get("total_paise") == parsed.total_paise or sounds_of(fields.get("buyer_name", "")) == sounds_of(parsed.buyer_name):
            continue
        words = re.findall(r"[A-Za-z]+", normalise(parsed.buyer_name))
        if words:
            written, parsed.invoice_no = parsed.invoice_no, f"{parsed.invoice_no}-{words[0].upper()}"[:64]
            parsed.details["number_note"] = f"Bill number {written} is also on another customer's bill, so the name was added to it."
            parsed.unsure.append("invoice_no")
        return


def known_gstins(client, parsed, own: set[str]) -> None:
    """A GSTIN that fails its check, but is the client's own with a letter or two misread or dropped, is the client's own."""
    for side in ("buyer_gstin", "supplier_gstin"):
        misread = next((str(r["value"]) for r in parsed.rejected if r.get("field") == side), "")
        if getattr(parsed, side) or len(misread) < 12:
            continue
        close = [g for g in own if difflib.SequenceMatcher(None, misread, g).ratio() >= 0.93 and misread[:2] == g[:2]]
        if len(close) == 1:
            setattr(parsed, side, close[0])
            parsed.gstins = list(dict.fromkeys([*parsed.gstins, close[0]]))
            parsed.rejected = [r for r in parsed.rejected if r.get("field") != side]
            parsed.details["gstin_note"] = f"The client's GSTIN was read as {misread}; its own is used."
            parsed.checks = [Check("gstin", True) if c.name == "gstin" else c for c in parsed.checks]
