"""What kind of supply each sale is, and so which table of the GSTR-1 and which row of the GSTR-3B it belongs in.

One rule for both returns, so they cannot disagree. A person says the kind (``BillSupplyDetail``); nothing here guesses it, and what is
said is refused when the tax on the bill contradicts it.
"""

from __future__ import annotations

import copy
import re
from decimal import Decimal

from core.identifiers import gstin_check_character, is_valid_gstin
from ledger.models import Bill, BillKind, BillSupplyDetail, ECommerceRole, SupplyType

EXPORTS = (SupplyType.EXPORT_PAID, SupplyType.EXPORT_UNPAID)
SEZ = (SupplyType.SEZ_PAID, SupplyType.SEZ_UNPAID)
UNPAID = (SupplyType.EXPORT_UNPAID, SupplyType.SEZ_UNPAID)
UNTAXED = (SupplyType.NIL_RATED, SupplyType.EXEMPT, SupplyType.NON_GST)
#: The portal's invoice type, for what is listed with the registered buyers' invoices.
INVOICE_TYPE = {SupplyType.SEZ_PAID: "SEWP", SupplyType.SEZ_UNPAID: "SEWOP", SupplyType.DEEMED_EXPORT: "DE"}

#: The rows of the GSTR-3B a sale can fall in. UNTOLD: no tax, and nobody has said why.
TAXED, ZERO_RATED, NIL_EXEMPT, NON_GST, REVERSE, BY_OPERATOR, AS_OPERATOR, UNTOLD = (
    "taxed", "zero_rated", "nil_exempt", "non_gst", "buyer_pays", "by_operator", "as_operator", "untold",
)


#: The GSTIN an operator collects TCS under has a C where others have a Z.
_OPERATOR_GSTIN = re.compile(r"^\d{2}[A-Z]{5}\d{4}[A-Z][0-9A-Z]C[0-9A-Z]$")


def _valid(gstin: str) -> bool:
    return is_valid_gstin(gstin) or (bool(_OPERATOR_GSTIN.match(gstin)) and gstin_check_character(gstin[:14]) == gstin[14])


def details_for(client, bills) -> dict:
    """``{bill id: what a person said of it}``."""
    ids = [b.pk for b in bills]
    return {d.bill_id: d for d in BillSupplyDetail.objects.filter(firm_id=client.firm_id, client=client, bill_id__in=ids)}


def _tax(bill: Bill) -> int:
    return bill.igst_paise + bill.cgst_paise + bill.sgst_paise + bill.cess_paise


def row_of(bill: Bill, said: BillSupplyDetail | None) -> str:
    """The GSTR-3B row."""
    kind, role = (said.supply_type, said.ecommerce) if said else ("", "")
    if role == ECommerceRole.OPERATOR_PAYS:
        return BY_OPERATOR
    if role == ECommerceRole.AS_OPERATOR:
        return AS_OPERATOR
    if kind in EXPORTS or kind in SEZ:
        return ZERO_RATED
    if kind in (SupplyType.NIL_RATED, SupplyType.EXEMPT):
        return NIL_EXEMPT
    if kind == SupplyType.NON_GST:
        return NON_GST
    if kind == SupplyType.REVERSE_CHARGE:
        return REVERSE
    return TAXED if _tax(bill) else UNTOLD


def note_of(bill: Bill, said: BillSupplyDetail | None) -> str:
    """"C" for a credit note, "D" for a debit note to the customer, "" for an invoice."""
    if bill.kind == BillKind.CREDIT_NOTE:
        return "C"
    return "D" if said and said.is_debit_note else ""


def with_buyers_tax(bill: Bill, said: BillSupplyDetail, place: str, seller_state: str) -> Bill:
    """A copy, never saved, of a reverse-charge bill with the tax the buyer pays on it, as the return lists it."""
    out = copy.copy(bill)
    tax = round(bill.taxable_paise * (said.buyer_rate or Decimal(0)) / 100)
    if place and seller_state and place == seller_state:
        out.cgst_paise, out.sgst_paise = tax // 2, tax - tax // 2
    else:
        out.igst_paise = tax
    return out


#: What the e-invoice of a sale also says, so it is not changed here while the e-invoice stands.
ON_THE_EINVOICE = {"supply_type", "is_debit_note", "buyer_rate", "ecommerce", "ecommerce_gstin"}


def registered_among(bills) -> list[str]:
    """The numbers of those whose e-invoice stands."""
    from gst.models import GstEDocument

    made = GstEDocument.objects.filter(bill__in=[b.pk for b in bills], irn_cancelled_at=None).exclude(irn="")
    return sorted(made.values_list("bill__reference", flat=True))


def problem(bill: Bill, said: BillSupplyDetail) -> str:
    """Words for what is said of a bill that the bill itself contradicts, or ""."""
    kind, name = said.supply_type, bill.reference
    label = str(SupplyType(kind).label) if kind else ""
    registered, in_state, igst = bool(bill.party.gstin), bool(bill.cgst_paise or bill.sgst_paise), bool(bill.igst_paise)
    if said.is_debit_note and bill.kind != BillKind.SALES:
        return f"{name}: a debit note to a customer is booked as a sale, and this is a credit note."
    if (kind in SEZ or kind in (SupplyType.DEEMED_EXPORT, SupplyType.REVERSE_CHARGE)) and not registered:
        return f"{name}: “{label}” needs the buyer's GSTIN, and {bill.party.canonical_name} has none."
    if kind in EXPORTS and registered:
        return f"{name}: “{label}” is to a buyer abroad, but {bill.party.canonical_name} has an Indian GSTIN."
    if kind in (SupplyType.EXPORT_PAID, SupplyType.SEZ_PAID) and (in_state or not igst):
        return f"{name}: “{label}” carries IGST and no other GST, which is not so on this bill."
    if (kind in UNPAID or kind in UNTAXED or kind == SupplyType.REVERSE_CHARGE) and _tax(bill):
        return f"{name}: “{label}” carries no tax, but GST is charged on this bill."
    if kind == SupplyType.DEEMED_EXPORT and not _tax(bill):
        return f"{name}: “{label}” carries tax, and this bill has none."
    if kind == SupplyType.REVERSE_CHARGE and not said.buyer_rate:
        return f"{name}: give the GST rate the buyer pays."
    if said.ecommerce in (ECommerceRole.TCS, ECommerceRole.OPERATOR_PAYS) and not said.ecommerce_gstin:
        return f"{name}: give the e-commerce operator's GSTIN."
    if said.ecommerce_gstin and not _valid(said.ecommerce_gstin):
        return f"{name}: the e-commerce GSTIN {said.ecommerce_gstin} is not valid."
    if said.ecommerce == ECommerceRole.OPERATOR_PAYS and _tax(bill):
        return f"{name}: the operator pays the tax on this sale, but GST is charged on the bill."
    if said.ecommerce == ECommerceRole.AS_OPERATOR and not _tax(bill):
        return f"{name}: as the operator the client owes the tax on this sale, but the bill has none."
    if said.ecommerce in (ECommerceRole.OPERATOR_PAYS, ECommerceRole.AS_OPERATOR) and kind:
        return f"{name}: a section 9(5) sale is reported in its own table, so it has no other supply type."
    return ""
