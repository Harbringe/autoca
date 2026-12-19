"""Reading an invoice from its page images, for a PDF with no text layer (a scan or a photo saved as PDF).

The same rule as a scanned statement (``banking.scan``): the model only copies what is printed; nothing it says is trusted.
Every figure goes through the same proof as a text read (``invoice_reader.reading_from_fields``): the arithmetic must tie,
the GSTINs must pass their check character, the number and date must be there. A reading that does not prove is still
shown, with what failed, and is never booked by the system on its own.

Used only when the firm has switched ``VISION_READING`` on, because page images cannot be masked. The images are never stored: they
exist in memory for the length of the call. (The reply and the extracted text are filed only when the developer's debug archive is
on: integrations/debug_archive.py.)
"""

from __future__ import annotations

import json
import time

from django.conf import settings

from banking.scan import render_pages
from integrations.llm.base import LLMError, LLMRateLimited, LLMUnavailable
from ledger.invoice_reader import Reading, doubts, reading_from_fields
from usage.recorder import record

SYSTEM = (
    "You copy the contents of an invoice or receipt (a scan, a photo or a page) into JSON. You do not calculate, correct, round or infer "
    "anything: every value is what the page prints, digit for digit. Reply with one JSON object and nothing else, in "
    "exactly the shape you are given. Use null for anything that is not on the pages or that you cannot read."
)

