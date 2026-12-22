"""The place of supply of a sale or credit note, for the GSTR-1.

Read in this order: what a person set (``BillSupplyDetail``); what the invoice file it was booked from says; the client's own
state where only CGST and SGST were charged (that tax is charged only in the state of supply); the buyer's GSTIN. An inter-state
sale to an unregistered buyer often has none of these, and is left blank to be asked for, never guessed.
"""

from __future__ import annotations

from ledger.gst_states import state_code
from ledger.invoice_intake import fields_of
from ledger.models import Bill, BillSupplyDetail, InvoiceReading


def places_of_supply(client, bills: list[Bill], seller_state: str) -> dict:
    """``{bill id: two-digit state code, or ""}``."""
    ids = [b.pk for b in bills]
    scope = {"firm_id": client.firm_id, "client": client, "bill_id__in": ids}
    saved = dict(BillSupplyDetail.objects.filter(**scope).values_list("bill_id", "place_of_supply"))
    printed = {}
    for reading in InvoiceReading.objects.filter(**scope):
        fields = fields_of(reading)
        printed[reading.bill_id] = state_code(fields.get("place_of_supply", "")) or state_code(fields.get("buyer_state_code", ""))
    out = {}
    for bill in bills:
        in_state = not bill.igst_paise and bool(bill.cgst_paise or bill.sgst_paise)
        out[bill.pk] = (
            saved.get(bill.pk)
            or printed.get(bill.pk)
            or (seller_state if in_state else "")
            or state_code((bill.party.gstin or "")[:2])
        )
    return out


def conflict(bill: Bill, place: str, seller_state: str) -> str:
    """Words for a place of supply the tax on the bill contradicts, or ""."""
    if not place or not seller_state:
        return ""
    if bill.igst_paise and place == seller_state:
        return f"{bill.reference}: IGST is charged, but the place of supply is the client's own state."
    if not bill.igst_paise and (bill.cgst_paise or bill.sgst_paise) and place != seller_state:
        return f"{bill.reference}: CGST and SGST are charged, but the place of supply is another state."
    return ""
