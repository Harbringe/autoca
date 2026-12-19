"""A bill's item lines and its other details, kept as records of their own.

``save`` is called by everything that books a bill from a form or a file, so a typed bill and an uploaded one are kept alike.
``lines_of`` / ``lines_for`` are how everything else reads the lines: the stored ones, or, for a bill booked before they were
stored (or a file attached to one later), the lines in the invoice's reading. The figures are the ones the bill prints; what was
posted is in the journal.
"""

from __future__ import annotations

import json
from decimal import Decimal, InvalidOperation

from core.crypto import decrypt_text_for_firm, encrypt_for_firm
from ledger.item_names import parts
from ledger.models import Bill, BillDetail, BillLine, InvoiceReading

PRIVATE_PURPOSE = "ledger.bill_detail"

LINE_TEXT = (
    "description", "read_description", "item_code", "pack_size", "packing", "per_box", "batch_no", "hsn_sac", "boxes", "pieces", "weight", "quantity", "unit",
)
LINE_MONEY = ("rate_paise", "discount_paise", "amount_paise", "cgst_paise", "sgst_paise", "igst_paise", "total_paise")

#: Details with a column of their own.
DETAIL_TEXT = (
    "document_type", "place_of_supply", "currency", "payment_mode", "payment_terms", "transport_name", "transport_mode", "vehicle_no",
    "lr_no", "do_no", "broker", "po_number", "po_date", "eway_bill_no", "irn", "ack_no", "ack_date", "amount_in_words", "notes",
)
DETAIL_MONEY = ("discount_paise", "freight_paise", "hamali_paise", "insurance_paise", "other_charges_paise", "tcs_paise")
#: Who and where: personal, so kept encrypted together. With the most characters each may have.
DETAIL_PRIVATE = {
    "supplier_name": 200, "supplier_name_original": 200, "supplier_gstin": 15, "supplier_pan": 10, "supplier_address": 500,
    "supplier_state_code": 2, "supplier_phone": 60, "supplier_email": 120, "supplier_fssai": 20,
    "buyer_name": 200, "buyer_name_original": 200, "buyer_gstin": 15, "buyer_pan": 10, "buyer_address": 500,
    "buyer_state_code": 2, "buyer_fssai": 20,
    "ship_to_name": 200, "ship_to_address": 500, "contact_person": 120,
    "bank_name": 120, "bank_account_no": 40, "bank_ifsc": 11,
}


def text_limits() -> dict[str, int]:
    """Every text detail and how long it may be, for the request's own check."""
    return {name: BillDetail._meta.get_field(name).max_length for name in DETAIL_TEXT} | DETAIL_PRIVATE


def _rate(value) -> Decimal | None:
    try:
        rate = Decimal(str(value))
    except (InvalidOperation, ValueError):
        return None
    return rate if rate.is_finite() and 0 <= rate <= 100 else None


def save(bill: Bill, items: list[dict] | None, details: dict | None) -> None:
    """Keep the bill's lines and details. ``None`` for either is "not said": nothing is stored for it."""
    if items:
        from ledger.item_ledgers import Finder

        find = Finder(bill.client)
        rows = []
        for line in items:
            values = {name: str(line.get(name) or "").strip() for name in LINE_TEXT}
            if not values["description"]:
                continue
            values = {name: text[: BillLine._meta.get_field(name).max_length] for name, text in values.items()}
            item = find(values["description"])
            rows.append(
                BillLine(
                    firm_id=bill.firm_id, client_id=bill.client_id, bill=bill, stock_item=item, position=len(rows),
                    gst_rate=_rate(line.get("gst_rate")), **values, **{name: line.get(name) for name in LINE_MONEY},
                )
            )
        BillLine.objects.bulk_create(rows)
    if details:
        limits = text_limits()
        text = {name: str(details.get(name) or "").strip()[:limit] for name, limit in limits.items()}
        money = {name: details.get(name) or None for name in DETAIL_MONEY}
        private = {name: text[name] for name in DETAIL_PRIVATE if text[name]}
        if any(text.values()) or any(money.values()):
            BillDetail.objects.create(
                firm_id=bill.firm_id, client_id=bill.client_id, bill=bill,
                **{name: text[name] for name in DETAIL_TEXT}, **money,
                private_enc=encrypt_for_firm(json.dumps(private), bill.firm_id, PRIVATE_PURPOSE) if private else None,
            )


def details_from_reading(fields: dict) -> dict:
    """The details in an invoice's reading, under the names a bill keeps them by."""
    read = fields.get("details") or {}
    out = {name: fields.get(name) or read.get(name) or "" for name in (*DETAIL_TEXT, *DETAIL_PRIVATE)}
    try:
        freight = int(read.get("freight_paise") or 0)
    except ValueError:
        freight = 0
    out |= {
        "discount_paise": fields.get("discount_paise"), "tcs_paise": fields.get("tcs_paise"), "freight_paise": freight,
        "other_charges_paise": max(0, (fields.get("other_charges_paise") or 0) - freight),
    }
    return {name: value for name, value in out.items() if value}


def _as_dict(line: BillLine) -> dict:
    return {
        **{name: getattr(line, name) for name in (*LINE_TEXT, *LINE_MONEY)},
        "gst_rate": float(line.gst_rate) if line.gst_rate is not None else None,
        "product": parts(line.description).product,
        "stock_item": line.stock_item_id,
        "stock_item_name": line.stock_item.name if line.stock_item_id else "",
    }


def lines_for(client, bills: list[Bill]) -> dict:
    """``{bill id: its lines}`` for many bills in two queries. A bill with none has no entry."""
    from ledger.invoice_intake import fields_of

    wanted = [b.pk for b in bills]
    out: dict = {}
    for line in BillLine.objects.filter(firm_id=client.firm_id, client=client, bill_id__in=wanted).select_related("stock_item").order_by("position"):
        out.setdefault(line.bill_id, []).append(_as_dict(line))
    without = [pk for pk in wanted if pk not in out]
    for reading in InvoiceReading.objects.filter(firm_id=client.firm_id, client=client, bill_id__in=without):
        lines = fields_of(reading).get("items") or []
        if lines:
            out[reading.bill_id] = lines
    return out


def lines_of(bill: Bill) -> list[dict]:
    return lines_for(bill.client, [bill]).get(bill.pk, [])


def stored_details(bill: Bill) -> dict:
    """Every detail kept for the bill, the encrypted ones opened; empty when it has none."""
    detail = BillDetail.objects.filter(bill_id=bill.pk, firm_id=bill.firm_id).first()
    if detail is None:
        return {}
    out = {name: getattr(detail, name) for name in (*DETAIL_TEXT, *DETAIL_MONEY)}
    if detail.private_enc:
        out |= json.loads(decrypt_text_for_firm(bytes(detail.private_enc), detail.firm_id, PRIVATE_PURPOSE))
    return {name: value for name, value in out.items() if value}


def details_of(bill: Bill) -> dict:
    """The bill's details, from its record or, before there was one, from its invoice's reading."""
    from ledger.invoice_intake import fields_of

    kept = stored_details(bill)
    if kept:
        return kept
    reading = InvoiceReading.objects.filter(firm_id=bill.firm_id, bill_id=bill.pk).first()
    return details_from_reading(fields_of(reading)) if reading is not None else {}
