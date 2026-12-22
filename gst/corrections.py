"""Correcting the books' side of a purchase reconciliation, from the difference itself.

What can be corrected, and where, depends on where the row came from:

* a row of an uploaded register is changed here, on the run, and the run is matched again. The file it came from (Tally, usually) is not
  touched, and uploading the register again replaces the correction;
* a row taken from the books is the bill it came from, which is changed as any booked bill is;
* a document only on the portal is added to the uploaded register, or booked as a bill.

GSTR-2B's own figures are never changed. Every correction is written down as a ``ReconDecision`` of kind ``edit``: what it was, what it
became, who and when. A decision made on the old figures does not stand on the new ones, so an ``edit`` ends it.
"""

from __future__ import annotations

from collections import defaultdict

from django.db import transaction

from core.identifiers import is_valid_gstin
from core.money import format_inr
from gst import services
from gst.matching import Section, normalise_gstin, normalise_invoice_no
from gst.models import DecisionKind, ReconDecision, ReconRun, RegisterInvoice, RunStatus
from gst.services import GstError
from ledger.models import Bill, BillKind

ROW, ADD_ROW, BILL, NEW_BILL, ENTRY, CHANGED = "row", "add_row", "bill", "new_bill", "entry", "changed"
HOWS = (ROW, ADD_ROW, BILL, NEW_BILL, ENTRY, CHANGED)

_FROM_BILLS = {"Purchase register": BillKind.PURCHASE, "Debit note register": BillKind.DEBIT_NOTE}
_AMOUNTS = {"taxable_paise": "Taxable value", "igst_paise": "IGST", "cgst_paise": "CGST", "sgst_paise": "SGST", "cess_paise": "Cess"}
#: Two amounts this near are taken for one, when the number and something else agree too.
CLOSE_PAISE = 100_00
FIELDS = ("supplier_name", "gstin", "invoice_no", "invoice_date", *_AMOUNTS)


# -- where a row is corrected


def bills_of(client, rows) -> dict:
    """The booked bill behind each row taken from the books, by the row's id; a row is left out unless exactly one bill is it.

    Looked up, never stored: changing a bill books a new one in its place."""
    rows = [r for r in rows if r.source in _FROM_BILLS]
    if not rows:
        return {}
    found = defaultdict(list)
    bills = Bill.objects.filter(firm_id=client.firm_id, client=client, kind__in=_FROM_BILLS.values(), reference__in={r.invoice_no for r in rows})
    for bill in bills.select_related("party"):
        found[(bill.kind, bill.reference, bill.bill_date, bill.party.gstin)].append(bill.pk)
    out = {}
    for row in rows:
        fits = found.get((_FROM_BILLS[row.source], row.invoice_no, row.invoice_date, row.gstin), [])
        # A GSTIN the reconciliation worked out itself is not on the party.
        fits = fits or found.get((_FROM_BILLS[row.source], row.invoice_no, row.invoice_date, ""), [])
        if len(fits) == 1:
            out[row.pk] = fits[0]
    return out


def _one_bill(book, portal) -> bool:
    """Whether two rows that did not match are most likely one bill, kept apart by the supplier's GSTIN in the books: missing, mistyped,
    or another one. Short bill numbers are common, so the number alone is never enough."""
    number = normalise_invoice_no(book.invoice_no)
    if not book.invoice_no.strip() or book.section != portal.section or number != normalise_invoice_no(portal.invoice_no):
        return False
    same_day = book.invoice_date == portal.invoice_date
    close = abs(book.taxable_paise - portal.taxable_paise) <= CLOSE_PAISE
    return (same_day and close) or ((same_day or close) and not is_valid_gstin(book.gstin))


def halves(books: list, portals: list) -> dict:
    """Of the rows found on one side only, the other half of each, by the row's id. Both lines are then corrected in the one place, and
    neither offers to enter the bill a second time."""
    by_number = defaultdict(list)
    for book in books:
        by_number[normalise_invoice_no(book.invoice_no)].append(book)
    out = {}
    for portal in portals:
        for book in by_number.get(normalise_invoice_no(portal.invoice_no), []):
            if book.pk not in out and _one_bill(book, portal):
                out[book.pk], out[portal.pk] = portal, book
                break
    return out


def way(book, portal, bills: dict, *, uploaded: bool, run) -> dict | None:
    """How the books' side of one line is corrected, or None when it is not: signed off, or an import, which has no bill."""
    if run is not None and run.status == RunStatus.SIGNED_OFF:
        return None
    run_id = str(run.pk) if run is not None and run.pk else None
    if book is None:
        if portal.section in (Section.IMPG.value, Section.ISD.value):
            return None
        return {"how": ADD_ROW if uploaded else NEW_BILL, "id": None, "run": run_id}
    if uploaded:
        return {"how": ROW, "id": str(book.pk), "run": run_id}
    if book.source not in _FROM_BILLS:
        return {"how": ENTRY, "id": None, "run": run_id}
    bill = bills.get(book.pk)
    # Changed or removed in the books since this register was taken from them.
    return {"how": BILL if bill else CHANGED, "id": str(bill) if bill else None, "run": run_id}


# -- correcting


def _figures(row) -> tuple:
    return tuple(getattr(row, f) for f in _AMOUNTS)