INSTRUCTION = (
    "These are the pages of one invoice or receipt. Return one JSON object with exactly these keys.\n"
    "Text, copied as printed (empty string if absent): \"supplier_name\" (who issued it), \"supplier_gstin\", "
    "\"supplier_pan\", \"supplier_address\" (street, city, state on one line), \"buyer_name\" and \"buyer_gstin\" "
    "(the party billed, \"bill to\"), \"buyer_address\", \"invoice_no\", \"place_of_supply\" (the state), "
    "\"payment_terms\" (for example \"Net 30\").\n"
    "Dates as YYYY-MM-DD (read the day, month and year digits carefully; a two-digit year is 20xx): \"invoice_date\", "
    "\"due_date\" (null if not printed).\n"
    "\"payment_mode\": how it was paid if the page says (\"PAID\", cash, card, UPI, bank transfer, cheque) as exactly one of "
    "\"cash\", \"card\", \"upi\", \"bank_transfer\", \"cheque\", \"credit\" (not yet paid), or null if it does not say. "
    "\"currency\": the three-letter code (INR unless the page shows another). \"expense_category\": two to five words for "
    "what this was for, such as \"Food and beverages\", \"Office rent\", \"Laptop\", \"Freight\".\n"
    "Amounts: \"taxable\" (the total taxable value before tax), \"cgst\", \"sgst\", \"igst\", \"cess\" (the total tax "
    "AMOUNTS, never the rates), \"round_off\" and \"total\" (the invoice total). Each amount is a JSON NUMBER in rupees: "
    "plain digits with a decimal point, no quotes, no currency symbol, no commas, no brackets. A negative amount has a "
    "leading minus, for example a round-off printed as (-)0.16 or -0.16 is -0.16, and one printed as 0.40 is 0.4. Use null "
    "for a tax that is not charged.\n"
    "Further amounts, each a JSON number or null: \"discount\" (the invoice's total discount), \"tcs\" (tax collected at source), "
    "\"freight\" and \"other_charges\" (packing, loading, handling, anything charged outside the taxable value that is part of the "
    "total). If the page shows the total, it must equal taxable + tax + tcs + freight + other_charges + round_off; copy each as "
    "printed and never adjust one to make it so.\n"
    "Other facts, copied as printed, empty string if absent: \"document_type\" as exactly one of \"tax_invoice\", "
    "\"bill_of_supply\", \"credit_note\", \"debit_note\", \"receipt\", \"proforma\", \"delivery_challan\", \"other\"; "
    "\"irn\" (the e-invoice reference number), \"ack_no\", \"ack_date\" (YYYY-MM-DD), \"eway_bill_no\", \"vehicle_no\", "
    "\"po_number\" and \"po_date\" (YYYY-MM-DD) of the customer's order, \"ship_to_name\" and \"ship_to_address\" when "
    "different from the buyer, \"supplier_email\", \"supplier_phone\", \"buyer_pan\", \"bank_name\", \"bank_account_no\" "
    "and \"bank_ifsc\" (the supplier's bank details printed for payment), \"amount_in_words\" (the total in words, as "
    "printed), \"notes\" (terms, declaration or remarks, one line). \"reverse_charge\": true or false as the page says, null if it "
    "does not.\n"
    "Goods invoices often print more, each copied as printed, empty string if absent: \"supplier_fssai\" and \"buyer_fssai\" (FSSAI "
    "licence numbers), \"supplier_state_code\" and \"buyer_state_code\" (the two digits), \"broker\" (the broker or agent named; "
    "empty if the page says \"Direct\" or names none), \"transport_name\" and \"transport_mode\" (for example \"By Road\"), "
    "\"lr_no\" (lorry or transport receipt number), \"do_no\" (delivery order number) and \"contact_person\".\n"
    "\"items\": the invoice's lines, in order, each an object with \"as_written\" (first of all: the line letter for letter as "
    "the page has it, in its own script, with its sizes, counts and units, before deciding what product it is; a spelling you would write differently stays as printed), \"description\", \"hsn_sac\" (digits, or empty), "
    "\"quantity\" (a number), \"unit\", \"rate\" (price per unit, a number), \"amount\" (the line's taxable amount, a "
    "number), \"gst_rate\" (the GST percentage on the line, a number, or null), and when printed per line \"discount\", "
    "\"cgst\", \"sgst\", \"igst\" (amounts) and \"total\" (the line total), each a number or null. An empty list if there are "
    "no lines.\n"
    "When a line prints several counts (boxes or cartons, pieces or nos, kilos or litres), \"quantity\" is the one the rate is "
    "charged on: the count whose product with the rate gives the line's amount. Put the others in \"boxes\", \"pieces\" and "
    "\"weight\" (numbers, null if not printed), with \"unit\" naming the unit of \"quantity\". Also per line, as printed: "
    "\"item_code\" (the supplier's item or sauda code), \"pack_size\" (for example \"12 x 1 LTR\") and \"batch_no\". A charge "
    "printed as \"less\" (less freight, a deduction) is a negative number; loading, hamali, packing and handling go in "
    "\"other_charges\", and a rate printed \"incl. of GST\" is copied as printed.\n"
    "Handwriting and other languages: the page may be handwritten (a notebook cash bill, a kacchi bill, a receipt) and in any "
    "language or script (Marathi, Hindi, Gujarati, Kannada, ...). Write every amount, quantity, date and number with the digits "
    "0-9 whatever script the page uses (१२५० is 1250). Handwritten bills mark rupees and paise with \"=\" or \"/-\": 1047=62 is "
    "1047.62, 41,905=76 is 41905.76, and 44000=00, 41100= and 500/- are whole rupees, never negative. Write names, addresses and "
    "line descriptions in English letters, spelling names as they sound rather than translating them (गणेश किराणा is "
    "\"Ganesh Kirana\"), and copy each name as the page writes it, in its own script, into \"supplier_name_original\" and "
    "\"buyer_name_original\" (empty string when it is already in English letters or absent). A word for cash such as नगदी or "
    "रोख is payment_mode \"cash\"; उधार is \"credit\". A lone number at the top of a handwritten bill is usually its bill "
    "number. A lone name at the head of a handwritten bill (a letterhead, or a shop and its town) is who wrote the bill: put it in "
    "supplier_name, unless the page writes \"To\", \"M/s\", \"प्रति\" or \"श्री\" before it, which makes it the customer: then "
    "put it in buyer_name. When a lone name at the head has nothing before it, that is the seller. In \"buyer_label\" copy what "
    "the page writes before the buyer's name (\"To\", \"M/s\", \"Bill To\", ...), or an empty string when nothing is written. A bill that shows no tax: give its total and leave the taxes null. Copy every field you can make out, even when "
    "others are illegible, and list the ones you are unsure of in \"unsure\"; never leave the whole bill empty because part of "
    "it is hard to read.\n"
    "A line written as pack size x count (\"1 litre x 25 box\", \"15 litre x 10 tin\") has quantity = the count, unit = box or "
    "tin, and the pack size in \"pack_size\". "
    "Give a line for every priced entry, even when you cannot read what it is for (leave "
    "its description empty). The bill number is the number printed or written near the date, such as the page number of a bill "
    "book. Every charge between the taxable value and the bill total (hamali, loading, insurance, cartage, packing) is added "
    "into \"other_charges\". \"head_printed\": true when the name at the head of the bill is printed or stamped as the pad's own "
    "letterhead, false when it is written by hand, null when there is no name at the head.\n"
    "Doubt: \"unsure\" is a list of the key names above that you could not read clearly or had to guess; an empty list if "
    "you are sure of everything."
)


