"""Drafts of the e-invoice (IRP) and e-way bill (bulk upload) JSON for a booked sales invoice or credit note.

The books hold the invoice's value and tax, the parties' names and GSTINs, the client's address as text and, where the invoice was read,
its item lines with HSN. They do not hold a structured address or pincode for either side, the transport details of the goods, or whether
the client's turnover brings it under e-invoicing. So these are drafts: the JSON is filled in as far as the books go, what is still
needed is listed under ``missing``, and a person supplies it. Nothing is sent from here: ``gst.e_documents`` sends, and only what has nothing missing.
"""

from __future__ import annotations

import datetime
from decimal import Decimal

from gst.models import GstRegistration
from ledger import gst_supply_types as supply
from ledger.bill_records import details_of, lines_of
from ledger.gst_supply import places_of_supply
from ledger.gst_uqc import is_service, uqc
from ledger.inventory import parse_quantity
from ledger.models import Bill, BillKind, BillSupplyDetail, SupplyType

EWAY_THRESHOLD_PAISE = 50_000_00
EINVOICE_TURNOVER_NOTE = (
    "E-invoicing applies to a taxpayer whose aggregate turnover has been over Rs 5 crore in any year since 2017-18. The books cannot "
    "say that; the GST screen can read it from the portal."
)
#: The register's names for the kinds of supply it takes. Nil-rated, exempt and non-GST sales are not registered.
SUPPLY_TYPES = {
    "": "B2B", SupplyType.REVERSE_CHARGE: "B2B", SupplyType.SEZ_PAID: "SEZWP", SupplyType.SEZ_UNPAID: "SEZWOP", SupplyType.EXPORT_PAID: "EXPWP",
    SupplyType.EXPORT_UNPAID: "EXPWOP", SupplyType.DEEMED_EXPORT: "DEXP",
}
ABROAD, ABROAD_PIN, NO_GSTIN = "96", "999999", "URP"
#: Goods coming back from a customer, and goods going back to a supplier: how NIC classes each, and the paper they travel on. NIC has no type
#: of its own for a credit or debit note; under "Sales Return" it takes only a delivery challan.
RETURNED = {
    BillKind.CREDIT_NOTE: {"supplyType": "I", "subSupplyType": 7, "docType": "CHL"},
    BillKind.DEBIT_NOTE: {"supplyType": "O", "subSupplyType": 8, "subSupplyDesc": "Purchase return", "docType": "CHL"},
}
DOC_TYPES = {BillKind.SALES: "INV", BillKind.CREDIT_NOTE: "CRN", BillKind.DEBIT_NOTE: "DBN"}


def _rs(paise: int) -> float:
    return float(Decimal(paise) / 100)


def _date(day: datetime.date) -> str:
    return day.strftime("%d/%m/%Y")


def _rate(taxable: int, igst: int, cgst: int, sgst: int) -> float:
    if not taxable:
        return 0.0
    return round((igst + cgst + sgst) * 200 / taxable) / 2


def _items(client, bill: Bill) -> tuple[list[dict], bool]:
    """The invoice's lines with the bill's tax spread over them by value; ``True`` when they came from the invoice itself."""
    lines = [line for line in lines_of(bill) if line.get("amount_paise")]
    total = sum(line["amount_paise"] for line in lines)
    if not lines or not total:
        return [{"desc": "Goods or services as per the invoice", "hsn": "", "qty": None, "unit": "", "taxable": bill.taxable_paise}], False
    out, left = [], {"taxable": bill.taxable_paise}
    for i, line in enumerate(lines):
        last = i == len(lines) - 1
        taxable = left["taxable"] if last else round(bill.taxable_paise * line["amount_paise"] / total)
        left["taxable"] -= taxable
        out.append(
            {
                "desc": str(line.get("description") or "Item")[:300], "hsn": str(line.get("hsn_sac") or "").strip(),
                "qty": parse_quantity(line.get("quantity")), "unit": str(line.get("unit") or "").strip().upper()[:8], "taxable": taxable,
            }
        )
    return out, True


