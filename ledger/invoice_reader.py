"""Reading a GST invoice from its text layer, and proving what was read.

A reading is a *draft*: what the file appears to say, plus the checks that say how far to trust it. A person confirms every
one before anything is booked. Nothing here calls a model, so nothing leaves the server; a scan (no text layer) is refused
rather than guessed at.

The proof is arithmetic that a correct invoice must satisfy whatever its layout:

* taxable value + CGST + SGST + IGST + cess + round-off equals the invoice total, to the paise;
* tax is either IGST or CGST with an equal SGST, never both;
* every GSTIN used passes its check character;
* the invoice has a number and a plausible date.

Where a page prints a tax line more than once (a HSN summary under the totals) the candidate readings are tried and the one
that proves is kept, so a layout quirk cannot make a good invoice look wrong or a wrong reading look right: if nothing
proves, the first reading is returned with the failing check named and a person fixes it.
"""

from __future__ import annotations

import datetime
import itertools
import re
import unicodedata
from dataclasses import dataclass, field

from core.identifiers import is_valid_gstin
from core.money import MoneyError, to_paise
from ledger.name_check import spelling_differs

EARLIEST_INVOICE_DATE = datetime.date(2017, 7, 1)  # GST began


@dataclass(frozen=True)
class Check:
    name: str
    ok: bool
    detail: str = ""


@dataclass
class Reading:
    supplier_name: str = ""
    #: Who is billed; read from a scan, where the page says which is which. Blank from a text read.
    buyer_name: str = ""
    gstins: list[str] = field(default_factory=list)
    #: Who issued it and who is billed, when the page says which GSTIN is which; blank when only one is printed.
    supplier_gstin: str = ""
    buyer_gstin: str = ""
    #: Other ways a handwritten name could be read (``ledger.bill_names``), to look for among the client's parties.
    name_readings: list[str] = field(default_factory=list)
    #: Fields the reader said it could not read clearly (a scan only), for a person to check against the page.
    unsure: list[str] = field(default_factory=list)
    invoice_no: str = ""
    invoice_date: datetime.date | None = None
    taxable_paise: int | None = None
    cgst_paise: int = 0
    sgst_paise: int = 0
    igst_paise: int = 0
    cess_paise: int = 0
    round_off_paise: int = 0
    total_paise: int | None = None
    #: What else a scan or photo says, for the rest of the form. Every one is optional and none is ever trusted for the books'
    #: arithmetic: they fill fields a person then confirms.
    due_date: datetime.date | None = None
    supplier_address: str = ""
    supplier_pan: str = ""
    buyer_address: str = ""
    place_of_supply: str = ""
    #: ``cash``, ``card``, ``upi``, ``bank_transfer``, ``cheque`` or ``credit``; blank when the page does not say.
    payment_mode: str = ""
    payment_terms: str = ""
    currency: str = ""
    #: A few words for what the invoice is for ("Food and beverages", "Office rent"), to suggest a ledger.
    expense_hint: str = ""
    #: The invoice's lines: description, HSN/SAC, quantity, unit, rate and amount (paise), GST rate (percent), and the line's
    #: discount and tax amounts when printed.
    items: list[dict] = field(default_factory=list)
    #: Charges outside the taxable value that make up the total: tax collected at source, freight and other charges. They
    #: join the arithmetic proof; a text read leaves them at zero.
    tcs_paise: int = 0
    other_charges_paise: int = 0
    #: The invoice's total discount, for the form; not part of the proof (the taxable value is already net of it).
    discount_paise: int | None = None
    #: Everything else a scan states that has no field of its own: document type, IRN, e-way bill, PO number, bank details, ...
    details: dict[str, str] = field(default_factory=dict)
    #: Values the model gave that failed their check and were therefore left out of the fields above, so they are not lost:
    #: ``{"field", "value", "why"}`` each. A person sees them beside the empty field.
    rejected: list[dict] = field(default_factory=list)
    #: The model's reply as it came (bounded), kept with the reading so a wrong field can be traced to what was said.
    as_read: dict = field(default_factory=dict)
    #: Which side of the invoice the client is, as the model judged from the names: ``seller``, ``buyer`` or blank.
    client_role: str = ""
    #: What the page writes before the buyer's name ("To", "M/s"); blank when nothing, None when the reader did not say.
    buyer_label: str | None = None
    checks: list[Check] = field(default_factory=list)

    @property
    def proved(self) -> bool:
        return bool(self.checks) and all(c.ok for c in self.checks)

    @property
    def failed(self) -> list[Check]:
        return [c for c in self.checks if not c.ok]


_GSTIN = re.compile(r"\b\d{2}[A-Z]{5}\d{4}[A-Z][1-9A-Z]Z[0-9A-Z]\b")
_NUMBER = re.compile(r"(?<![\w.])\(?-?\s?\d[\d,]*(?:\.\d{1,2})?\)?(?![\w])")
_MONTHS = {m: i for i, m in enumerate(["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"], 1)}
_DATE_NUM = re.compile(r"\b(\d{1,2})[-/.](\d{1,2})[-/.](\d{2,4})\b")
_DATE_TXT = re.compile(r"\b(\d{1,2})[-\s/]([A-Za-z]{3})[a-z]*[-\s/,.]*(\d{2,4})\b")
_INVOICE_NO = re.compile(
    r"(?:tax\s+invoice|invoice|inv|bill)\s*(?:no|number|num|#)\b\.?\s*[:\-#]?\s*([A-Za-z0-9][A-Za-z0-9/\-_.]{0,31})", re.I
)
_DATE_LABEL = re.compile(r"(?:invoice\s+date|date\s+of\s+invoice|inv\.?\s+date|bill\s+date|dated|date)\b[^0-9A-Za-z]{0,6}(.{0,24})", re.I)

