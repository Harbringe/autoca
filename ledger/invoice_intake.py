"""An invoice file in, a reading out, and what happens to it.

Upload turns a PDF into a ``Document`` (the evidence, registered with every other file) and an ``InvoiceReading`` (what it
appears to say, with the arithmetic that proves or faults it). Nothing is booked from here. A person books it, which is the
ordinary purchase or sales voucher with the file attached (``note_booked`` then closes the reading), or attaches the file to
a bill that was booked by hand first, or sets it aside. Until then the reading is an open item, so a file cannot sit unseen.

When the file is certain (``try_auto_book``) the system books it itself as an ordinary bill that a person can change, and
settles it against its bank payment if exactly one matches. When anything is not certain it books nothing and says why.

A scan or photo has no text layer: it is read by the vision model when that is switched on, and proved by the same
arithmetic; otherwise the reading carries the reason.
"""

from __future__ import annotations

import datetime
import json
import re
from dataclasses import asdict

from django.core.exceptions import PermissionDenied
from django.db import IntegrityError, transaction
from django.utils import timezone

from banking.scan import render_pages
from classify.models import CRYPTO_PURPOSE, Party
from core.access import require_posting_rights
from core.crypto import blind_index, decrypt_text_for_firm, encrypt_for_firm
from core.identity import invoice_key, normalise_gstin
from core.rbac import require_permission
from documents.models import Document, DocumentKind, DocumentStatus, PipelineTier
from integrations import debug_archive, files
from integrations.pdf.base import PdfExtractionError, PdfPasswordIncorrect, PdfPasswordRequired
from integrations.registry import get_llm, get_storage
from ledger import bill_names, invoice_fill, invoice_vision, line_counts
from ledger.audit import PARTY_FIELDS, record_master_change, snapshot
from ledger.invoice_reader import Check, read_invoice
from ledger.models import Bill, BillKind, InvoiceReading, ReadingStatus
from ledger.openings import adopt_imported_party_ledgers

PAYLOAD_PURPOSE = "ledger.invoice_reading"
MAX_INVOICE_BYTES = 15 * 1024 * 1024
MAX_INVOICE_PAGES = 30


class IntakeError(ValueError):
    """The file or the request cannot be taken as an invoice. The message says what to do."""


def _document_kind(kind: str) -> str:
    if not kind:
        return DocumentKind.OTHER
    return DocumentKind.PURCHASE_INVOICE if kind == BillKind.PURCHASE else DocumentKind.SALES_INVOICE


def own_gstins(client) -> set[str]:
    """The GSTINs the client is registered under, which is how a file is told to be its purchase or its sale."""
    from gst.models import GstRegistration

    return {
        r.gstin for r in GstRegistration.objects.filter(firm_id=client.firm_id, client=client, is_active=True) if r.gstin
    }


def detect_kind(client, parsed) -> tuple[str, str]:
    """Whether the file is the client's purchase or sale, and if not known, why not (in words for the alert).

    The client is the buyer on a purchase and the issuer on a sale, so it is decided by which printed GSTIN is the client's
    own. Never guessed: with no registration on record, or no GSTIN of the client's on the file, or the page not saying who
    is who, the kind is left blank for a person to say.
    """
    own = own_gstins(client)
    if not own:
        return "", (
            "This client's own GSTIN is not on record, so the file could not be told as a purchase or a sale. "
            "Add it under GST, or say which this is."
        )
    supplier, buyer = parsed.supplier_gstin, parsed.buyer_gstin
    if supplier in own and buyer in own:
        return "", "Both GSTINs on this invoice are the client's own. Say whether it is a purchase or a sale."
    if supplier in own:
        return BillKind.SALES, ""
    if buyer in own:
        return BillKind.PURCHASE, ""
    if any(g in own for g in parsed.gstins):
        return "", "The client's GSTIN is on this file but it is not clear who issued it. Say whether it is a purchase or a sale."
    return "", (
        "None of the GSTINs on this invoice is the client's own. Check it is the right client, "
        "then say whether it is a purchase or a sale."
    )


def _confirmed_batches(client, party, limit: int = 40) -> list[list[dict]]:
    """The lines a person confirmed on this party's earlier invoices, newest first."""
    batches = []
    readings = InvoiceReading.objects.filter(firm_id=client.firm_id, client=client, bill__party=party).order_by("-created_at")[:limit]
    for earlier in readings:
        lines = [i for i in fields_of(earlier).get("items", []) if i.get("confirmed")]
        if lines:
            batches.append(lines)
    return batches


def _remembered_lines(client, parsed, kind: str) -> list[dict]:
    """The invoice's lines with the party's usual description, HSN, unit and quantity filled in where the page left them blank,
    and each product named as the client's list has it."""
    from ledger import item_ledgers, item_memory
    from ledger.item_names import tidy

    gstin = _counterparty_gstin(kind, parsed.supplier_gstin, parsed.buyer_gstin) if kind else ""
    party = None
    if gstin:
        party = Party.objects.filter(
            firm_id=client.firm_id, client=client, gstin_hash=blind_index(normalise_gstin(gstin), client.firm_id, CRYPTO_PURPOSE)
        ).first()
    products = item_memory.learn(_confirmed_batches(client, party)) if party is not None else []
    lines = item_memory.apply(parsed.items, products)
    find = item_ledgers.Finder(client)
    listed, before = invoice_fill.known_products(client), invoice_fill.known_lines(client)
    ours = list(dict.fromkeys(item.name if (item := find(name)) is not None else name for name in listed))
    for line in lines:
        if line.get("description") and (spelled := invoice_fill.as_listed(line["description"], listed)) != line["description"]:
            line["read_description"] = line.get("read_description") or line["description"]
            line["description"] = spelled
        if kind == BillKind.SALES:
            _settle_product(client, parsed, line, ours, find)
        # A product on the client's list goes by its name there; any other gets the tidy one. What was printed stays beside it.
        if line.get("description") and not line.get("remembered"):
            known = find(line["description"])
            line["description"] = known.name if known is not None else tidy(line["description"]).name[:200]
        known = find(line.get("description", ""))
        bought = before.get(tidy(line.get("description", "")).name)
        line_counts.unit_by_price(line, bought)
        if line_counts.unit_of(line.get("unit", "")) == "dabba" and "items" not in parsed.unsure:
            parsed.unsure.append("items")
        if wrong := line_counts.settle(line, (known.packs_per_unit if known is not None else None) or (bought or {}).get("per_box")):
            parsed.details["line_note"] = " ".join(filter(None, [parsed.details.get("line_note"), wrong]))
            if "items" not in parsed.unsure:
                parsed.unsure.append("items")
    line_counts.one_stray_unit(lines)
    if kind == BillKind.SALES:
        for wrong in dict.fromkeys(filter(None, (line_counts.size_by_price(line, before) for line in lines))):
            parsed.checks.append(Check("size_price", False, wrong))
    return lines