def _split(bill: Bill, items: list[dict]) -> list[dict]:
    """Each item's tax: the bill's tax by head, in proportion to the item's taxable value, the last item taking what is left."""
    left = {h: getattr(bill, f"{h}_paise") for h in ("igst", "cgst", "sgst", "cess")}
    for i, item in enumerate(items):
        last = i == len(items) - 1
        for h in left:
            share = left[h] if last else round(getattr(bill, f"{h}_paise") * item["taxable"] / bill.taxable_paise) if bill.taxable_paise else 0
            item[h] = share
            if not last:
                left[h] -= share
    return items


def _seller(client, bill: Bill):
    regs = list(GstRegistration.objects.filter(firm_id=client.firm_id, client=client, is_active=True))
    said = BillSupplyDetail.objects.filter(bill=bill).values_list("own_gstin_hash", flat=True).first() or ""
    match = next((r for r in regs if r.gstin_hash in (bill.own_gstin_hash, said)), None)
    return match or (regs[0] if regs else None)


def _unit(item: dict) -> str:
    code = uqc(item["unit"], item["hsn"])
    return "OTH" if code == "NA" else code


def as_numbers(invoice: dict) -> dict:
    """The e-invoice with its pincodes as the register wants them."""
    return {**invoice, **{who: {**invoice[who], "Pin": int(invoice[who]["Pin"])} for who in ("SellerDtls", "BuyerDtls")}}


def eway_request(upload: dict, transport: dict) -> dict:
    """One e-way bill as NIC's service takes it, from the bulk-upload draft and Part B in the e-invoice register's names."""
    entry = {k: v for k, v in upload["billLists"][0].items() if k not in ("userGstin", "transMode", "vehicleNo", "vehicleType", "transporterId", "transporterName")}
    names = {"TransId": "transporterId", "TransName": "transporterName", "TransMode": "transMode", "VehNo": "vehicleNo", "VehType": "vehicleType", "TransDocNo": "transDocNo", "TransDocDt": "transDocDate"}
    return {
        "subSupplyDesc": "", **entry, "subSupplyType": str(entry["subSupplyType"]), "transactionType": 1, "fromPincode": int(entry["fromPincode"]),
        "toPincode": int(entry["toPincode"]), "transDistance": str(transport["Distance"]), **{name: transport[key] for key, name in names.items() if key in transport},
    }


