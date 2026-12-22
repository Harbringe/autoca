"""A reconciliation as accountants read it: one line per document, with a status in their words and a remark.

``matching`` decides what each pair is; this says it the way the working paper does, so the paper (and anything else that
shows the run) agrees. Portal and books figures stand side by side and credit notes are negative.
"""

from __future__ import annotations

import datetime
from dataclasses import dataclass

from core.money import format_inr
from gst import corrections, services
from gst.matching import TAX_HEADS, TOLERANCE_PAISE, MatchKind, Section, normalise_invoice_no
from gst.models import DecisionKind, ReconRun

MATCHED = "Matched"
MISMATCH_TAX = "Mismatch - Tax"
MISMATCH_TAXABLE = "Mismatch - Taxable (tax OK)"
TO_CONFIRM = "To confirm"
PORTAL_ONLY = "On portal only - not in books"
PORTAL_PRIOR = "On portal only - prior period"
PORTAL_LATE = "On portal only - after books cut-off"
BOOKS_ONLY = "In books only - not on portal"

#: The order the summary lists them in.
STATUSES = [MATCHED, MISMATCH_TAX, MISMATCH_TAXABLE, TO_CONFIRM, PORTAL_ONLY, PORTAL_PRIOR, PORTAL_LATE, BOOKS_ONLY]

UPLOADED = "Uploaded register"


@dataclass
class Line:
    status: str
    supplier: str
    gstin: str
    number: str
    portal_date: datetime.date | None
    books_date: datetime.date | None
    portal_taxable: int | None
    portal_tax: int | None
    books_taxable: int | None
    books_tax: int | None
    remarks: str
    source: str
    portal_rcm: bool | None
    note: bool
    #: One name per supplier, for the supplier-wise totals.
    supplier_key: str = ""
    #: The match this line shows, what has been decided on it, and whether sign-off is waiting for a decision.
    match: str = ""
    decision: str | None = None
    needs_decision: bool = False
    #: How the books' side is corrected (``gst.corrections.way``), or None.
    edit: dict | None = None


def _tax(row) -> int:
    return sum(getattr(row, h) for h in TAX_HEADS)


def _rupees(paise: int) -> str:
    return format_inr(paise, symbol=False)


def _day(value: datetime.date) -> str:
    return f"{value:%d-%b-%y}"


def _status(match, book, portal, *, first: datetime.date, books_until: datetime.date | None) -> str:
    if book is None:
        if portal.invoice_date and portal.invoice_date < first:
            return PORTAL_PRIOR
        if portal.invoice_date and books_until and portal.invoice_date > books_until:
            return PORTAL_LATE
        return PORTAL_ONLY
    if portal is None:
        return BOOKS_ONLY
    if match.kind == MatchKind.POSSIBLE_MATCH.value:
        return TO_CONFIRM
    if match.kind == MatchKind.TAX_HEAD_MISMATCH.value or abs(_tax(book) - _tax(portal)) > TOLERANCE_PAISE * len(TAX_HEADS):
        return MISMATCH_TAX
    if any(head != "taxable_paise" for head in match.differences):
        return MISMATCH_TAX
    if "taxable_paise" in match.differences:
        return MISMATCH_TAXABLE
    return MATCHED


def _remarks(match, status: str, book, portal) -> str:
    said: list[str] = []
    note = book is not None and book.section == Section.CDN.value
    if book is not None and portal is not None:
        if status == MISMATCH_TAX and match.kind == MatchKind.TAX_HEAD_MISMATCH.value:
            said.append(match.cause)
        elif status == MISMATCH_TAX:
            said.append(
                f"Tax differs: books {_rupees(_tax(book))} vs portal {_rupees(_tax(portal))} - check the supplier's copy, then "
                "correct our entry or ask the supplier to amend"
            )
        elif status == MISMATCH_TAXABLE:
            said.append(
                f"Taxable value differs: books {_rupees(book.taxable_paise)} vs portal {_rupees(portal.taxable_paise)}, tax agrees"
            )
        elif status == TO_CONFIRM:
            said.append("Looks like the same invoice - confirm it before claiming the credit")
        if normalise_invoice_no(book.invoice_no) != normalise_invoice_no(portal.invoice_no):
            said.append(f"Invoice no. differs: books '{book.invoice_no}' vs portal '{portal.invoice_no}'")
        if book.invoice_date and portal.invoice_date and book.invoice_date != portal.invoice_date:
            said.append(f"Date differs: portal {_day(portal.invoice_date)} vs books {_day(book.invoice_date)}")
        if not portal.itc_available:
            said.append("GSTR-2B says the credit is not available")
        if match.itc_status == "blocked" and match.cause:
            said.append(f"Blocked credit: {match.cause}")
    elif book is not None:
        if match.kind in (MatchKind.INVALID_GSTIN.value, MatchKind.DUPLICATE.value, MatchKind.WRONG_PERIOD.value):
            said.append(f"{match.cause} {match.action}")
        elif note:
            said.append(
                "Debit note in the books but no credit note on GSTR-2B - ask the supplier to report it; until then the portal "
                "shows more credit than the books"
            )
        elif _tax(book) == 0:
            said.append("No GST booked and not on GSTR-2B - check if the supplier is unregistered or composition, or GST was missed")
        else:
            said.append("Not on GSTR-2B - the supplier has not filed or not reported it; follow up before claiming ITC")
    elif match.kind in (MatchKind.IMPORT.value, MatchKind.ISD_CREDIT.value):
        said.append(match.cause)
    elif status == PORTAL_PRIOR:
        said.append("Dated before this period - check it was booked then and its credit not already taken")
    elif status == PORTAL_LATE:
        said.append("Dated after the last purchase in the books - check if it is still to be entered")
    else:
        said.append("Not in the books - book it if the purchase is ours, and check the credit is eligible")
    if (book is not None and book.rcm) or (portal is not None and portal.rcm):
        said.append("Reverse charge: claim the credit only after the tax is paid in cash")
    return "; ".join(s.strip() for s in said if s.strip())