def _settle_product(client, parsed, line: dict, ours: list[str], find) -> None:
    """A handwritten line that fits two of the client's products alike goes to the one its price points to, by what they cost at the time;
    failing that, it is asked."""
    from ledger.item_names import parts, tidy

    known = find(line.get("description", ""))
    chosen = known.name if known is not None else line.get("description", "")
    fits = invoice_fill.alike_products(line.get("as_written", ""), chosen, ours) if chosen in ours else [chosen]
    if len(fits) < 2:
        return
    if "items" not in parsed.unsure:
        parsed.unsure.append("items")
    before = invoice_fill.known_lines(client, around=parsed.invoice_date) if parsed.invoice_date else {}
    if right := line_counts.which_product(line, {name: before.get(tidy(name).name) for name in fits}):
        line["description"] = right
        said = f"{tidy(right).name} was chosen by its price: the bill does not say which product it is."
        if said not in (noted := parsed.details.get("line_note") or ""):
            parsed.details["line_note"] = " ".join(filter(None, [noted, said]))
        return
    # The product without its size and packing, unless that leaves two of them the same.
    short = [parts(name).product for name in fits]
    names = short if len(set(short)) == len(short) else [tidy(name).name for name in fits]
    said = f"{parts(fits[0]).size}: the bill does not say which product it is. It could be {', '.join(names[:-1])} or {names[-1]}. Choose the right one."
    if all(check.detail != said for check in parsed.checks):
        parsed.checks.append(Check("product_choice", False, said))


def confirm_items(document, items: list[dict]) -> None:
    """Keep the lines a person confirmed with the invoice's reading, so the next invoice from this party can be filled from them."""
    if not items:
        return
    reading = InvoiceReading.objects.filter(document=document).first()
    if reading is None:
        return
    fields = fields_of(reading)
    if not fields:
        return
    fields["items"] = [{**item, "confirmed": True} for item in items]
    reading.payload_enc = encrypt_for_firm(json.dumps(fields), reading.firm_id, PAYLOAD_PURPOSE)
    reading.save(update_fields=["payload_enc"])


#: Words too common to say that two names are the same business.
_COMMON_WORDS = frozenset("traders trading enterprises enterprise stores store agency agencies brothers sons kirana".split())


def is_the_client(client, name: str) -> bool:
    """Whether a printed name has a telling word of the client's name or trade name."""
    from core.names import tokens

    said = tokens(name) - _COMMON_WORDS
    return any(said & (tokens(known) - _COMMON_WORDS) for known in (client.name, getattr(client, "trade_name", "")))


def seat_the_head_name(client, parsed) -> None:
    """A lone name the page addresses to nobody is who wrote the bill, so it is moved to the seller and marked to check.

    Only when the reader said the page writes nothing before it (no "To", no "M/s"), there is no seller, and the name is not
    the client's own.
    """
    if parsed.buyer_label != "" or parsed.supplier_name or not parsed.buyer_name or parsed.buyer_gstin:
        return
    if parsed.details.get("document_type") == "tax_invoice" or is_the_client(client, parsed.buyer_name):
        return
    if parsed.supplier_gstin and parsed.supplier_gstin in own_gstins(client):
        return  # the client's own GSTIN says the client wrote it, so the name is the customer
    parsed.supplier_name, parsed.buyer_name = parsed.buyer_name, ""
    parsed.supplier_address, parsed.buyer_address = parsed.buyer_address or parsed.supplier_address, ""
    original = parsed.details.pop("buyer_name_original", "")
    if original:
        parsed.details["supplier_name_original"] = original
    parsed.details["seller_note"] = "Read as the seller: a name at the head of the bill, with no To or M/s before it."
    parsed.unsure = [k for k in parsed.unsure if k not in ("buyer_name", "supplier_name")] + ["supplier_name"]
    if parsed.client_role == "seller":
        parsed.client_role = ""  # the reader's guess that the client wrote it cannot stand beside another name at the head
    parsed.checks.append(Check("seller_from_head", False, "The seller was taken from the name at the head of the bill. Confirm it before booking."))


def check_whose(client, parsed) -> None:
    """A bill from one business to another, neither of them the client, was probably uploaded under the wrong client. Said, not refused."""
    from ledger.name_check import sounds_of

    def telling(name: str) -> set[str]:
        words = [w for w in re.split(r"[\s.,()&/-]+", name or "") if w.lower() not in _COMMON_WORDS | {"pvt", "ltd", "private", "limited", "shri", "shree", "sri"}]
        return {sound for w in words for sound in sounds_of(w) if len(w) > 2}

    ours = telling(client.name) | telling(getattr(client, "trade_name", ""))
    named = (parsed.supplier_name, parsed.buyer_name)
    if not ours or not all(named) or any(ours & telling(n) for n in named):
        return
    if any(g in own_gstins(client) for g in (parsed.supplier_gstin, parsed.buyer_gstin, *parsed.gstins) if g):
        return
    parsed.client_role = ""  # the reader was told the client's name and took a side for it; neither side is
    parsed.checks.append(
        Check(
            "other_client", False,
            f"This bill is from {parsed.supplier_name} to {parsed.buyer_name}, and neither is {client.name}. Check it belongs to this client.",
        )
    )