def draft(client, bill: Bill, details: dict | None = None) -> dict:
    """``{"eligible", "note", "e_invoice": {"json", "missing"}, "eway_bill": {"json", "missing", "required"}}`` for one bill."""
    # The vehicle, the transporter and the buyer's address are on the bill already when it printed them; what is sent here wins.
    kept = details_of(bill)
    known = {"vehicle_no": kept.get("vehicle_no", "")[:15], "transporter_name": kept.get("transport_name", "")[:100], "buyer_address": kept.get("buyer_address", "")[:100]}
    details = {**{k: v for k, v in known.items() if v}, **{k: v for k, v in (details or {}).items() if v not in ("", None)}}
    if bill.kind not in DOC_TYPES:
        return {"eligible": False, "note": "E-invoices and e-way bills are for sales invoices, credit notes and debit notes.", "e_invoice": None, "eway_bill": None}
    to_supplier = bill.kind == BillKind.DEBIT_NOTE
    party = bill.party
    reg = _seller(client, bill)
    seller_gstin = reg.gstin if reg else ""
    buyer_gstin = party.gstin
    said = BillSupplyDetail.objects.filter(bill=bill).first()
    kind = said.supply_type if said else ""
    abroad = kind in supply.EXPORTS
    buyer_pays = kind == SupplyType.REVERSE_CHARGE
    doc_type = "DBN" if said and said.is_debit_note else DOC_TYPES[bill.kind]
    seller_state = (seller_gstin[:2] if seller_gstin else "")
    place = places_of_supply(client, [bill], seller_state).get(bill.pk, "")
    if buyer_pays:  # registered with the tax the buyer pays, as the GSTR-1 lists it
        bill = supply.with_buyers_tax(bill, said, place, seller_state)
    items, from_invoice = _items(client, bill)
    items = _split(bill, items)
    buyer_state = ABROAD if abroad else buyer_gstin[:2] if buyer_gstin else place
    if abroad:
        details["buyer_pin"] = ABROAD_PIN

    missing = []
    if not seller_gstin:
        missing.append("The client's GSTIN: no active GST registration is recorded.")
    if kind not in SUPPLY_TYPES:
        missing.append("A taxed sale: nil-rated, exempt and non-GST sales are not registered as e-invoices.")
    elif not buyer_gstin and not abroad:
        missing.append(f"{party.canonical_name} has no GSTIN: e-invoices are for supplies to registered businesses.")
    if not (details.get("seller_address") or client.address):
        missing.append("The client's address.")
    if not details.get("seller_pin"):
        missing.append("The client's pincode.")
    if not details.get("seller_place"):
        missing.append("The client's place (city or town).")
    if not details.get("buyer_address"):
        missing.append(f"{party.canonical_name}'s address.")
    if not details.get("buyer_pin"):
        missing.append(f"{party.canonical_name}'s pincode.")
    if not details.get("buyer_place"):
        missing.append(f"{party.canonical_name}'s place (city or town).")
    if not from_invoice:
        missing.append("Item lines with HSN codes: the invoice has none read, so the draft has one line.")
    elif any(not i["hsn"] for i in items):
        missing.append("An HSN code on every item line.")

    total_tax = sum(getattr(bill, f"{h}_paise") for h in ("igst", "cgst", "sgst", "cess"))
    ei_items = []
    for n, item in enumerate(items, 1):
        qty = float(item["qty"]) if item["qty"] else 1
        ei_items.append(
            {
                "SlNo": str(n), "PrdDesc": item["desc"], "IsServc": "Y" if is_service(item["hsn"]) else "N", "HsnCd": item["hsn"], "Qty": qty, "Unit": _unit(item),
                "UnitPrice": round(_rs(item["taxable"]) / qty, 3), "TotAmt": _rs(item["taxable"]), "AssAmt": _rs(item["taxable"]),
                "GstRt": _rate(item["taxable"], item["igst"], item["cgst"], item["sgst"]),
                "IgstAmt": _rs(item["igst"]), "CgstAmt": _rs(item["cgst"]), "SgstAmt": _rs(item["sgst"]), "CesAmt": _rs(item["cess"]),
                "TotItemVal": _rs(item["taxable"] + item["igst"] + item["cgst"] + item["sgst"] + item["cess"]),
            }
        )
    e_invoice = {
        "Version": "1.1",
        "TranDtls": {"TaxSch": "GST", "SupTyp": SUPPLY_TYPES.get(kind, "B2B"), "RegRev": "Y" if bill.rcm or buyer_pays else "N", "IgstOnIntra": "N"},
        "DocDtls": {"Typ": doc_type, "No": bill.reference, "Dt": _date(bill.bill_date)},
        "SellerDtls": {
            "Gstin": seller_gstin, "LglNm": client.name, "TrdNm": client.trade_name or client.name,
            "Addr1": (details.get("seller_address") or client.address or "")[:100], "Loc": details.get("seller_place", ""),
            "Pin": details.get("seller_pin", ""), "Stcd": seller_state,
        },
        "BuyerDtls": {
            "Gstin": NO_GSTIN if abroad else buyer_gstin, "LglNm": party.canonical_name, "Pos": ABROAD if abroad else place or buyer_state, "Addr1": details.get("buyer_address", ""),
            "Loc": details.get("buyer_place", ""), "Pin": details.get("buyer_pin", ""), "Stcd": buyer_state,
        },
        "ItemList": ei_items,
        "ValDtls": {
            "AssVal": _rs(bill.taxable_paise), "CgstVal": _rs(bill.cgst_paise), "SgstVal": _rs(bill.sgst_paise), "IgstVal": _rs(bill.igst_paise),
            "CesVal": _rs(bill.cess_paise), "RndOffAmt": _rs(bill.round_off_paise), "TotInvVal": _rs(bill.taxable_paise + total_tax + bill.round_off_paise),
        },
    }

    if said and said.ecommerce_gstin:
        e_invoice["TranDtls"]["EcmGstin"] = said.ecommerce_gstin
    if abroad or kind in supply.SEZ:
        shipped = {
            "ShipBNo": said.shipping_bill_no, "ShipBDt": _date(said.shipping_bill_date) if said.shipping_bill_date else "", "Port": said.port_code,
            "CntCode": str(details.get("country") or "").upper(),
        }
        if shipped := {k: v for k, v in shipped.items() if v}:
            e_invoice["ExpDtls"] = shipped
    if abroad and not details.get("country"):
        missing.append("The buyer's country, as its two-letter code.")

    required = bill.kind == BillKind.SALES and bill.total_paise > EWAY_THRESHOLD_PAISE
    eway_missing = []
    if not details.get("distance_km"):
        eway_missing.append("The distance in km.")
    if not details.get("vehicle_no") and not details.get("transporter_id"):
        eway_missing.append("A vehicle number, or the transporter's id to give it later.")
    # Goods go to buyers without a GSTIN too, and an e-way bill is for goods.
    eway_missing += [m for m in missing if any(word in m for word in ("pincode", "client's GSTIN", "place", "HSN"))]
    if not buyer_state:
        eway_missing.append("The state the goods go to: set the place of supply.")
    if all(is_service(i["hsn"]) for i in items if i["hsn"]) and any(i["hsn"] for i in items):
        eway_missing.append("Goods: every line on this bill is a service.")
    mode = {"ROAD": 1, "RAIL": 2, "AIR": 3, "SHIP": 4}.get(str(details.get("mode", "ROAD")).upper(), 1)
    eway_items = [
        {
            "productName": i["desc"][:100], "productDesc": i["desc"][:100], "hsnCode": int(i["hsn"]) if i["hsn"].isdigit() else "",
            "quantity": float(i["qty"]) if i["qty"] else 1, "qtyUnit": _unit(i), "taxableAmount": _rs(i["taxable"]),
            "sgstRate": _rate(i["taxable"], 0, 0, i["sgst"]) if i["sgst"] else 0, "cgstRate": _rate(i["taxable"], 0, i["cgst"], 0) if i["cgst"] else 0,
            "igstRate": _rate(i["taxable"], i["igst"], 0, 0) if i["igst"] else 0, "cessRate": 0,
        }
        for i in items
    ]
    ours = {
        "Gstin": seller_gstin, "TrdName": client.name, "Addr1": (details.get("seller_address") or client.address or "")[:120], "Place": details.get("seller_place", ""),
        "Pincode": details.get("seller_pin", ""), "StateCode": int(seller_state or 0),
    }
    theirs = {
        "Gstin": buyer_gstin or NO_GSTIN, "TrdName": party.canonical_name, "Addr1": details.get("buyer_address", ""), "Place": details.get("buyer_place", ""),
        "Pincode": details.get("buyer_pin", ""), "StateCode": int(buyer_state or 0),
    }
    # What a customer sends back comes from them to the client.
    sends, gets = (theirs, ours) if bill.kind == BillKind.CREDIT_NOTE else (ours, theirs)
    eway = {
        "version": "1.0.0621",
        "billLists": [
            {
                "userGstin": seller_gstin, "supplyType": "O", "subSupplyType": 3 if abroad else 1, "docType": "OTH" if doc_type == "DBN" else "INV",
                **RETURNED.get(bill.kind, {}), "docNo": bill.reference, "docDate": _date(bill.bill_date),
                **{f"from{name}": value for name, value in sends.items()}, "actFromStateCode": sends["StateCode"],
                **{f"to{name}": value for name, value in gets.items()}, "actToStateCode": gets["StateCode"],
                "totalValue": _rs(bill.taxable_paise), "cgstValue": _rs(bill.cgst_paise), "sgstValue": _rs(bill.sgst_paise), "igstValue": _rs(bill.igst_paise),
                "cessValue": _rs(bill.cess_paise), "totInvValue": _rs(bill.taxable_paise + total_tax + bill.round_off_paise),
                "transMode": mode, "transDistance": str(details.get("distance_km", 0)), "transporterName": details.get("transporter_name", ""),
                "transporterId": details.get("transporter_id", ""), "vehicleNo": str(details.get("vehicle_no", "")).replace(" ", "").upper(), "vehicleType": "R",
                "itemList": eway_items,
            }
        ],
    }
    return {
        "eligible": True,
        "note": "Goods going back to a supplier need no e-invoice: the supplier's credit note is theirs to register." if to_supplier else EINVOICE_TURNOVER_NOTE,
        "e_invoice": None if to_supplier else {"json": e_invoice, "missing": missing},
        "eway_bill": {"json": eway, "missing": eway_missing, "required": required},
    }