_LABELS = {
    "taxable": re.compile(r"taxable\s+(?:value|amount|amt)|total\s+before\s+tax|assessable\s+value|sub\s*-?\s*total|net\s+amount", re.I),
    "cgst": re.compile(r"\bcgst\b", re.I),
    "sgst": re.compile(r"\b(?:sgst|utgst)\b", re.I),
    "igst": re.compile(r"\bigst\b", re.I),
    "cess": re.compile(r"\bcess\b", re.I),
    "round_off": re.compile(r"round(?:ing)?\s*-?\s*off|rounded\s+off", re.I),
    "total": re.compile(
        r"grand\s+total|total\s+invoice\s+value|invoice\s+(?:value|total|amount)|total\s+amount|amount\s+payable|net\s+payable|\btotal\b", re.I
    ),
}
_NOT_A_NAME = re.compile(r"invoice|original|duplicate|triplicate|gstin|page|\bcopy\b|e-?way|irn|ack\b|bill\s+of\s+supply|^[\d\W]+$", re.I)


def read_invoice(text: str, *, today: datetime.date | None = None) -> Reading:
    """Read ``text`` (the invoice's text layer) into a draft and the checks that prove or fault it."""
    today = today or datetime.date.today()
    lines = [" ".join(line.split()) for line in text.splitlines()]
    lines = [line for line in lines if line]
    reading = Reading()
    reading.supplier_name = _supplier_name(lines)
    reading.gstins = _gstins(text)
    if len(reading.gstins) >= 2:
        # Suppliers print their own GSTIN first and the buyer's after it.
        reading.supplier_gstin, reading.buyer_gstin = reading.gstins[0], reading.gstins[1]
    reading.invoice_no = _invoice_no(text)
    reading.invoice_date = _invoice_date(lines)

    candidates = {name: _amounts_on(lines, pattern, name) for name, pattern in _LABELS.items()}
    _choose_amounts(reading, candidates)
    reading.checks = _checks(reading, today)
    return reading


def _money_value(value) -> int | None:
    """An amount a model copied, as paise; None when it is not one."""
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, int | float):
        # A JSON number, as asked: through its shortest text, so 1178.58 stays 1178.58 and 0.4 stays 0.4.
        return _paise(repr(float(value)) if isinstance(value, float) else str(value))
    raw = re.sub(r"(?i)₹|\brs\.?|\binr\b", "", _ascii_digits(str(value))).strip()
    # A handwritten bill closes whole rupees with "/-" or "=" and puts "=" between rupees and paise: 1047=62 is 1047.62. Read
    # as plain digits, "41,905=76" would become 41 lakh, and "/-" would read as a minus.
    # Done with plain string steps rather than one regex: a pattern with spaces on both sides of a repeated "=" can backtrack
    # without end on a long run of " =" (the model's reply is not trusted input). No amount is longer than 64 characters, so a
    # longer string is not an amount, and is not read at all rather than read in part.
    if len(raw) > 64:
        return None
    while raw.endswith("/-") or raw[-1:] == "=" or raw[-1:].isspace():
        raw = raw[:-2] if raw.endswith("/-") else raw[:-1]
    raw = re.sub(r"(?<=\d)\s*=\s*(?=\d{1,2}$)", ".", raw)
    if "=" in raw:
        return None
    return _paise(raw) if raw else None


def _ascii_digits(text: str) -> str:
    """Digits of any script (Devanagari १२३, Gujarati ૧૨૩, ...) as 0-9; everything else as it was."""
    return "".join(str(unicodedata.decimal(ch)) if ch.isdecimal() and not "0" <= ch <= "9" else ch for ch in text)