def suggest_kind(client, parsed) -> dict:
    """What the printed names say, when the GSTINs could not settle it: a suggestion a person confirms, never a decision.

    The client is the issuer on a sale and the one billed on a purchase, so whichever side carries the client's own name
    (written however the document wrote it) is the client. ``own_gstin_guess`` is the GSTIN printed on that side, so the person
    can add it under GST once and have every later file told apart exactly.
    """
    from core.names import same_business

    ours = [n for n in (client.name, getattr(client, "trade_name", "")) if n]
    supplier_is_us = bool(parsed.supplier_name) and any(same_business(n, parsed.supplier_name) for n in ours)
    buyer_is_us = bool(parsed.buyer_name) and any(same_business(n, parsed.buyer_name) for n in ours)
    if not supplier_is_us and not buyer_is_us and parsed.supplier_name and parsed.buyer_name:
        # "Namuna Agency" for Namuna Agencies: one telling word is enough when only one side has it.
        supplier_is_us, buyer_is_us = is_the_client(client, parsed.supplier_name), is_the_client(client, parsed.buyer_name)
    by_name = BillKind.SALES if supplier_is_us and not buyer_is_us else BillKind.PURCHASE if buyer_is_us and not supplier_is_us else ""
    model_said = getattr(parsed, "client_role", "")
    by_model = BillKind.SALES if model_said == "seller" else BillKind.PURCHASE if model_said == "buyer" else ""
    if by_name and by_model and by_name != by_model:
        return {}  # the two disagree: leave it to the person
    kind = by_model or by_name
    # Only a customer is named (the page addresses them "To" or "M/s") and it is not the client: the client wrote this bill.
    only_customer = bool(parsed.buyer_label and parsed.buyer_name and not parsed.supplier_name) and not is_the_client(client, parsed.buyer_name)
    if not kind and only_customer:
        return {
            "kind": BillKind.SALES,
            "why": f"The bill names only a customer (“{parsed.buyer_label} {parsed.buyer_name}”), so it looks like a sale by {client.name}.",
            "own_gstin_guess": parsed.supplier_gstin or "",
        }
    if not kind:
        return {}
    printed = parsed.supplier_gstin if kind == BillKind.SALES else parsed.buyer_gstin
    side = "the issuer" if kind == BillKind.SALES else "the one billed"
    evidence = "The reader and the printed names agree" if by_name and by_model else "The reader judged" if by_model else "The printed names show"
    return {
        "kind": kind,
        "why": f"{evidence} that the client is {side} on this invoice, so it looks like a {'sale' if kind == BillKind.SALES else 'purchase'}.",
        "own_gstin_guess": printed or "",
    }


def _counterparty_gstin(kind: str, supplier: str, buyer: str) -> str:
    """The other party's GSTIN: the supplier's on a purchase, the buyer's on a sale."""
    return supplier if kind == BillKind.PURCHASE else buyer if kind == BillKind.SALES else ""


def _roles(client, gstins: list[str], supplier: str, buyer: str, kind: str) -> tuple[str, str]:
    """Who issued it and who is billed, once the kind is known, when the page did not say which GSTIN is which.

    The client's own GSTIN is the buyer's on a purchase and the issuer's on a sale; the other one is the counterparty.
    """
    own = own_gstins(client)
    others = [g for g in gstins if g not in own]
    ours = [g for g in gstins if g in own]
    if kind == BillKind.PURCHASE:
        supplier = supplier if supplier and supplier not in own else (others[0] if others else "")
        buyer = buyer if buyer in own else (ours[0] if ours else buyer)
    elif kind == BillKind.SALES:
        supplier = supplier if supplier in own else (ours[0] if ours else supplier)
        buyer = buyer if buyer and buyer not in own else (others[0] if others else "")
    return supplier, buyer


def _key_for(client, supplier: str, invoice_no: str) -> str:
    # The books key a purchase on the supplier's GSTIN, and a sale on the client's own, who is the supplier there too.
    return invoice_key(client.firm_id, supplier, invoice_no) if supplier and invoice_no else ""


def _payload_of(parsed, kind: str, suggestion: dict | None = None) -> dict:
    return {
        "suggested_kind": (suggestion or {}).get("kind", ""),
        "kind_reason": (suggestion or {}).get("why", ""),
        "own_gstin_guess": (suggestion or {}).get("own_gstin_guess", ""),
        "supplier_name": parsed.supplier_name,
        "buyer_name": parsed.buyer_name,
        "unsure": parsed.unsure,
        "gstins": parsed.gstins,
        "supplier_gstin": parsed.supplier_gstin,
        "buyer_gstin": parsed.buyer_gstin,
        "counterparty_gstin": _counterparty_gstin(kind, parsed.supplier_gstin, parsed.buyer_gstin),
        "invoice_no": parsed.invoice_no,
        "invoice_date": parsed.invoice_date.isoformat() if parsed.invoice_date else None,
        "taxable_paise": parsed.taxable_paise,
        "cgst_paise": parsed.cgst_paise,
        "sgst_paise": parsed.sgst_paise,
        "igst_paise": parsed.igst_paise,
        "cess_paise": parsed.cess_paise,
        "round_off_paise": parsed.round_off_paise,
        "total_paise": parsed.total_paise,
        "due_date": parsed.due_date.isoformat() if parsed.due_date else None,
        "supplier_address": parsed.supplier_address,
        "supplier_pan": parsed.supplier_pan,
        "buyer_address": parsed.buyer_address,
        "place_of_supply": parsed.place_of_supply,
        "payment_mode": parsed.payment_mode,
        "payment_terms": parsed.payment_terms,
        "currency": parsed.currency,
        "expense_hint": parsed.expense_hint,
        "items": parsed.items,
        "tcs_paise": parsed.tcs_paise,
        "other_charges_paise": parsed.other_charges_paise,
        "discount_paise": parsed.discount_paise,
        "details": parsed.details,
        "name_readings": parsed.name_readings,
        "rejected": parsed.rejected,
        "as_read": parsed.as_read,
    }


