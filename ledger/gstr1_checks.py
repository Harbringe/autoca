"""What has to be right before a GSTR-1 is sent to the portal. ``blocking`` stops the upload; ``warnings`` are for a person to read.

Reads the working (``ledger.gstr1.build``), so it judges exactly the figures that would be sent. It writes nothing.
"""

from __future__ import annotations

import re

from core.identifiers import is_valid_gstin
from ledger.gst_uqc import HSN

#: Rule 46: at most sixteen characters, of letters, digits, hyphen and slash.
INVOICE_NUMBER = re.compile(r"^[A-Za-z0-9/-]{1,16}$")
SLABS = (0.1, 0.25, 1, 1.5, 3, 5, 6, 7.5, 12, 18, 28, 40)
_TAIL = re.compile(r"^(.*?)(\d+)$")


def _gaps(numbers: list[str]) -> str:
    """The numbers missing from each series ("INV-7, INV-10" is missing 8 and 9), listed, or ""."""
    series: dict[str, set[int]] = {}
    for number in numbers:
        if found := _TAIL.match(number):
            series.setdefault(found[1], set()).add(int(found[2]))
    missing: list[str] = []
    for prefix, used in series.items():
        if max(used) - min(used) > 1000:  # not one series: dates or ids, not a run of invoice numbers
            continue
        missing += [f"{prefix}{n}" for n in range(min(used), max(used)) if n not in used]
    shown = ", ".join(missing[:10])
    return f"{shown} and {len(missing) - 10} more" if len(missing) > 10 else shown


def check(work: dict) -> dict:
    blocking: list[str] = []
    warnings: list[str] = []
    if not work["registration"]:
        blocking.append("No GST registration is recorded for the client.")
    if work["needs_place_of_supply"]:
        blocking.append(f"{len(work['needs_place_of_supply'])} inter-state sale(s) have no place of supply.")
    blocking += work["place_of_supply_conflicts"]
    blocking += work["supply_type_problems"]

    invoices = work["b2b"]["rows"] + work["b2cl"]["rows"] + work["exports"]["rows"] + work["as_operator"]["rows"]
    notes = work["credit_notes_registered"]["rows"] + work["credit_notes_unregistered"]["rows"]
    for row in invoices + notes:
        if not INVOICE_NUMBER.match(row["number"]):
            blocking.append(f"{row['number']}: an invoice number is at most 16 characters, of letters, digits, - and /.")
        if row["gstin"] and not is_valid_gstin(row["gstin"]):
            blocking.append(f"{row['number']}: the buyer's GSTIN {row['gstin']} is not valid.")
    for row in invoices + notes + work["b2cs"]["rows"]:
        for part in row.get("parts") or [row]:
            if float(part["rate"]) not in (0, *SLABS):  # nought: untaxed goods on an invoice that also has taxed ones
                named = row.get("number") or "Sales to unregistered buyers"
                blocking.append(
                    f"{named}: {part['rate']}% is not a GST rate. For an invoice with several rates, its item lines must have each line's "
                    "rate and add up to what was booked."
                )

    if loose := len(work["unassigned_bills"]):
        blocking.append(f"{loose} sale(s) name none of the client's GSTINs, so would be left out. Choose the GSTIN of each.")
    if cash := work["unassigned"] - loose:
        warnings.append(f"{cash} cash sale voucher(s) name none of the client's GSTINs, so are in no return. Add them to the right one on the portal.")
    other = work["exempt_nil_non_gst"]
    if other["untaxed_sales_paise"]:
        warnings.append("Sales without GST are in no table yet. Say what each is under “Kinds of supply”: an export, to an SEZ, nil-rated, exempt or non-GST.")
    if other["zero_rated_paise"] or other["exempt_paise"] or other["non_gst_paise"]:
        warnings.append(
            "The zero-rated, exempt and non-GST totals typed on the GSTR-3B working are not in this upload: enter them in tables 6A and 8 on the portal, "
            "or clear them there and mark the sales under “Kinds of supply” instead."
        )
    special = {r["party"] for r in work["b2b"]["rows"] + work["exports"]["rows"] if r["supply_type"]}
    for row in notes:
        if not row["supply_type"] and row["party"] in special:
            warnings.append(f"{row['number']}: sales to {row['party']} are marked as a special supply, but this note is not. Mark it too if it is against one of them.")
    if work["hsn_bills_without_items"]:
        warnings.append(
            f"{work['hsn_bills_without_items']} invoice(s) have no item lines, so the HSN summary leaves them out. The portal needs table 12: "
            "add the items, or complete the table there."
        )
    if work["sales_without_invoice"]:
        warnings.append(f"{work['sales_without_invoice']} cash sale voucher(s) are in the totals but not in the HSN summary.")
    if any(not HSN.match(row["hsn"]) for row in work["hsn"]):
        warnings.append("Some items have no valid HSN code (4, 6 or 8 digits): they are not uploaded to table 12. Add the code, or complete the table on the portal.")
    if missing := _gaps(work["invoice_numbers"]):
        warnings.append(f"Numbers missing from the invoice series: {missing}. If they were cancelled, say so in table 13 on the portal.")
    return {"blocking": list(dict.fromkeys(blocking)), "warnings": warnings}