def reading_from_fields(fields: dict, *, today: datetime.date | None = None) -> Reading:
    """A draft from fields a vision model copied off a scan, put through the very same proof as a text read.

    Nothing the model says is trusted: every amount goes through ``to_paise`` as printed, every GSTIN through its check
    character, and the arithmetic must tie. Whatever is missing or malformed is left empty, and the checks name it.
    """
    today = today or datetime.date.today()

    def money(key: str) -> int | None:
        return _money_value(fields.get(key))

    reading = Reading(
        supplier_name=" ".join(str(fields.get("supplier_name") or "").split())[:120],
        buyer_name=" ".join(str(fields.get("buyer_name") or "").split())[:120],
    )

    rejected: list[dict] = []

    def reject(key: str, value, why: str) -> None:
        rejected.append({"field": key, "value": str(value)[:120], "why": why})

    def valid(key: str) -> str:
        candidate = re.sub(r"\s+", "", str(fields.get(key) or "")).upper()
        if candidate and not is_valid_gstin(candidate):
            reject(key, candidate, "is not a valid GSTIN (its check character fails)")
        return candidate if is_valid_gstin(candidate) else ""

    supplier, buyer = valid("supplier_gstin"), valid("buyer_gstin")
    reading.gstins = [g for g in dict.fromkeys((supplier, buyer)) if g]
    reading.supplier_gstin, reading.buyer_gstin = supplier, buyer
    reading.invoice_no = str(fields.get("invoice_no") or "").strip().strip(".-/_")[:64]
    printed_date = str(fields.get("invoice_date") or "").strip()
    try:
        reading.invoice_date = datetime.date.fromisoformat(printed_date)
    except ValueError:
        reading.invoice_date = _parse_date(printed_date)
    if printed_date and reading.invoice_date is None:
        reject("invoice_date", printed_date, "is not a date that could be understood")
    doubtful = fields.get("unsure")
    reading.unsure = [str(k) for k in doubtful if isinstance(k, str)][:12] if isinstance(doubtful, list) else []
    reading.taxable_paise = money("taxable")
    reading.total_paise = money("total")
    reading.cgst_paise = money("cgst") or 0
    reading.sgst_paise = money("sgst") or 0
    reading.igst_paise = money("igst") or 0
    reading.cess_paise = money("cess") or 0
    reading.round_off_paise = money("round_off") or 0

    def text(key: str, limit: int) -> str:
        return " ".join(str(fields.get(key) or "").split())[:limit]

    due = str(fields.get("due_date") or "").strip()
    try:
        reading.due_date = datetime.date.fromisoformat(due) if due else None
    except ValueError:
        reading.due_date = _parse_date(due)
        if reading.due_date is None:
            reject("due_date", due, "is not a date that could be understood")
    reading.supplier_address = text("supplier_address", 300)
    reading.buyer_address = text("buyer_address", 300)
    reading.place_of_supply = text("place_of_supply", 60)
    reading.payment_terms = text("payment_terms", 120)
    reading.expense_hint = text("expense_category", 80)
    pan = re.sub(r"\s+", "", str(fields.get("supplier_pan") or "")).upper()
    reading.supplier_pan = pan if re.fullmatch(r"[A-Z]{5}\d{4}[A-Z]", pan) else ""
    if pan and not reading.supplier_pan:
        reject("supplier_pan", pan, "is not shaped like a PAN")
    mode = re.sub(r"[\s-]+", "_", str(fields.get("payment_mode") or "").strip().lower())
    reading.payment_mode = mode if mode in PAYMENT_MODES else ""
    if mode and not reading.payment_mode:
        reject("payment_mode", mode, "is not one of: " + ", ".join(PAYMENT_MODES))
    currency = str(fields.get("currency") or "").strip().upper()
    reading.currency = currency if re.fullmatch(r"[A-Z]{3}", currency) else ""
    if currency and not reading.currency:
        reject("currency", currency, "is not a three-letter currency code")
    reading.items = _items(fields.get("items"))
    reading.tcs_paise = money("tcs") or 0
    reading.other_charges_paise = (money("freight") or 0) + (money("other_charges") or 0)
    reading.discount_paise = money("discount")
    reading.details = _details(fields, reject)
    if money("freight"):
        # Counted in the other charges above; said apart so the bill can show it as freight.
        reading.details["freight_paise"] = str(money("freight"))
    if reading.taxable_paise == 0 and (reading.total_paise or reading.cgst_paise or reading.sgst_paise or reading.igst_paise):
        reading.taxable_paise = None  # a 0 written for a figure the bill does not have
    _taxable_from_a_bare_total(reading)
    _taxable_from_the_lines(reading)
    _taxable_from_total_less_tax(reading)
    _repair_one_line(reading)
    _repair_from_tax(reading)
    _repair_the_tax(reading)
    _fill_gst_rates(reading)  # after the taxable value, which the rates are worked out from
    _absorb_paise_rounding(reading)
    reading.rejected = rejected
    role = str(fields.get("client_role") or "").strip().lower()
    reading.client_role = role if role in ("seller", "buyer") else ""
    if "buyer_label" in fields:
        reading.buyer_label = text("buyer_label", 20)
    reading.as_read = _as_read(fields)
    reading.checks = _checks(reading, today)
    if "taxable_note" in reading.details:
        reading.checks.append(_TAXABLE_FROM_TOTAL)
    if "repair_note" in reading.details:
        reading.checks.append(Check("repaired_figure", False, reading.details["repair_note"]))
    if "taxable_from_lines_note" in reading.details:
        said = reading.details["taxable_from_lines_note"]
        reading.checks.append(_TAXABLE_FROM_LINES if "lines" in said else Check("taxable_from_lines", False, f"{said} Confirm it before booking."))
        reading.checks.extend(_gst_amount_gaps(reading))
    elif len(reading.items) == 1 or any(i.get("gst_rate_derived") and i["gst_rate"] not in GST_SLABS for i in reading.items):  # one line is one rate, so a tax that is no rate of it means a figure was misread or miswritten
        reading.checks.extend(_gst_amount_gaps(reading))
    reading.checks.extend(_name_spelling(reading))
    return reading


#: A taxable value taken from a bare total is a reasonable fill, not a proof: this check keeps such a reading unproved.
_TAXABLE_FROM_TOTAL = Check(
    "taxable_from_total", False, "The bill shows no tax, so the taxable value was taken from its total. Confirm it before booking."
)


def _taxable_from_a_bare_total(reading: Reading) -> None:
    """A bill that shows only a total and no tax at all (a handwritten cash bill, a receipt): its taxable value is that total.

    Said so in the details and marked for checking, never quietly: the person confirming the bill sees where the figure came
    from, and the reading is never proved (``_TAXABLE_FROM_TOTAL``), so it is never booked by the system on its own. A bill that
    shows tax but no taxable value is handled by ``_taxable_from_the_lines``. A GST tax invoice (a GSTIN or the document says
    so) with no tax read is a misread, not this: it is left for a person to fill rather than shown as a zero-tax bill.
    """
    if reading.taxable_paise is not None or reading.total_paise is None:
        return
    if reading.cgst_paise or reading.sgst_paise or reading.igst_paise or reading.cess_paise:
        return
    if reading.gstins or reading.details.get("document_type") == "tax_invoice":
        return
    reading.taxable_paise = reading.total_paise - reading.round_off_paise - reading.tcs_paise - reading.other_charges_paise
    reading.details["taxable_note"] = "The bill shows no tax, so the taxable value is taken from its total."
    if "taxable" not in reading.unsure:
        reading.unsure.append("taxable")


#: A taxable value added up from the lines is a fill too: a person confirms it before it is booked.
_TAXABLE_FROM_LINES = Check(
    "taxable_from_lines", False, "The bill writes no taxable value, so the lines were added up. Confirm it before booking."
)


def _taxable_from_the_lines(reading: Reading) -> None:
    """A bill that writes its lines and its GST but no taxable line: the taxable value is what its lines add up to.

    Only when every line has an amount, so a half-read list is never taken for the whole. Said so in the details, marked for
    checking and never proved.
    """
    if reading.taxable_paise is not None or not (reading.cgst_paise or reading.sgst_paise or reading.igst_paise):
        return
    amounts = [item.get("amount_paise") for item in reading.items]
    if not amounts or any(a is None for a in amounts) or sum(amounts) <= 0:
        return
    if reading.total_paise is not None and abs(sum(amounts) - reading.total_paise) < 100:
        return  # the lines are written with the GST in them: _taxable_from_total_less_tax takes the value from the total
    reading.taxable_paise = sum(amounts)
    reading.details["taxable_from_lines_note"] = "The bill writes no taxable value, so its lines were added up."
    if "taxable" not in reading.unsure:
        reading.unsure.append("taxable")