def _parse_file(client, data: bytes, loaded, pdf):
    """Read a loaded file into a draft: ``(parsed or None, why it could not be read, which tier read it)``."""
    parsed = None
    unreadable = ""
    tier = PipelineTier.TEXT_LAYER
    # A customer or supplier kept only as a ledger becomes a party too, so the bill is matched to it and not to a second one.
    adopt_imported_party_ledgers(client)
    products = invoice_fill.known_products(client) if invoice_vision.enabled() else []
    if invoice_vision.enabled():
        # With reading by the model switched on, every file is read from its pages, so the whole form fills in (address,
        # due date, lines, how it was paid). A file with a text layer falls back to the plain reader if that fails.
        try:
            parsed = invoice_vision.read_scanned_invoice(
                data, pdf.page_count, get_llm(), client=client, page_images=loaded.images, products=products
            )
            tier = PipelineTier.VISION
            invoice_fill.known_gstins(client, parsed, own_gstins(client))
            bill_names.look_closer(parsed, lambda: loaded.images or render_pages(data, count=1), get_llm(), client=client)
        except invoice_vision.InvoiceVisionError as exc:
            if pdf.has_text_layer:
                parsed = read_invoice(pdf.text)
            else:
                unreadable = str(exc)
    elif pdf.has_text_layer:
        parsed = read_invoice(pdf.text)
    else:
        unreadable = (
            "This looks like a scan or a photo, and reading scans is not switched on. "
            "Key the invoice in by hand; the file stays attached."
        )
    if parsed is not None:
        if invoice_fill.is_own_cash_sale(client, parsed, products, own_gstins(client)):
            invoice_fill.take_as_own_sale(parsed)
            invoice_fill.year_for(parsed)
            invoice_fill.number_for(parsed)
            invoice_fill.number_taken(client, parsed)
            misnamed = invoice_fill.use_known_names(parsed.items, products)
            miscounted = line_counts.count_as_written(parsed.items)
            if (misnamed or miscounted) and "items" not in parsed.unsure:
                parsed.unsure.append("items")
            invoice_fill.rates_from_amounts(parsed.items)
        else:
            seat_the_head_name(client, parsed)
        check_whose(client, parsed)
    return parsed, unreadable, tier


def reread(reading: InvoiceReading, *, membership) -> InvoiceReading:
    """Read an open invoice again from its stored file.

    For a reading made before the reader improved (no lines, no seller or buyer detail), or one the model could not read at
    the time. Only an invoice nobody has booked: a booked bill is changed as a bill. What a person already decided (the
    kind they gave) is kept; everything read is replaced by the new reading.
    """
    require_permission(membership, "journal.approve")
    require_posting_rights(membership, reading.client)
    _open_reading(reading)
    if reading.bill_id is not None:
        raise IntakeError("This invoice is already booked. Change the bill instead.")
    document = reading.document
    if not document.storage_key:
        raise IntakeError("The stored file could not be found, so it cannot be read again. Upload it again.")
    client = reading.client
    try:
        data = get_storage().get(document.storage_key)
        loaded = files.load(data, document.original_filename)
    except PdfExtractionError as exc:
        raise IntakeError(f"This file could not be opened: {exc}") from exc
    except Exception as exc:  # the file store being unreachable is not a reason to lose the reading
        raise IntakeError("The stored file could not be opened just now. Try again in a moment.") from exc

    with debug_archive.trace("invoice-reread", client=client, name=document.original_filename or "invoice") as archive:
        archive.text("extracted.txt", loaded.document.text)
        parsed, unreadable, tier = _parse_file(client, data, loaded, loaded.document)
        if parsed is None:
            reading.unreadable_reason = unreadable
            reading.attention = unreadable[:255]
            reading.save(update_fields=["unreadable_reason", "attention"])
            return reading
        kind = reading.kind
        attention = ""
        suggestion: dict = {}
        if not kind:
            kind, attention = detect_kind(client, parsed)
            if not kind:
                suggestion = suggest_kind(client, parsed)
        if kind:
            parsed.supplier_gstin, parsed.buyer_gstin = _roles(client, parsed.gstins, parsed.supplier_gstin, parsed.buyer_gstin, kind)
        if parsed.items:
            parsed.items = _remembered_lines(client, parsed, kind or suggestion.get("kind", ""))
        if debug_archive.enabled():
            archive.json("kept.json", _payload_of(parsed, kind, suggestion))

    issuer = parsed.supplier_gstin or (parsed.gstins[0] if parsed.gstins else "")
    reading.kind = kind
    reading.proved = parsed.proved
    reading.checks = [asdict(c) for c in parsed.checks]
    reading.payload_enc = encrypt_for_firm(json.dumps(_payload_of(parsed, kind, suggestion)), client.firm_id, PAYLOAD_PURPOSE)
    reading.invoice_key = _key_for(client, issuer, parsed.invoice_no)
    reading.unreadable_reason = ""
    reading.attention = attention[:255]
    reading.save(update_fields=["kind", "proved", "checks", "payload_enc", "invoice_key", "unreadable_reason", "attention"])
    document.pipeline_tier = tier
    document.status = DocumentStatus.PARSED
    document.failure_reason = ""
    document.save(update_fields=["pipeline_tier", "status", "failure_reason"])
    return reading