def as_dict(line: Line) -> dict:
    """A line as the API sends it."""
    return {
        "match": line.match,
        "status": line.status,
        "note": line.note,
        "supplier": line.supplier,
        "supplier_key": line.supplier_key,
        "gstin": line.gstin,
        "number": line.number,
        "portal_date": line.portal_date.isoformat() if line.portal_date else None,
        "books_date": line.books_date.isoformat() if line.books_date else None,
        "portal_taxable_paise": line.portal_taxable,
        "portal_tax_paise": line.portal_tax,
        "books_taxable_paise": line.books_taxable,
        "books_tax_paise": line.books_tax,
        "remarks": line.remarks,
        "source": line.source,
        "portal_rcm": line.portal_rcm,
        "decision": line.decision,
        "needs_decision": line.needs_decision,
        "edit": line.edit,
    }


def run_lines(run: ReconRun, standings: list | None = None) -> list[Line]:
    """Every document of the run, invoices and notes alike, in status order and then by supplier."""
    standings = services.standings(run) if standings is None else standings
    first = run.covers[0]
    books_until = max((s.match.register_invoice.invoice_date for s in standings
                       if s.match.register_invoice and s.match.register_invoice.invoice_date), default=None)
    # What a person wrote against a document replaces the remark made here.
    made = list(run.decisions.exclude(match_key="").order_by("created_at", "id"))
    written = {d.match_key: d.note.strip() for d in made if d.note.strip() and d.kind != DecisionKind.EDIT}
    corrected = {d.match_key for d in made if d.kind == DecisionKind.EDIT and not run.register_from_books}
    bills = corrections.bills_of(run.client, [s.match.register_invoice for s in standings if s.match.register_invoice]) if run.register_from_books else {}

    alone = [s.match for s in standings if not (s.match.register_invoice and s.match.portal_invoice)]
    halves = corrections.halves([m.register_invoice for m in alone if m.register_invoice], [m.portal_invoice for m in alone if m.portal_invoice])
    match_of = {(m.register_invoice or m.portal_invoice).pk: str(m.pk) for m in alone if m.register_invoice or m.portal_invoice}

    lines = []
    for s in standings:
        match = s.match
        book, portal = match.register_invoice, match.portal_invoice
        row = book or portal
        if row is None:
            continue
        sign = -1 if row.section == Section.CDN.value else 1
        status = _status(match, book, portal, first=first, books_until=books_until)
        said = _remarks(match, status, book, portal)
        half = halves.get(row.pk)
        way = corrections.way(book or half, portal, bills, uploaded=not run.register_from_books, run=run)
        if s.decision is not None and s.decision.kind in (DecisionKind.ACCEPT_MATCH, DecisionKind.CLAIM_ITC):
            # Counted as matched from here, with what differed still on the line.
            status, said = MATCHED, "; ".join(filter(None, ["Accepted by the accountant", said]))
        if book is not None and services.row_key(book) in corrected:
            said = "; ".join(filter(None, [said, "The register row was corrected in AutoCA"]))
        lines.append(
            Line(
                status=status,
                supplier=(book or portal).supplier_name or (portal.supplier_name if portal else "") or "Unnamed supplier",
                gstin=(portal.gstin if portal else "") or (book.gstin if book else ""),
                number=(portal or book).invoice_no,
                portal_date=portal.invoice_date if portal else None,
                books_date=book.invoice_date if book else None,
                portal_taxable=None if portal is None else portal.taxable_paise * sign,
                portal_tax=None if portal is None else _tax(portal) * sign,
                books_taxable=None if book is None else book.taxable_paise * sign,
                books_tax=None if book is None else _tax(book) * sign,
                remarks=written.get(services.decision_key(match)) or said,
                source="" if book is None else (book.source or UPLOADED),
                portal_rcm=None if portal is None else portal.rcm,
                note=row.section == Section.CDN.value,
                match=str(match.pk),
                decision=None if s.decision is None else s.decision.kind,
                needs_decision=services.needs_decision(s),
                edit=way and {**way, "twin": match_of[half.pk] if half else None},
            )
        )
    _name_suppliers(lines)
    lines.sort(key=lambda x: (STATUSES.index(x.status), x.supplier_key, x.books_date or x.portal_date or datetime.date.min, x.number))
    return lines


def _name_suppliers(lines: list[Line]) -> None:
    """Give each supplier one name, the books' where they have one: the two sides rarely spell it alike."""
    names: dict[str, str] = {}
    for line in sorted(lines, key=lambda x: x.books_date is None):  # lines the books know come first
        if line.gstin:
            names.setdefault(line.gstin, line.supplier)
    for line in lines:
        name = " ".join(names.get(line.gstin, line.supplier).upper().split())
        # The totals look suppliers up by this text, where * ? ~ are wildcards and a leading < > = is a comparison.
        line.supplier_key = name.translate({ord(c): None for c in "*?~"}).lstrip("<>=+-@ ") or "UNNAMED SUPPLIER"
    shared: dict[str, set[str]] = {}
    for line in lines:
        shared.setdefault(line.supplier_key, set()).add(line.gstin)
    for line in lines:
        if len(shared[line.supplier_key] - {""}) > 1 and line.gstin:
            line.supplier_key = f"{line.supplier_key} ({line.gstin})"