def _taxable_from_total_less_tax(reading: Reading) -> None:
    """A bill that writes its total and its GST but neither a taxable value nor lines that make one: the value is the rest.

    The total less the GST, the rounding and anything charged outside the value. Said so, marked for checking and never proved.
    """
    tax = reading.cgst_paise + reading.sgst_paise + reading.igst_paise + reading.cess_paise
    if reading.taxable_paise is not None or reading.total_paise is None or not tax:
        return
    rest = reading.total_paise - tax - reading.round_off_paise - reading.tcs_paise - reading.other_charges_paise
    if rest <= 0:
        return
    reading.taxable_paise = rest
    reading.details["taxable_from_lines_note"] = "The bill writes no taxable value, so it is the total less the GST."
    if "taxable" not in reading.unsure:
        reading.unsure.append("taxable")


def _name_spelling(reading: Reading) -> list[Check]:
    """A check for each name whose English letters do not sound like what the page wrote; the field is marked unsure."""
    said = []
    for key, name in (("supplier_name", reading.supplier_name), ("buyer_name", reading.buyer_name)):
        written = reading.details.get(f"{key}_original", "")
        if spelling_differs(name, written):
            said.append(f"“{name}” may not be how “{written}” is spelled. Check the name against the page.")
            if key not in reading.unsure:
                reading.unsure.append(key)
    return [Check("name_spelling", False, " ".join(said))] if said else []


def _written_rate(tax: int, taxable: int) -> float | None:
    """The rate the written tax comes to: to the nearest half percent when it is that close, else the nearest slab."""
    rate = tax * 100 / taxable
    half = round(rate * 2) / 2
    return half if half and abs(half - rate) <= 0.05 else _snap(rate)


def _gst_amount_gaps(reading: Reading) -> list[Check]:
    """Where the written CGST and SGST miss the rate they evidently mean by a rupee or more, or that rate is no usual one."""
    tax = reading.cgst_paise + reading.sgst_paise + reading.igst_paise + reading.cess_paise
    rate = _written_rate(tax, reading.taxable_paise)
    if rate is None or reading.cess_paise:
        return []
    if reading.igst_paise:
        said = f"The tax comes to {rate:g}%, which is not a usual GST rate. Check the rate on each line."
        return [] if rate in GST_SLABS else [Check("gst_amount", False, said)]
    expected = round(reading.taxable_paise * rate / 200)
    gaps = [(name, paise - expected) for name, paise in (("CGST", reading.cgst_paise), ("SGST", reading.sgst_paise))]
    gaps = [(name, gap) for name, gap in gaps if abs(gap) >= 100]
    said = []
    if len(gaps) == 2 and gaps[0][1] == gaps[1][1]:
        gap = gaps[0][1]
        said.append(
            f"CGST and SGST are each {abs(gap) / 100:,.2f} {'more' if gap > 0 else 'less'} than {rate / 2:g}% of the taxable value."
        )
    else:
        said += [
            f"{name} is {abs(gap) / 100:,.2f} {'more' if gap > 0 else 'less'} than {rate / 2:g}% of the taxable value."
            for name, gap in gaps
        ]
    if rate not in GST_SLABS:
        said.append(f"The tax comes to {rate:g}%, which is not a usual GST rate. Check the rate on each line.")
    return [Check("gst_amount", False, " ".join(said))] if said else []


def _slab_of(tax: int, taxable: int) -> bool:
    """Whether ``tax`` is exactly a usual GST rate on ``taxable``, to the paise each half is rounded by."""
    return taxable > 0 and any(slab and abs(taxable * slab / 100 - tax) <= 2 for slab in GST_SLABS)


def _repair_from_tax(reading: Reading) -> None:
    """A misread taxable value put right from the total and the tax, when the GST rate bears it out.

    A handwritten 4 read as 5 in the taxable value leaves total less tax as the only figure the tax is a GST rate of. Only the
    taxable value is ever replaced: the total is what was paid, and is never changed. Said so, and never proved.
    """
    if reading.total_paise is None:
        return
    tax = reading.cgst_paise + reading.sgst_paise + reading.igst_paise + reading.cess_paise
    if not tax or (not reading.igst_paise and reading.cgst_paise != reading.sgst_paise):
        return
    rest = reading.round_off_paise + reading.tcs_paise + reading.other_charges_paise
    implied = reading.total_paise - tax - rest
    old = reading.taxable_paise
    if old is not None and abs(old + tax + rest - reading.total_paise) <= PAISE_ROUNDING:
        return
    # A taxable value the tax already fits is not the misread one, and a miss of under a rupee is rounding, said as such.
    if old is None or _slab_of(tax, old) or abs(old - implied) < 100:
        return
    if not _slab_of(tax, implied):
        return
    reading.taxable_paise = implied
    reading.details["repair_note"] = f"The value before tax was read as {old / 100:,.2f}; the total less GST is {implied / 100:,.2f}."
    for item in reading.items:
        if len(reading.items) == 1 and item.get("amount_paise") in (old, None):
            item["amount_paise"] = implied