def read_upload(
    *, client, data: bytes, filename: str, kind: str = "", uploaded_by, password: str | None = None
) -> tuple[InvoiceReading, bool]:
    """Register the file and read it. Returns the reading and whether this file is new.

    ``kind`` is optional: when it is not given the file is told apart by the client's own GSTIN (``detect_kind``).
    """
    if kind and kind not in (BillKind.PURCHASE, BillKind.SALES):
        raise IntakeError("Say whether this is a purchase invoice or a sales invoice, or leave it for the system to tell.")
    if len(data) > MAX_INVOICE_BYTES:
        raise IntakeError("This file is larger than 15 MB. An invoice is a few hundred kilobytes; check it is the right file.")
    digest = Document.digest(data)
    existing = Document.objects.filter(firm_id=client.firm_id, client=client, sha256=digest).first()
    if existing is not None:
        reading = InvoiceReading.objects.filter(firm_id=client.firm_id, document=existing).first()
        if reading is None:
            raise IntakeError("This exact file is already on file as something other than an invoice.")
        return reading, False

    try:
        loaded = files.load(data, filename, password)
    except (PdfPasswordRequired, PdfPasswordIncorrect):
        raise  # said in their own words, with their own code, so the person is asked for the password
    except PdfExtractionError as exc:
        raise IntakeError(str(exc) if isinstance(exc, files.UnsupportedFileError) else f"This file could not be opened: {exc}") from exc
    pdf = loaded.document
    if pdf.page_count > MAX_INVOICE_PAGES:
        raise IntakeError(f"This file has {pdf.page_count} pages; an invoice has a few. Check it is the right file.")

    with debug_archive.trace("invoice", client=client, name=filename) as archive:
        archive.text("extracted.txt", pdf.text)
        parsed, unreadable, tier = _parse_file(client, data, loaded, pdf)

        attention = ""
        chosen = kind
        suggestion: dict = {}
        if parsed is not None and not kind:
            chosen, attention = detect_kind(client, parsed)
            if not chosen:
                suggestion = suggest_kind(client, parsed)
        if parsed is not None and chosen:
            parsed.supplier_gstin, parsed.buyer_gstin = _roles(client, parsed.gstins, parsed.supplier_gstin, parsed.buyer_gstin, chosen)
        if parsed is not None and parsed.items:
            parsed.items = _remembered_lines(client, parsed, chosen or suggestion.get("kind", ""))
        if debug_archive.enabled():
            archive.json(
                "outcome.json",
                {
                    "tier": str(tier),
                    "kind": chosen,
                    "attention": attention,
                    "unreadable": unreadable,
                    "proved": parsed.proved if parsed is not None else None,
                    "checks": [asdict(c) for c in parsed.checks] if parsed is not None else [],
                    "kept": _payload_of(parsed, chosen, suggestion) if parsed is not None else None,
                },
            )

    storage = get_storage()
    key = storage.tenant_key(client.firm_id, "clients", str(client.id), "invoices", f"{digest}.{loaded.extension}")
    storage.put(key, data, content_type=loaded.content_type)

    with transaction.atomic():
        document = Document.objects.create(
            firm_id=client.firm_id,
            client=client,
            kind=_document_kind(chosen),
            original_filename=filename[:255],
            sha256=digest,
            storage_key=key,
            byte_size=len(data),
            page_count=pdf.page_count,
            pipeline_tier=tier if parsed is not None else PipelineTier.UNKNOWN,
            status=DocumentStatus.PARSED if parsed is not None else DocumentStatus.FAILED,
            failure_reason=unreadable[:255],
            uploaded_by=uploaded_by,
        )
        if parsed is None:
            reading = InvoiceReading.objects.create(
                firm_id=client.firm_id, client=client, document=document, kind=chosen,
                unreadable_reason=unreadable, attention=unreadable[:255],
            )
            return reading, True

        issuer = parsed.supplier_gstin or (parsed.gstins[0] if parsed.gstins else "")
        try:
            reading = InvoiceReading.objects.create(
                firm_id=client.firm_id,
                client=client,
                document=document,
                kind=chosen,
                proved=parsed.proved,
                checks=[asdict(c) for c in parsed.checks],
                payload_enc=encrypt_for_firm(json.dumps(_payload_of(parsed, chosen, suggestion)), client.firm_id, PAYLOAD_PURPOSE),
                invoice_key=_key_for(client, issuer, parsed.invoice_no),
                attention=attention[:255],
            )
        except IntegrityError as exc:  # the same file arriving twice at once
            raise IntakeError("This file was uploaded a moment ago by someone else.") from exc
    return reading, True


def fields_of(reading: InvoiceReading) -> dict:
    """What was read, decrypted. Empty for a reading that found nothing."""
    if not reading.payload_enc:
        return {}
    return json.loads(decrypt_text_for_firm(bytes(reading.payload_enc), reading.firm_id, PAYLOAD_PURPOSE))


def party_match(reading: InvoiceReading) -> tuple[Party | None, str]:
    """The client's party this invoice is with, and how it was told: ``gstin``, else what ``invoice_fill.match_party`` says.

    A party found by its name while the bill prints a GSTIN is one whose GSTIN is not on record yet; it is filled in when a person
    books the bill to it.
    """
    fields = fields_of(reading)
    gstin = normalise_gstin(fields.get("counterparty_gstin", ""))
    if gstin:
        party = Party.objects.filter(
            firm_id=reading.firm_id, client=reading.client, gstin_hash=blind_index(gstin, reading.firm_id, CRYPTO_PURPOSE)
        ).first()
        if party is not None:
            return party, "gstin"
    kind = reading.kind or fields.get("suggested_kind", "")
    if not kind:
        return None, ""
    side = "buyer" if kind == BillKind.SALES else "supplier"
    original = (fields.get("details") or {}).get(f"{side}_name_original", "")
    return invoice_fill.match_party(
        reading.client, kind, fields.get(f"{side}_name", ""), original, readings=fields.get("name_readings") or (), gstin=gstin
    )


def suggested_party(reading: InvoiceReading) -> Party | None:
    return party_match(reading)[0]