def _nullable(kind: str) -> dict:
    return {"type": [kind, "null"]}


_TEXT_KEYS = (
    "supplier_name", "supplier_gstin", "supplier_pan", "supplier_address", "buyer_name", "buyer_gstin", "buyer_address",
    "invoice_no", "place_of_supply", "payment_terms", "invoice_date", "due_date", "payment_mode", "currency", "expense_category",
    "document_type", "irn", "ack_no", "ack_date", "eway_bill_no", "vehicle_no", "po_number", "po_date", "ship_to_name",
    "ship_to_address", "supplier_email", "supplier_phone", "buyer_pan", "bank_name", "bank_account_no", "bank_ifsc",
    "amount_in_words", "notes", "supplier_fssai", "buyer_fssai", "supplier_state_code", "buyer_state_code", "broker", "transport_name",
    "transport_mode", "lr_no", "do_no", "contact_person", "supplier_name_original", "buyer_name_original", "buyer_label",
)
_AMOUNT_KEYS = ("taxable", "cgst", "sgst", "igst", "cess", "round_off", "total", "discount", "tcs", "freight", "other_charges")
_ITEM_TEXT = ("as_written", "description", "hsn_sac", "unit", "item_code", "pack_size", "batch_no")
_ITEM_NUMBERS = ("quantity", "rate", "amount", "gst_rate", "discount", "cgst", "sgst", "igst", "total", "boxes", "pieces", "weight")

#: What a complete reply looks like: every key present, with its type. Sent to the provider so it can enforce the shape
#: (``LLM_STRICT_SCHEMA``); the reader above still checks every value whatever the provider did.
INVOICE_SCHEMA = {
    "type": "object",
    "additionalProperties": False,
    "properties": {
        **{k: _nullable("string") for k in _TEXT_KEYS},
        **{k: _nullable("number") for k in _AMOUNT_KEYS},
        "reverse_charge": _nullable("boolean"),
        "head_printed": _nullable("boolean"),
        "client_role": _nullable("string"),
        "unsure": {"type": "array", "items": {"type": "string"}},
        "items": {
            "type": "array",
            "items": {
                "type": "object",
                "additionalProperties": False,
                "properties": {**{k: _nullable("string") for k in _ITEM_TEXT}, **{k: _nullable("number") for k in _ITEM_NUMBERS}},
                "required": [*_ITEM_TEXT, *_ITEM_NUMBERS],
            },
        },
    },
    "required": [*_TEXT_KEYS, *_AMOUNT_KEYS, "reverse_charge", "head_printed", "client_role", "unsure", "items"],
}


def products_hint(products) -> str:
    """The client's own product names, so a handwritten line is matched to one and not spelled out by sound.

    Product names only, never a customer's or a supplier's. Off with ``INVOICE_PRODUCT_HINTS``.
    """
    if not products or not getattr(settings, "INVOICE_PRODUCT_HINTS", True):
        return ""
    return (
        " The products this business deals in are: " + "; ".join(products) + ". When a line is one of these, write its "
        "description exactly as listed, choosing the entry whose pack size is the one in \"as_written\" (1 litre and 15 litre are two products); if the line is something else, or "
        "you cannot tell which, write what the page says and list \"items\" in \"unsure\"."
    )


def instruction_for(client_name: str = "") -> str:
    """The instruction, with the business the books belong to when it is known, so the model can say which side that is.

    The name is the one the client is filed under, which the page already prints somewhere on a purchase or a sale. The
    model is asked to judge by names and details, because the page may spell or abbreviate it differently.
    """
    name = " ".join(str(client_name or "").split())[:120]
    if not name:
        return INSTRUCTION + " \"client_role\": null."
    return (
        INSTRUCTION
        + f' The business whose books these are is "{name}". In "client_role" say "seller" if that business issued this '
        'invoice, "buyer" if it is the one billed, or "unclear" if the page does not settle it. Judge by the names, '
        "addresses and GSTINs printed (the name may be spelled or shortened differently); never guess from the amounts."
    )