def _repair_the_tax(reading: Reading) -> None:
    """GST that was misread, or read for one half only, put right when the value and the total leave exactly a usual GST rate.

    The value before tax and the total are both kept. What is between them is the tax only when it is a GST rate of that value to the
    paisa, which a misread value or total is not. Said so, and never proved. A bill on which no tax was read is filled only when it is
    plainly a GST bill (a GSTIN, or it says tax invoice): on any other the difference could be anything.
    """
    if not reading.taxable_paise or reading.total_paise is None or reading.cess_paise:
        return
    tax = reading.cgst_paise + reading.sgst_paise + reading.igst_paise
    needed = reading.total_paise - reading.taxable_paise - reading.round_off_paise - reading.tcs_paise - reading.other_charges_paise
    even = reading.igst_paise == 0 and reading.cgst_paise == reading.sgst_paise
    one_kind = even or not (reading.cgst_paise or reading.sgst_paise)
    if needed <= 0 or (abs(needed - tax) < 100 and one_kind) or not _slab_of(needed, reading.taxable_paise):
        return
    if not tax and not (reading.gstins or reading.details.get("document_type") == "tax_invoice"):
        return
    states = {g[:2] for g in (reading.supplier_gstin, reading.buyer_gstin) if g}
    if reading.igst_paise and (reading.cgst_paise or reading.sgst_paise) and len(states) != 2 and not (reading.supplier_gstin and reading.buyer_gstin):
        return  # both kinds were read and nothing says which the bill charges
    igst = len(states) == 2 if reading.supplier_gstin and reading.buyer_gstin else bool(reading.igst_paise)
    was = f"CGST {reading.cgst_paise / 100:,.2f}, SGST {reading.sgst_paise / 100:,.2f}, IGST {reading.igst_paise / 100:,.2f}" if tax else "nothing"
    half = needed // 2
    reading.cgst_paise, reading.sgst_paise, reading.igst_paise = (0, 0, needed) if igst else (half, half, 0)
    if not igst and needed % 2:
        reading.round_off_paise += 1
    now = f"IGST {needed / 100:,.2f}" if igst else f"CGST and SGST {half / 100:,.2f} each"
    reading.details["repair_note"] = f"The GST was read as {was}; the total less the value before tax is {now}."


def _repair_one_line(reading: Reading) -> None:
    """One line's amount that was misread, when its own quantity and rate give the amount that makes the lines add up."""
    amounts = [i.get("amount_paise") for i in reading.items]
    if reading.taxable_paise is None or not amounts:
        return
    if amounts == [None]:
        reading.items[0]["amount_paise"] = reading.taxable_paise
        return
    if any(a is None for a in amounts):
        return
    gap = sum(amounts) - reading.taxable_paise
    if abs(gap) < 100:
        return
    fixes = []
    for item in reading.items:
        count, rate = _quantity(item.get("quantity")), item.get("rate_paise")
        if not count or not rate:
            continue
        made, near = count * rate, count * 0.5 + 1  # a printed rate is rounded to the paisa, so the product is only near
        meant = item["amount_paise"] - gap
        if meant > 0 and abs(made - meant) <= near and abs(made - item["amount_paise"]) > near:
            fixes.append((item, meant))
    if len(fixes) == 1:
        item, meant = fixes[0]
        reading.details["line_note"] = (
            f"The amount of “{item['description'][:40]}” was read as {item['amount_paise'] / 100:,.2f}; its quantity and rate make {meant / 100:,.2f}."
        )
        item["amount_paise"] = meant
        if "items" not in reading.unsure:
            reading.unsure.append("items")


def doubts(reading: Reading) -> dict[str, str]:
    """What does not add up in a reading, by kind and in words: worth asking the page again about."""
    said = {
        c.name: c.detail
        for c in _checks(reading, datetime.date.today())
        if not c.ok and c.name in ("amounts_found", "arithmetic", "tax_split")
    }
    for rejected in reading.rejected:
        if str(rejected.get("field", "")).endswith("gstin"):
            said[rejected["field"]] = f"The GSTIN was read as {rejected['value']}, which is not a valid one."
    if len(reading.items) == 1 and reading.taxable_paise:
        said |= {c.name: c.detail for c in _gst_amount_gaps(reading)}
    amounts = [i.get("amount_paise") for i in reading.items]
    if not amounts and reading.total_paise:
        said["lines"] = "No line of the bill was read."
    elif amounts and reading.taxable_paise is not None:
        # Lines may be written with the tax in them, and then add up to the total.
        fits = (reading.taxable_paise, reading.total_paise or 0, reading.taxable_paise + (reading.discount_paise or 0))
        if any(a is None for a in amounts):
            said["lines"] = "A line has no amount."
        elif all(abs(sum(amounts) - f) >= 100 for f in fits):
            said["lines"] = f"The lines add up to {sum(amounts) / 100:,.2f}, and the value before tax was read as {reading.taxable_paise / 100:,.2f}."
    return said


#: The most the printed figures may differ from the printed total, in paise, and be taken as the invoice's own rounding.
PAISE_ROUNDING = 5


def _absorb_paise_rounding(reading: Reading) -> None:
    """Invoices print each figure rounded, so taxable plus tax can miss the printed total by a paisa or two.

    A miss of up to PAISE_ROUNDING paise is entered as round-off (so the entry still balances to the printed total) and said so
    in the reading's details. A larger miss is left alone, because that is a misread figure and must fail the arithmetic.
    """
    if reading.taxable_paise is None or reading.total_paise is None:
        return
    gap = (
        reading.taxable_paise + reading.cgst_paise + reading.sgst_paise + reading.igst_paise + reading.cess_paise
        + reading.round_off_paise + reading.tcs_paise + reading.other_charges_paise - reading.total_paise
    )
    if gap and abs(gap) <= PAISE_ROUNDING:
        reading.round_off_paise -= gap
        reading.details["rounding_note"] = (
            f"The printed figures miss the total by {abs(gap)} paisa{'' if abs(gap) == 1 else 's'}; it is entered as round-off."
        )
    elif gap and abs(gap) < 100 and reading.total_paise % 100 == 0 and not reading.round_off_paise:
        # A total written in whole rupees, over a tax that is exactly a GST rate of the value: the paise were simply dropped.
        tax = reading.cgst_paise + reading.sgst_paise + reading.igst_paise + reading.cess_paise
        if tax and _slab_of(tax, reading.taxable_paise):
            reading.round_off_paise = -gap
            # Filled in, but said: a misread paisa in the value looks the same, so a person sees it before it is booked.
            reading.details.setdefault("repair_note", f"The total is written in whole rupees; {abs(gap)} paise are entered as round-off.")


PAYMENT_MODES = ("cash", "card", "upi", "bank_transfer", "cheque", "credit")
DOCUMENT_TYPES = ("tax_invoice", "bill_of_supply", "credit_note", "debit_note", "receipt", "proforma", "delivery_challan", "other")