def _shown(field: str, value) -> str:
    if value in (None, ""):
        return "blank"
    if field in _AMOUNTS:
        return format_inr(value, symbol=False)
    return f"{value:%d-%m-%Y}" if field == "invoice_date" else str(value)


def _record(run: ReconRun, key: str, note: str, user) -> None:
    ReconDecision.objects.create(firm_id=run.firm_id, run=run, match_key=key, kind=DecisionKind.EDIT, note=note[:2000], decided_by=user)


def _check(run: ReconRun, values: dict) -> dict:
    values = {**values, "gstin": normalise_gstin(values["gstin"]), "invoice_no": values["invoice_no"].strip(), "supplier_name": values["supplier_name"].strip()}
    if values["gstin"] and not is_valid_gstin(values["gstin"]):
        raise GstError("That is not a valid GSTIN. Check it against the supplier's bill, or leave it blank.")
    if values["gstin"] and values["gstin"] == run.registration.gstin:
        raise GstError("That is the client's own GSTIN. Enter the supplier's.")
    if values["invoice_date"] >= run.covers[1]:
        raise GstError(f"The bill is dated after this run's period ({services._covers_words(run)}). Its credit belongs to a later month.")
    return values


def _same_document(run: ReconRun, row: RegisterInvoice) -> bool:
    key = services.row_key(row)
    return any(services.row_key(other) == key for other in run.register_rows.exclude(pk=row.pk))


def _uploaded_only(run: ReconRun) -> None:
    services._require_open(run)
    if run.register_from_books:
        raise GstError("This register comes from the books. Correct the bill itself, then take the register from the books again.")


def _match_again(run: ReconRun) -> None:
    if run.matches.exists():
        services.reconcile_run(run)


@transaction.atomic
def change_row(run: ReconRun, row_id, values: dict, user) -> None:
    """Correct one row of the uploaded register, and match again."""
    _uploaded_only(run)
    row = run.register_rows.filter(pk=row_id).first()
    if row is None:
        raise GstError("That row is no longer in this register. Open the reconciliation again.")
    values = _check(run, values)
    said, before = [], services.row_key(row)
    for field in FIELDS:
        old, new = getattr(row, field), values[field]
        if old == new:
            continue
        if field == "gstin":
            # The GSTIN is kept encrypted, so the record says only that it changed.
            said.append("GSTIN added" if not old else "GSTIN removed" if not new else "GSTIN corrected")
            row.set_gstin(new)
        else:
            label = _AMOUNTS.get(field) or {"supplier_name": "Supplier", "invoice_no": "Bill no.", "invoice_date": "Date"}[field]
            said.append(f"{label} {_shown(field, old)} to {_shown(field, new)}")
            setattr(row, field, new)
    if not said:
        raise GstError("Nothing was changed.")
    after = services.row_key(row)
    if after != before and _same_document(run, row):
        raise GstError("The register already has this supplier's bill under that number.")
    row.save()
    note = "; ".join(said)
    for key in {before, after}:
        _record(run, key, note, user)
    _match_again(run)


@transaction.atomic
def add_row(run: ReconRun, values: dict, user, *, credit_note: bool = False) -> None:
    """Add a bill the uploaded register left out, and match again."""
    _uploaded_only(run)
    if not run.register_document_id:
        raise GstError("Upload the purchase register first.")
    values = _check(run, values)
    last = run.register_rows.order_by("-source_row").values_list("source_row", flat=True).first() or 0
    gstin = values.pop("gstin")
    row = RegisterInvoice(firm_id=run.firm_id, run=run, section=(Section.CDN if credit_note else Section.B2B).value, source_row=last + 1, **values)
    row.set_gstin(gstin)
    if _same_document(run, row):
        raise GstError("The register already has this supplier's bill under that number. Correct that row instead.")
    # The same bill under a missing or mistyped GSTIN has another key. Adding it again would claim its credit twice.
    for other in run.register_rows.all():
        if _one_bill(other, row):
            raise GstError(f"The register already has bill {other.invoice_no} from {other.supplier_name or 'a supplier with no name'} with another GSTIN or none. If it is this bill, edit that row and correct its GSTIN.")
    row.save()
    _record(run, services.row_key(row), f"Added to the register: taxable value {_shown('taxable_paise', row.taxable_paise)}, GST {_shown('igst_paise', sum(_figures(row)[1:]) or None)}", user)
    _match_again(run)


def register_replaced(run: ReconRun, before: list, after: list, user) -> None:
    """The register was loaded again. Where a document a person decided on now has other figures, the decision ends, and says why."""
    held = set(run.decisions.exclude(match_key="").exclude(kind=DecisionKind.NOTE).values_list("match_key", flat=True))
    if not held:
        return
    old, new = defaultdict(list), defaultdict(list)
    for rows, by_key in ((before, old), (after, new)):
        for row in rows:
            by_key[services.row_key(row)].append(_figures(row))
    for key in sorted(held & set(old) & set(new)):
        if sorted(old[key]) != sorted(new[key]):
            _record(run, key, "The register was loaded again with other figures for this bill", user)


def by_document(run: ReconRun) -> dict[str, list[dict]]:
    """Every correction made on the run, by the document's key, oldest first."""
    out = defaultdict(list)
    for d in run.decisions.filter(kind=DecisionKind.EDIT).select_related("decided_by").order_by("created_at", "id"):
        out[d.match_key].append({"note": d.note, "at": d.created_at.isoformat()})
    return out