def matching_bill(reading: InvoiceReading) -> Bill | None:
    """A bill already booked from this very invoice (same supplier GSTIN and number), if it has no file yet."""
    if not reading.invoice_key or reading.status != ReadingStatus.OPEN:
        return None
    return (
        Bill.objects.filter(
            firm_id=reading.firm_id, client=reading.client, kind=reading.kind, invoice_key=reading.invoice_key,
            document__isnull=True, reading__isnull=True,
        )
        .select_related("party")
        .first()
    )


#: How sure a suggested payment is, strongest first. Shown beside the invoice so a person knows what the match rests on.
EVIDENCE_ORDER = ("party", "name", "amount")


def payment_candidates(reading: InvoiceReading, limit: int = 5) -> list[dict]:
    """Bank rows that look like the payment for this invoice, with what the match rests on.

    So the invoice is not an island: a payment of exactly the invoice total, in the right direction and within a sensible
    window of the invoice date, is shown beside it whether or not anyone has placed the row yet, reviewed it, or posted it.
    ``evidence`` says why it is offered: ``party`` (the row is already on this invoice's party), ``name`` (the party's name or
    a confirmed spelling is in the narration) or ``amount`` (only the amount and date agree, so check it). If it was posted
    to a head such as Sales or an expense, booking the invoice would count the same cost or revenue twice, and the payment
    can then be moved onto the party's account (see the To fix list). Only a suggestion: it is never linked on its own.
    """
    import datetime

    from banking.models import StatementTransaction
    from ledger import matching
    from ledger.models import JournalEntry

    fields = fields_of(reading)
    total = fields.get("total_paise")
    if not total or not reading.kind:
        return []
    party = suggested_party(reading)
    column = "debit_paise" if reading.kind == BillKind.PURCHASE else "credit_paise"
    rows = StatementTransaction.objects.filter(
        firm_id=reading.firm_id, bank_account__client=reading.client, **{column: total}
    )
    try:
        invoiced = datetime.date.fromisoformat(fields.get("invoice_date") or "")
    except ValueError:
        invoiced = None
    if invoiced:
        rows = rows.filter(
            value_date__gte=invoiced - datetime.timedelta(days=matching.DAYS_BEFORE),
            value_date__lte=invoiced + datetime.timedelta(days=matching.DAYS_AFTER),
        )
    if party is not None:
        names = matching._names_of(party)
    else:
        counterparty = fields.get("supplier_name") if reading.kind == BillKind.PURCHASE else fields.get("buyer_name")
        names = [n for n in [matching._squash(counterparty or "")] if len(n) >= 4]

    found = []
    for txn in rows.select_related("classification__ledger").order_by("value_date")[:40]:
        classification = getattr(txn, "classification", None)
        if party is not None and classification is not None and classification.party_id == party.pk:
            evidence = "party"
        elif names and matching._says(txn.narration, names):
            evidence = "name"
        else:
            evidence = "amount"
        ledger = classification.ledger if classification else None
        entry = JournalEntry.objects.filter(firm_id=reading.firm_id, source_transaction=txn).first()
        found.append(
            {
                "date": txn.value_date,
                "narration": " ".join((txn.narration or "").split())[:80],
                "posted_to": ledger.name if (ledger and entry) else None,
                "on_party_account": bool(ledger and ledger.is_party_account),
                "entry": entry.pk if entry else None,
                "evidence": evidence,
            }
        )
    found.sort(key=lambda hint: (EVIDENCE_ORDER.index(hint["evidence"]), hint["date"]))
    return found[:limit]


def _open_reading(reading: InvoiceReading) -> None:
    if reading.status != ReadingStatus.OPEN:
        raise IntakeError("This invoice has already been dealt with.")


def attach_to_bill(reading: InvoiceReading, bill: Bill, *, membership) -> InvoiceReading:
    """Say that this file is the invoice behind a bill booked by hand. The bill is not touched; the link is the reading's."""
    require_permission(membership, "journal.approve")
    require_posting_rights(membership, reading.client)
    _open_reading(reading)
    if bill.client_id != reading.client_id or bill.firm_id != reading.firm_id:
        raise IntakeError("That bill belongs to a different client.")
    if bill.kind != reading.kind:
        raise IntakeError("That bill is not the same kind of invoice (purchase or sales).")
    if bill.document_id is not None or InvoiceReading.objects.filter(bill=bill).exists():
        raise IntakeError("That bill already has an invoice file.")
    reading.bill = bill
    reading.status = ReadingStatus.ATTACHED
    reading.decided_by = membership.user
    reading.decided_at = timezone.now()
    reading.save(update_fields=["bill", "status", "decided_by", "decided_at"])
    return reading


def discard(reading: InvoiceReading, *, membership) -> InvoiceReading:
    """Set a reading aside: the file stays on record, and it leaves the open items."""
    require_permission(membership, "journal.approve")
    require_posting_rights(membership, reading.client)
    _open_reading(reading)
    reading.status = ReadingStatus.DISCARDED
    reading.decided_by = membership.user
    reading.decided_at = timezone.now()
    reading.save(update_fields=["status", "decided_by", "decided_at"])
    return reading


def _learn_spelling(reading: InvoiceReading, bill: Bill, user) -> None:
    """A person booked this file to a party: remember how the file spelled it, so the next one is matched outright.

    The name is kept in English letters and as the page writes it in its own script. A GSTIN says who it is by itself: it is put on
    the party if the party has none, and no spelling is needed.
    """
    from ledger import consolidate

    fields = fields_of(reading)
    party = bill.party
    if gstin := normalise_gstin(fields.get("counterparty_gstin", "")):
        digest = blind_index(gstin, reading.firm_id, CRYPTO_PURPOSE)
        if not party.gstin_hash and not Party.objects.filter(firm_id=reading.firm_id, client=reading.client, gstin_hash=digest).exists():
            before = snapshot(party, PARTY_FIELDS)
            party.set_gstin(gstin)
            party.save()
            record_master_change(reading.client, "PARTY", party.pk, "EDITED", label=party.canonical_name, before=before, after=snapshot(party, PARTY_FIELDS), actor=user)
        return
    side = "buyer" if bill.kind == BillKind.SALES else "supplier"
    for name in (fields.get(f"{side}_name", ""), (fields.get("details") or {}).get(f"{side}_name_original", "")):
        consolidate.remember_name(party, name, user=user)