#: What a scan can state that the form has no field for, with the longest value kept for each.
_DETAIL_TEXT = {
    "irn": 70, "ack_no": 30, "eway_bill_no": 20, "vehicle_no": 20, "po_number": 60, "ship_to_name": 120, "ship_to_address": 300,
    "supplier_email": 80, "supplier_phone": 30, "bank_name": 80, "bank_account_no": 30, "amount_in_words": 200, "notes": 300,
    "supplier_fssai": 20, "buyer_fssai": 20, "supplier_state_code": 2, "buyer_state_code": 2, "broker": 80, "transport_name": 80,
    "transport_mode": 20, "lr_no": 30, "do_no": 40, "contact_person": 80,
    # A name as the page wrote it, in its own script, beside the English-letter one in the form.
    "supplier_name_original": 120, "buyer_name_original": 120,
}


def _details(fields: dict, reject) -> dict[str, str]:
    """The scan's other facts, each cleaned and bounded; a value that fails its check goes to ``reject``, not away."""
    out: dict[str, str] = {}
    for key, limit in _DETAIL_TEXT.items():
        value = " ".join(str(fields.get(key) or "").split())[:limit]
        if value:
            out[key] = value
    kind = re.sub(r"[\s-]+", "_", str(fields.get("document_type") or "").strip().lower())
    if kind:
        if kind in DOCUMENT_TYPES:
            out["document_type"] = kind
        else:
            reject("document_type", kind, "is not one of: " + ", ".join(DOCUMENT_TYPES))
    for key in ("ack_date", "po_date"):
        raw = str(fields.get(key) or "").strip()
        if raw:
            try:
                out[key] = datetime.date.fromisoformat(raw).isoformat()
            except ValueError:
                parsed = _parse_date(raw)
                if parsed:
                    out[key] = parsed.isoformat()
                else:
                    reject(key, raw, "is not a date that could be understood")
    pan = re.sub(r"\s+", "", str(fields.get("buyer_pan") or "")).upper()
    if pan:
        if re.fullmatch(r"[A-Z]{5}\d{4}[A-Z]", pan):
            out["buyer_pan"] = pan
        else:
            reject("buyer_pan", pan, "is not shaped like a PAN")
    ifsc = re.sub(r"\s+", "", str(fields.get("bank_ifsc") or "")).upper()
    if ifsc:
        if re.fullmatch(r"[A-Z]{4}0[A-Z0-9]{6}", ifsc):
            out["bank_ifsc"] = ifsc
        else:
            reject("bank_ifsc", ifsc, "is not shaped like an IFSC code")
    rc = fields.get("reverse_charge")
    if isinstance(rc, bool):
        out["reverse_charge"] = "yes" if rc else "no"
    elif isinstance(rc, str) and rc.strip().lower() in ("yes", "no", "y", "n", "true", "false"):
        out["reverse_charge"] = "yes" if rc.strip().lower() in ("yes", "y", "true") else "no"
    return out


_AS_READ_LIMIT = 20_000


def _bounded(value, depth: int = 0):
    """The model's reply cut down to something safe to store: strings shortened, lists and keys capped, depth limited."""
    if depth > 3:
        return None
    if isinstance(value, bool) or value is None or isinstance(value, int | float):
        return value
    if isinstance(value, str):
        return value[:300]
    if isinstance(value, list):
        return [_bounded(v, depth + 1) for v in value[:100]]
    if isinstance(value, dict):
        return {str(k)[:60]: _bounded(v, depth + 1) for k, v in list(value.items())[:80]}
    return str(value)[:100]


def _as_read(fields: dict) -> dict:
    bounded = _bounded(fields)
    return bounded if len(repr(bounded)) <= _AS_READ_LIMIT else {"note": "reply too large to keep", "keys": sorted(map(str, fields))[:80]}


#: The GST rates in use, as percent. A rate worked out from the amounts is snapped to one of these, or left out.
GST_SLABS = (0.0, 0.1, 0.25, 1.0, 1.5, 3.0, 5.0, 6.0, 7.5, 12.0, 14.0, 18.0, 28.0, 40.0)


def _snap(rate: float) -> float | None:
    nearest = min(GST_SLABS, key=lambda s: abs(s - rate))
    return nearest if abs(nearest - rate) <= 0.25 else None


def _lines_make_the_value(reading: Reading) -> bool:
    amounts = [item.get("amount_paise") for item in reading.items]
    return bool(amounts and reading.taxable_paise and None not in amounts and abs(sum(amounts) - reading.taxable_paise) <= 100)


def _fill_gst_rates(reading: Reading) -> None:
    """Fill the GST rate of a line the invoice did not print one for, from the tax amounts, and say it was worked out.

    A line's own tax amounts give its rate. Failing that, the invoice's whole tax over its whole taxable value gives one rate
    for every line, but only when no line prints a different rate (an invoice mixing rates must print them per line).
    """
    if not reading.items:
        return
    printed = {i["gst_rate"] for i in reading.items if i.get("gst_rate") is not None}
    overall = None
    if reading.taxable_paise:
        tax = reading.cgst_paise + reading.sgst_paise + reading.igst_paise + reading.cess_paise
        # Lines that print no rate and make up the value are filled with the rate the bill's own tax comes to, usual or not.
        whole = not printed and _lines_make_the_value(reading)
        rate_of = _written_rate if whole else lambda t, v: _snap(t * 100 / v)
        overall = rate_of(tax, reading.taxable_paise) if tax else None
    if overall and printed == {overall / 2} and reading.cgst_paise and reading.cgst_paise == reading.sgst_paise:
        # "CGST 2.5%" was taken for the whole rate; the tax charged is twice that.
        for item in reading.items:
            item["gst_rate"] = None
        printed = set()
    for item in reading.items:
        if item.get("gst_rate") is not None:
            item["gst_rate_derived"] = False
            continue
        rate = None
        line_tax = sum(item.get(k) or 0 for k in ("cgst_paise", "sgst_paise", "igst_paise"))
        if line_tax and item.get("amount_paise"):
            rate = _snap(line_tax * 100 / item["amount_paise"])
        if rate is None and overall is not None and printed <= {overall}:
            rate = overall
        item["gst_rate"] = rate
        item["gst_rate_derived"] = rate is not None