class InvoiceVisionError(ValueError):
    """The scan could not be read; the message says what to do."""


def enabled() -> bool:
    return bool(getattr(settings, "VISION_READING", False))


def read_scanned_invoice(data: bytes, page_count: int, llm, *, client=None, page_images: list[bytes] | None = None, products=()) -> Reading:
    limit = int(settings.VISION_MAX_PAGES)
    if page_count > limit:
        raise InvoiceVisionError(f"This scan has {page_count} pages; scans are read up to {limit} pages at a time.")
    pages = page_images if page_images is not None else render_pages(data)
    question = instruction_for(getattr(client, "name", "")) + products_hint(products)
    first = _ask(question, pages, llm, client)
    wrong = doubts(first)
    if not wrong:
        return first
    # The figures prove each other, so a misread one shows. The page is asked once more, told what does not add up; the bill may
    # really be written wrong, so the model is not told to make it fit, and the second reading is used only when it is the better one.
    again = (
        " This page was read once and something did not add up: " + " ".join(wrong.values()) + " Look at each figure again, digit by digit (a "
        "handwritten 4 can look like 5 or 9, a 1 like 7, a 0 like 6), and at every line and tax. Copy what is written, even if it still does not add up."
    )
    try:
        second = _ask(question + again, pages, llm, client)
    except InvoiceVisionError:
        return first
    # Never one kind of doubt traded for another: what is still wrong must be among what was wrong, and be less.
    if not set(doubts(second)) < set(wrong):
        return first
    _keep_what_was_read(second, first)
    return second


def _keep_what_was_read(second: Reading, first: Reading) -> None:
    """The second reading was asked about the figures. Who, when and which number stay as the first one read them, where it did."""
    for field in ("invoice_no", "invoice_date", "supplier_name", "buyer_name", "supplier_gstin", "buyer_gstin"):
        if not getattr(first, field):
            continue
        setattr(second, field, getattr(first, field))
        if f"{field}_original" in first.details:
            second.details[f"{field}_original"] = first.details[f"{field}_original"]
        # What was said about the second one's own spelling, number or date is said about the first one's instead.
        second.unsure = [k for k in second.unsure if k != field] + ([field] if field in first.unsure else [])
    if first.gstins:
        second.gstins = list(dict.fromkeys([*first.gstins, *second.gstins]))
    about = ("invoice_no", "invoice_date", "gstin", "name_spelling")
    of_first = [c for c in first.checks if c.name in about]
    second.checks = [c for c in second.checks if c.name not in about] + [
        next((d for d in second.checks if d.name == c.name and d.ok), c) if not c.ok and c.name != "name_spelling" else c for c in of_first
    ]


def _ask(question: str, pages: list[bytes], llm, client) -> Reading:
    started = time.monotonic()
    try:
        reply = llm.complete_json_with_images(SYSTEM, question, pages, max_tokens=8192, schema=INVOICE_SCHEMA, effort=settings.INVOICE_READING_EFFORT)
    except LLMUnavailable as exc:
        raise InvoiceVisionError("The model that reads scans is not set up. Set the model in the server settings.") from exc
    except LLMRateLimited as exc:
        _record(client, "RATE_LIMITED", None, started, len(pages))
        raise InvoiceVisionError("The reading service is busy or its allowance is used up. Try this scan again in a few minutes.") from exc
    except LLMError as exc:
        _record(client, "ERROR", None, started, len(pages))
        raise InvoiceVisionError(f"The scan could not be read: {exc}") from exc
    _record(client, "OK", reply, started, len(pages))
    try:
        fields = json.loads(reply.text)
    except ValueError as exc:
        raise InvoiceVisionError("The scan was read, but the reply was not understandable.") from exc
    if not isinstance(fields, dict):
        raise InvoiceVisionError("The scan was read, but the reply was not understandable.")
    return reading_from_fields(fields)


def _record(client, outcome, response, started, pages) -> None:
    """Counts and tokens only, for the platform owner's usage page; never the images or what was read."""
    record(
        purpose="SCAN",
        outcome=outcome,
        response=response,
        firm_id=getattr(client, "firm_id", None),
        client_id=getattr(client, "pk", None),
        latency_ms=int((time.monotonic() - started) * 1000),
        pages=pages,
    )