def note_booked(document: Document, bill: Bill, *, user) -> None:
    """A bill was booked with this document: close its reading, if it has one and it was still open."""
    reading = InvoiceReading.objects.filter(firm_id=document.firm_id, document=document).first()
    if reading is None or reading.status != ReadingStatus.OPEN:
        return
    reading.bill = bill
    reading.status = ReadingStatus.BOOKED
    reading.auto_booked = False
    reading.attention = ""
    reading.decided_by = user
    reading.decided_at = timezone.now()
    reading.save(update_fields=["bill", "status", "auto_booked", "attention", "decided_by", "decided_at"])
    _learn_spelling(reading, bill, user)



# ---------------------------------------------------------------------------
# Booking by the system, and the person's way to say what it could not tell
# ---------------------------------------------------------------------------


def _find_or_make_party(client, kind: str, gstin: str, name: str) -> Party:
    """The client's party for this GSTIN, or a new one when there is no party of that name at all.

    What a file says is not trusted to change what the books already know: a party of the same name that has a different
    GSTIN, or none, is never taken over or duplicated here (a person decides which party it is). A party is never invented
    without a name.
    """
    from classify.models import PartyRole

    digest = blind_index(gstin, client.firm_id, CRYPTO_PURPOSE)
    party = Party.objects.filter(firm_id=client.firm_id, client=client, gstin_hash=digest).first()
    if party is not None:
        return party
    if kind == BillKind.SALES:
        raise IntakeError(
            "This customer is not on record yet. A new customer is added by a person, so choose or add the customer and book it."
        )
    from core.names import normalise

    name = normalise(" ".join((name or "").split()))[:255]
    if len(name) < 3:
        raise IntakeError("The party's name could not be read. Choose the party and book it.")
    if Party.objects.filter(firm_id=client.firm_id, client=client, canonical_name__iexact=name).exists():
        raise IntakeError(
            f"{name} is already a party here with a different (or no) GSTIN than the one on this invoice. "
            "Choose which party it is and book it."
        )
    role = PartyRole.VENDOR if kind == BillKind.PURCHASE else PartyRole.CUSTOMER
    party = Party(firm_id=client.firm_id, client=client, canonical_name=name, role=role)
    party.set_gstin(gstin)
    party.save()
    return party


def _why_not(reading: InvoiceReading, membership) -> str:
    """Why this reading is not booked by the system, or blank when it is safe to. Plain words for the alert."""
    if not reading.kind:
        return reading.attention or "Say whether this is a purchase or a sale."
    if not reading.proved:
        return "The figures on this invoice do not add up, so it was not booked. Check them and book it."
    try:
        require_permission(membership, "journal.approve")
        require_posting_rights(membership, reading.client)
    except PermissionDenied:
        return "Waiting for someone who may approve entries to book this."
    return ""


def try_auto_book(reading: InvoiceReading, *, membership) -> InvoiceReading:
    """Book the invoice if everything is certain: the kind, the proof, the party, the books open for its date.

    The result is an ordinary bill, with the file attached, that a person can change (``billing.revise``) like any other.
    When anything is not certain nothing is booked and the reading says why in ``attention``, which is also what the alert
    shows, so staff deal with exactly that and nothing else.
    """
    if reading.status != ReadingStatus.OPEN or reading.unreadable_reason:
        return reading
    reason = _why_not(reading, membership)
    if not reason:
        reason = _book(reading, membership)
    if reason != reading.attention:
        reading.attention = reason[:255]
        reading.save(update_fields=["attention"])
    return reading


def _book(reading: InvoiceReading, membership) -> str:
    from ledger import bill_records, billing, consolidate

    client = reading.client
    fields = fields_of(reading)
    purchase = reading.kind == BillKind.PURCHASE
    gstin = normalise_gstin(fields.get("counterparty_gstin", ""))
    if not gstin:
        return f"No GSTIN was found for the {'supplier' if purchase else 'customer'}. Choose the party and book it."
    name = fields.get("supplier_name") if purchase else fields.get("buyer_name")
    own = (fields.get("buyer_gstin") if purchase else fields.get("supplier_gstin")) or ""
    document = reading.document
    try:
        with transaction.atomic():
            party = _find_or_make_party(client, reading.kind, gstin, name)
            if purchase and party.tds_section:
                raise IntakeError(
                    f"TDS (section {party.tds_section}) normally applies to {party.canonical_name}. "
                    "Enter the amount deducted and book it."
                )
            charged = (fields.get("other_charges_paise") or 0) + (fields.get("tcs_paise") or 0)
            if not purchase and charged:
                raise IntakeError(
                    f"The bill charges Rs {charged / 100:,.2f} of freight, TCS or other charges outside its value. "
                    "On a sale they are part of the value before GST: check it and book it."
                )
            if purchase and party.rcm_default:
                raise IntakeError(
                    f"Reverse charge applies to {party.canonical_name}. Confirm the tax treatment and book it."
                )
            head = billing.standard_ledger(client, "Purchases" if purchase else "Sales")
            data = billing.BillInput(
                reference=fields["invoice_no"],
                bill_date=datetime.date.fromisoformat(fields["invoice_date"]),
                narration=f"Booked automatically from {document.original_filename or 'the uploaded invoice'}. Check it; change it if it is wrong.",
                document=document,
                own_gstin=own,
                cgst=fields.get("cgst_paise", 0),
                sgst=fields.get("sgst_paise", 0),
                igst=fields.get("igst_paise", 0),
                cess=fields.get("cess_paise", 0),
                round_off=fields.get("round_off_paise", 0),
                # Printed outside the taxable value and owed to the supplier all the same; booked so the bill is the invoice's total.
                tcs=fields.get("tcs_paise", 0) if purchase else 0,
                other_charges=fields.get("other_charges_paise", 0) if purchase else 0,
            )
            post = billing.post_purchase if purchase else billing.post_sales
            heads = [(head, fields["taxable_paise"])]
            try:
                # Each line to a ledger and a stock item of its own, when the lines add up to the taxable value exactly;
                # otherwise the one general head, as before.
                from ledger import item_ledgers

                heads = item_ledgers.heads_from_items(
                    client, reading.kind, list(fields.get("items") or []), fields["taxable_paise"]
                )
            except billing.BillingError:
                pass
            bill = post(client, party, heads, data, membership=membership)
            note_booked(document, bill, user=membership.user)
            bill_records.save(bill, fields.get("items"), bill_records.details_from_reading(fields))
            InvoiceReading.objects.filter(pk=reading.pk).update(auto_booked=True, attention="")
    except (billing.BillingError, IntakeError, PermissionDenied) as exc:
        return str(exc)
    reading.refresh_from_db()
    settle_payment(bill)
    consolidate.run(client, actor=membership.user)
    return ""