def _quantity(value):
    """A quantity as a number: a JSON number as is, or the number inside text such as "2 pcs" or "2,000"."""
    if isinstance(value, str):
        match = re.search(r"\d[\d,]*(?:\.\d+)?", value)
        if not match:
            return None
        try:
            return float(match.group(0).replace(",", ""))
        except ValueError:
            return None
    return value


def _count(value) -> str:
    """A count printed on a line (boxes, pieces, weight) as text for the screen: a plain number, or empty when there is none."""
    number = _quantity(value)
    if isinstance(number, bool) or not isinstance(number, int | float) or not 0 <= number < 10**9:
        return ""
    return f"{number:g}"


def _items(raw) -> list[dict]:
    """The lines a scan listed, cleaned: text bounded, amounts as paise, a rate only if it is a percentage."""
    if not isinstance(raw, list):
        return []
    out = []
    for entry in raw[:100]:
        if not isinstance(entry, dict):
            continue
        description = " ".join(str(entry.get("description") or "").split())[:200]
        if not description and (_money_value(entry.get("amount")) is None or _quantity(entry.get("quantity")) is None):
            continue
        quantity = _quantity(entry.get("quantity"))
        rate_pct = entry.get("gst_rate")
        sac = re.sub(r"\D", "", str(entry.get("hsn_sac") or ""))[:8]
        counts = {key: _count(entry.get(key)) for key in ("boxes", "pieces", "weight")}
        out.append(
            {
                "description": description,
                "as_written": " ".join(str(entry.get("as_written") or "").split())[:200],
                "item_code": " ".join(str(entry.get("item_code") or "").split())[:30],
                "pack_size": " ".join(str(entry.get("pack_size") or "").split())[:30],
                "batch_no": " ".join(str(entry.get("batch_no") or "").split())[:30],
                "boxes": counts["boxes"],
                "pieces": counts["pieces"],
                "weight": counts["weight"],
                "hsn_sac": sac,
                "quantity": str(quantity) if isinstance(quantity, int | float) and not isinstance(quantity, bool) and 0 <= quantity < 10**9 else "",
                "unit": " ".join(str(entry.get("unit") or "").split())[:16],
                "rate_paise": _money_value(entry.get("rate")),
                "amount_paise": _money_value(entry.get("amount")),
                "gst_rate": float(rate_pct) if isinstance(rate_pct, int | float) and not isinstance(rate_pct, bool) and 0 <= rate_pct <= 100 else None,
                "discount_paise": _money_value(entry.get("discount")),
                "cgst_paise": _money_value(entry.get("cgst")),
                "sgst_paise": _money_value(entry.get("sgst")),
                "igst_paise": _money_value(entry.get("igst")),
                "total_paise": _money_value(entry.get("total")),
            }
        )
    return out



def _supplier_name(lines: list[str]) -> str:
    for line in lines[:8]:
        if not _NOT_A_NAME.search(line) and len(line) >= 3:
            return line[:120]
    return ""


def _gstins(text: str) -> list[str]:
    found: list[str] = []
    for candidate in _GSTIN.findall(text.upper()):
        if is_valid_gstin(candidate) and candidate not in found:
            found.append(candidate)
    return found


def _invoice_no(text: str) -> str:
    match = _INVOICE_NO.search(text)
    if not match:
        return ""
    value = match.group(1).strip(".-/_")
    # "Invoice Date" can follow the label on the same line: that is not a number.
    return "" if value.lower() in {"date", "dt", "no", "number"} else value[:64]


def _invoice_date(lines: list[str]) -> datetime.date | None:
    for line in lines:
        match = _DATE_LABEL.search(line)
        if match:
            parsed = _parse_date(match.group(1))
            if parsed:
                return parsed
    for line in lines:
        parsed = _parse_date(line)
        if parsed:
            return parsed
    return None


def _indic_word(word: str) -> str:
    """A Devanagari word in one spelling: composed, and without the nukta (फ़रवरी and फरवरी are the same month)."""
    return unicodedata.normalize("NFC", word).replace("़", "")


#: Month names as Marathi and Hindi write them, with the spellings both are commonly written in.
_INDIC_MONTHS = {
    _indic_word(name): month
    for month, names in enumerate(
        [
            ("जानेवारी", "जनवरी"),
            ("फेब्रुवारी", "फरवरी", "फ़रवरी"),
            ("मार्च",),
            ("एप्रिल", "अप्रैल"),
            ("मे", "मई"),
            ("जून",),
            ("जुलै", "जुलाई"),
            ("ऑगस्ट", "अगस्त"),
            ("सप्टेंबर", "सितंबर", "सितम्बर"),
            ("ऑक्टोबर", "अक्टूबर", "अक्तूबर"),
            ("नोव्हेंबर", "नवंबर", "नवम्बर"),
            ("डिसेंबर", "दिसंबर", "दिसम्बर"),
        ],
        1,
    )
    for name in names
}
_DATE_INDIC = re.compile(r"(?<!\d)(\d{1,2})[\s\-/.,]*([ऀ-ॿ]+)[\s\-/.,]*(\d{2,4})(?!\d)")


def _parse_date(text: str) -> datetime.date | None:
    text = _ascii_digits(text)
    for match in _DATE_INDIC.finditer(text):
        month = _INDIC_MONTHS.get(_indic_word(match.group(2)))
        if month is None:
            continue
        year = int(match.group(3))
        year = year + 2000 if year < 100 else year
        try:
            return datetime.date(year, month, int(match.group(1)))
        except ValueError:
            continue
    for match in _DATE_NUM.finditer(text):
        day, month, year = (int(g) for g in match.groups())
        year = year + 2000 if year < 100 else year
        try:
            return datetime.date(year, month, day)
        except ValueError:
            continue
    for match in _DATE_TXT.finditer(text):
        month = _MONTHS.get(match.group(2).lower())
        if month is None:
            continue
        year = int(match.group(3))
        year = year + 2000 if year < 100 else year
        try:
            return datetime.date(year, month, int(match.group(1)))
        except ValueError:
            continue
    return None


