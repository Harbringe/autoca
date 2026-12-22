"""Reading a GSTR-1 made elsewhere: the JSON file Tally (or the portal's offline tool) writes, in the portal's own shape.

It is checked to be this GSTIN's return for this period and to be readable; whether each invoice is right is for the comparison with the
books, and for the portal.
"""

from __future__ import annotations

import json
import math

from gst.services import GstError

MAX_BYTES = 5 * 1024 * 1024
#: The tables the books fill too, so they are compared line by line.
MAIN = ("b2b", "b2cl", "b2cs", "cdnr", "cdnur")
#: The other tables, compared with the portal by their totals.
EXTRA = {
    "exp": "Exports", "nil": "Nil-rated, exempt and non-GST sales", "at": "Advances received", "txpd": "Advances adjusted",
    "b2ba": "Amended B2B invoices", "b2cla": "Amended B2C large invoices", "b2csa": "Amended B2C sales", "cdnra": "Amended credit and debit notes",
    "cdnura": "Amended notes to unregistered buyers", "expa": "Amended exports", "ata": "Amended advances received", "txpda": "Amended advances adjusted",
    "supeco": "Sales through e-commerce operators", "supecoa": "Amended sales through e-commerce operators",
    "ecom": "Sales the operator pays the tax on", "ecoma": "Amended sales the operator pays the tax on",
}
OBJECTS = ("hsn", "doc_issue", "nil", "supeco", "supecoa", "ecom", "ecoma")
_MONEY = ("txval", "iamt", "camt", "samt", "csamt", "ad_amt", "nil_amt", "expt_amt", "ngsup_amt", "suppval", "igst", "cgst", "sgst", "cess")


def total(node) -> float:
    """Every amount in a table added up, whatever its shape."""
    if isinstance(node, list):
        return round(sum(total(x) for x in node), 2)
    if isinstance(node, dict):
        own = sum(float(node.get(k) or 0) for k in _MONEY)
        return round(own + sum(total(v) for v in node.values() if isinstance(v, dict | list)), 2)
    return 0.0


def _no_constant(name):
    raise ValueError(name)


def read(data: bytes, *, gstin: str, period: str, figures) -> dict:
    """What to send, from the file's bytes. ``period`` is the portal's MMYYYY; ``figures`` reads the main tables (and so proves them)."""
    if len(data) > MAX_BYTES:
        raise GstError("The file is larger than 5 MB.")
    try:
        body = json.loads(data, parse_constant=_no_constant)
    except (ValueError, RecursionError):
        raise GstError("This is not a GSTR-1 JSON file. In Tally, export GSTR-1 as JSON, not Excel or PDF.") from None
    if not isinstance(body, dict) or "gstin" not in body or "fp" not in body:
        raise GstError("This is not a GSTR-1 JSON file: it names no GSTIN and period.")
    if str(body["gstin"]).strip().upper() != gstin:
        raise GstError(f"This file is for GSTIN {str(body['gstin'])[:15]}, not {gstin}.")
    if str(body["fp"]).strip() != period:
        raise GstError(f"This file is for the period {str(body['fp'])[:6]} (month and year), not {period}.")
    out = {"gstin": gstin, "fp": period}
    try:
        for name in (*MAIN, *EXTRA, "hsn", "doc_issue"):
            table = body.get(name)
            if not table:
                continue
            if not isinstance(table, dict if name in OBJECTS else list):
                raise TypeError(name)
            if name in OBJECTS and name in EXTRA and not total(table):
                continue  # Tally writes the table with zeros when there is nothing in it
            out[name] = table
        amounts = [n for row in figures(out).values() for n in row if isinstance(n, float)] + [total(out[name]) for name in EXTRA if name in out]
        if not all(math.isfinite(n) for n in amounts):
            raise ValueError("amount")
    except (AttributeError, TypeError, ValueError, OverflowError, RecursionError):
        raise GstError("A table in the file could not be read. Export it again from Tally.") from None
    if not any(name in out for name in (*MAIN, *EXTRA)):
        raise GstError("There are no sales in this file.")
    return out