def settle_payment(bill: Bill) -> bool:
    """Match the bill to its payment when exactly one bank payment on the party's account is for exactly its total.

    Two cases, both only when unambiguous: a payment on the party's account with nothing allocated yet, and money a person
    held on account or as an advance because the invoice had not arrived (it is applied now that it has). Two payments of
    the same amount, a payment posted to some other head, or one inside signed-off books are left for a person; the screen
    shows the payment beside the invoice. A payment that comes *after* the invoice is settled by the person who approves
    it, with this bill proposed (``ledger.settlement``): that decision is deliberately never automatic.
    """
    from ledger import billing, editing
    from ledger.models import AllocationKind, BillAllocation, JournalLine

    lines = (
        JournalLine.objects.filter(
            firm_id=bill.firm_id, entry__client_id=bill.client_id, party_id=bill.party_id,
            entry__source_transaction__isnull=False,
        )
        .exclude(direction=bill.direction)
        .select_related("entry")
    )
    free = [line for line in lines if billing.line_unallocated(line) == bill.total_paise]
    held = list(
        BillAllocation.objects.filter(
            firm_id=bill.firm_id, client_id=bill.client_id, bill__isnull=True,
            kind__in=(AllocationKind.ON_ACCOUNT, AllocationKind.ADVANCE),
            line__party_id=bill.party_id, line__entry__source_transaction__isnull=False,
            amount_paise=bill.total_paise,
        )
        .exclude(line__direction=bill.direction)
        .select_related("line__entry")
    )
    if len(free) + len(held) == 0:
        # Nothing on the party's account yet: look for a bank row not placed or posted that is plainly this payment.
        from ledger import matching

        return matching.match_bill(bill)
    if len(free) + len(held) != 1:
        return False
    try:
        with transaction.atomic():
            if free:
                editing.require_editable(free[0].entry)
                billing.allocate(free[0], amount_paise=bill.total_paise, bill=bill)
            else:
                editing.require_editable(held[0].line.entry)
                billing.apply_unapplied(held[0], bill, amount_paise=bill.total_paise)
    except (billing.BillingError, editing.EntryLockedError, ValueError):
        return False
    return True


def say_kind(reading: InvoiceReading, kind: str, *, membership) -> InvoiceReading:
    """A person says whether this file is a purchase or a sale. The system then tries to book it as usual."""
    require_permission(membership, "journal.approve")
    require_posting_rights(membership, reading.client)
    _open_reading(reading)
    if kind not in (BillKind.PURCHASE, BillKind.SALES):
        raise IntakeError("Say whether this is a purchase invoice or a sales invoice.")
    client = reading.client
    fields = fields_of(reading)
    if not fields:
        raise IntakeError("Nothing could be read from this file, so there is nothing to book from it. Key the invoice in by hand.")
    supplier, buyer = _roles(client, fields.get("gstins", []), fields.get("supplier_gstin", ""), fields.get("buyer_gstin", ""), kind)
    fields.update(supplier_gstin=supplier, buyer_gstin=buyer, counterparty_gstin=_counterparty_gstin(kind, supplier, buyer))
    reading.kind = kind
    reading.attention = ""
    reading.payload_enc = encrypt_for_firm(json.dumps(fields), reading.firm_id, PAYLOAD_PURPOSE)
    reading.invoice_key = _key_for(client, supplier, fields.get("invoice_no", ""))
    reading.save(update_fields=["kind", "attention", "payload_enc", "invoice_key"])
    Document.objects.filter(pk=reading.document_id).update(kind=_document_kind(kind))
    return try_auto_book(reading, membership=membership)


@transaction.atomic
def delete_reading(reading: InvoiceReading, *, membership, with_bill: bool = False, release_payments: bool = False) -> None:
    """Delete an uploaded invoice for good: the reading, the stored file, and (only if asked) the bill booked from it.

    An invoice nobody has booked, or set aside, simply goes. One that is booked is not deleted from under its bill: say
    ``with_bill`` and the bill and its voucher are removed first, by the same rules as removing a bill (nothing settled
    against it, books not signed off), and nothing changes if that is refused.
    """
    from django.db.models import ProtectedError

    from ledger import billing

    require_permission(membership, "journal.approve")
    require_posting_rights(membership, reading.client)
    if reading.bill_id is not None:
        if not with_bill:
            raise IntakeError(
                f"This invoice is booked as {reading.bill.reference!r}. Delete it together with its bill, or remove the bill first."
            )
        billing.remove_bill(
            reading.bill, membership=membership, note="The uploaded invoice was deleted.", release_payments=release_payments
        )
        reading.refresh_from_db()
    document = reading.document
    key = document.storage_key
    try:
        reading.delete()
        document.delete()
    except ProtectedError as exc:
        raise IntakeError("This invoice is still referred to by something in the books, so it cannot be deleted.") from exc
    if key:
        storage = get_storage()
        transaction.on_commit(lambda: storage.delete(key))