def _paise(token: str) -> int | None:
    """An amount as printed, in paise. Minus can be a hyphen, a Unicode minus or brackets, and may stand apart from the
    figure (``(-)0.16`` is how some invoices print a round-off); anything else around the digits is ignored."""
    cleaned = _ascii_digits(token.strip())
    negative =bool(re.search(r"[-\u2212\u2013]", cleaned)) or (cleaned.startswith("(") and cleaned.endswith(")"))
    digits = re.sub(r"[^0-9.]", "", cleaned).strip(".")
    if not digits:
        return None
    try:
        value = to_paise(digits)
    except MoneyError:
        return None
    return -value if negative else value


#: A printed line of an invoice is short. A longer one is cut here before any pattern is run over it, so a cell holding
#: hundreds of thousands of digits cannot make a pattern slow; what lies past this is not an amount anyone printed.
MAX_LINE_LENGTH = 300
#: A rate such as ``9%`` or ``2.5 %``. Possessive, and starting only where a number starts, so a long run of digits with no ``%``
#: is read once and not once from every position in it.
_RATE = re.compile(r"(?<![\d.])\d++(?:\.\d++)?+\s*+%")


def _amounts_on(lines: list[str], label: re.Pattern, name: str) -> list[int]:
    """The last amount on each line that names ``label``, in page order.

    A rate (``@ 9%``) and a count are not amounts: tokens followed by ``%`` are dropped, and a figure with no decimals is
    only taken when nothing with decimals shares its line.
    """
    found: list[int] = []
    for line in lines:
        line = line[:MAX_LINE_LENGTH]
        if not label.search(line):
            continue
        # The "total" label also appears inside "total before tax" and "taxable"; those are other lines.
        if name == "total" and _LABELS["taxable"].search(line):
            continue
        cleaned = _RATE.sub(" ", line)
        tokens = _NUMBER.findall(cleaned)
        with_decimals = [t for t in tokens if "." in t]
        picked = with_decimals or tokens
        if not picked:
            continue
        amount = _paise(picked[-1])
        if amount is not None:
            found.append(amount)
    return found


def _options(values: list[int]) -> list[int]:
    """The readings to try for one line of the invoice: the last printed, the first, their sum, or nothing."""
    if not values:
        return [0]
    out: list[int] = []
    for candidate in (values[-1], values[0], sum(values)):
        if candidate not in out:
            out.append(candidate)
    return out


def _choose_amounts(reading: Reading, candidates: dict[str, list[int]]) -> None:
    taxable_options = _options(candidates["taxable"]) if candidates["taxable"] else [None]
    total_options = [candidates["total"][-1], max(candidates["total"])] if candidates["total"] else [None]
    heads = ["cgst", "sgst", "igst", "cess", "round_off"]
    first: tuple | None = None
    for taxable, total, *rest in itertools.product(
        taxable_options, dict.fromkeys(total_options), *(_options(candidates[h]) for h in heads)
    ):
        values = dict(zip(heads, rest, strict=True))
        if first is None:
            first = (taxable, total, values)
        if taxable is not None and total is not None and _ties(taxable, total, values) and _split_ok(values):
            _assign(reading, taxable, total, values)
            return
    if first is not None:
        _assign(reading, *first)


def _ties(taxable: int, total: int, values: dict[str, int]) -> bool:
    return (
        taxable + values["cgst"] + values["sgst"] + values["igst"] + values["cess"] + values["round_off"]
        + values.get("tcs", 0) + values.get("other", 0) == total
    )


def _split_ok(values: dict[str, int]) -> bool:
    return not (values["igst"] and (values["cgst"] or values["sgst"])) and values["cgst"] == values["sgst"]


def _assign(reading: Reading, taxable, total, values) -> None:
    reading.taxable_paise = taxable
    reading.total_paise = total
    reading.cgst_paise = values["cgst"]
    reading.sgst_paise = values["sgst"]
    reading.igst_paise = values["igst"]
    reading.cess_paise = values["cess"]
    reading.round_off_paise = values["round_off"]


def _checks(reading: Reading, today: datetime.date) -> list[Check]:
    checks: list[Check] = []
    has_amounts = reading.taxable_paise is not None and reading.total_paise is not None
    checks.append(Check("amounts_found", has_amounts, "" if has_amounts else "The taxable value or the total could not be found."))
    if has_amounts:
        values = {
            "cgst": reading.cgst_paise, "sgst": reading.sgst_paise, "igst": reading.igst_paise,
            "cess": reading.cess_paise, "round_off": reading.round_off_paise,
            "tcs": reading.tcs_paise, "other": reading.other_charges_paise,
        }
        tied = _ties(reading.taxable_paise, reading.total_paise, values)
        if tied:
            detail = ""
        else:
            gap = (
                reading.taxable_paise + reading.cgst_paise + reading.sgst_paise + reading.igst_paise
                + reading.cess_paise + reading.round_off_paise + reading.tcs_paise + reading.other_charges_paise
                - reading.total_paise
            )
            detail = (
                f"Taxable value plus tax and round-off is {abs(gap) / 100:,.2f} {'more' if gap > 0 else 'less'} than the total."
                + (" If the invoice rounds off, enter it as Round off." if abs(gap) < 100 else "")
            )
        checks.append(Check("arithmetic", tied, detail))
        split = _split_ok(values)
        checks.append(Check("tax_split", split, "" if split else "Tax is either IGST or an equal CGST and SGST, not both."))
    checks.append(Check("gstin", bool(reading.gstins), "" if reading.gstins else "No valid GSTIN was found on the invoice."))
    checks.append(Check("invoice_no", bool(reading.invoice_no), "" if reading.invoice_no else "The invoice number could not be found."))
    date_ok = reading.invoice_date is not None and EARLIEST_INVOICE_DATE <= reading.invoice_date <= today + datetime.timedelta(days=1)
    checks.append(Check("invoice_date", date_ok, "" if date_ok else "The invoice date is missing or not a plausible one."))
    return checks
