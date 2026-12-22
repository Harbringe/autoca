"""The purchase register, taken from the books instead of from a file.

A register uploaded as a spreadsheet is a second copy of what the books already say, typed or exported separately, and the
two can quietly disagree. When the invoices are booked as bills, the register for a return month *is* those bills: this
builds the run's register rows from them, so what is matched against GSTR-2B is exactly what the books hold, and a bill
missing from the register cannot happen.

Which bills belong to which return: a bill carries a blind index of the client's own GSTIN it was booked under
(``Bill.own_gstin_hash``), so it lands in the right return without the books importing anything from here. A bill booked
with no GSTIN belongs to the client's only registration when it has just one; with several, it is left out and counted, so
the person can see what was not assigned rather than have it guessed.

This module reads ``ledger`` but nothing outside ``gst/`` imports it, so the add-on stays removable.
"""

from __future__ import annotations

from dataclasses import dataclass

from django.db import transaction
from django.db.models import Q

from classify.models import LedgerGroup
from gst import corrections
from gst.matching import Section
from gst.models import GstRegistration, ReconRun, RegisterInvoice
from gst.services import _require_open
from ledger.models import Bill, BillKind, Direction, JournalLine
from ledger.tally_plan import REVERSE_CHARGE


@dataclass(frozen=True)
class BooksLoad:
    rows: int
    #: Bills in the month with no GSTIN of the client's, left out because the client has several registrations.
    unassigned: int


@transaction.atomic
def load_register_from_books(run: ReconRun, user=None) -> BooksLoad:
    """Replace the run's register rows with the return's purchase bills (the month, or a quarterly filer's quarter) and the debit notes that reverse purchases."""
    _require_open(run)
    rows, unassigned = rows_from_books(run)
    before = list(run.register_rows.all())
    run.register_rows.all().delete()
    RegisterInvoice.objects.bulk_create(rows)
    corrections.register_replaced(run, before, rows, user)
    # The books are the source, so there is no uploaded file to point at: the run records that its register is the books.
    run.register_document = None
    run.register_from_books = True
    run.save(update_fields=["register_document", "register_from_books"])
    return BooksLoad(rows=len(rows), unassigned=unassigned)


def rows_from_books(run: ReconRun) -> tuple[list[RegisterInvoice], int]:
    """The register rows the books give for the run's return, unsaved, and how many bills no GSTIN could be told for.

    ``run`` need not be saved either: the year's reconciliation reads a month nobody has started a run for."""
    only_registration = GstRegistration.objects.filter(client=run.client).count() == 1
    first, after = run.covers  # the month, or a quarterly filer's whole quarter
    month = Q(bill_date__gte=first, bill_date__lt=after)
    kinds = Q(kind__in=[BillKind.PURCHASE, BillKind.DEBIT_NOTE])
    base = Bill.objects.filter(firm_id=run.firm_id, client=run.client).filter(month, kinds).select_related("party")

    # Booked under this GSTIN, or put under it by a person since.
    mine = Q(own_gstin_hash=run.registration.gstin_hash) | Q(supply_detail__own_gstin_hash=run.registration.gstin_hash)
    if only_registration:
        mine |= Q(own_gstin_hash="")
    bills = list(base.filter(mine).order_by("bill_date", "created_at"))
    unassigned = 0 if only_registration else base.filter(own_gstin_hash="").exclude(supply_detail__own_gstin_hash__gt="").count()

    carried = _booked_without_a_bill(run, first, after)
    if not only_registration:
        # An entry with no bill names none of our GSTINs, so with several it is counted rather than guessed.
        unassigned, carried = unassigned + len(carried), []

    rows = []
    for position, bill in enumerate(bills, start=1):
        row = RegisterInvoice(
            firm_id=run.firm_id,
            run=run,
            invoice_no=bill.reference[:64],
            invoice_date=bill.bill_date,
            supplier_name=bill.party.canonical_name[:255],
            # A debit note the client raises on a supplier is that supplier's credit note: it reduces the credit claimed.
            section=(Section.CDN if bill.kind == BillKind.DEBIT_NOTE else Section.B2B).value,
            taxable_paise=bill.taxable_paise,
            igst_paise=bill.igst_paise,
            cgst_paise=bill.cgst_paise,
            sgst_paise=bill.sgst_paise,
            cess_paise=bill.cess_paise,
            source_row=position,
            rcm=bill.rcm,
            source="Debit note register" if bill.kind == BillKind.DEBIT_NOTE else "Purchase register",
        )
        row.set_gstin(bill.party.gstin)
        rows.append(row)
    for fields, gstin in carried:
        row = RegisterInvoice(
            firm_id=run.firm_id, run=run, section=Section.B2B.value, source_row=len(rows) + 1, **fields
        )
        row.set_gstin(gstin)
        rows.append(row)
    return rows, unassigned


def _booked_without_a_bill(run: ReconRun, first, after) -> list[tuple[dict, str]]:
    """Reverse-charge expense booked as a journal or a payment (transport, usually), which makes no bill.

    An entry counts when it debits an expense ledger kept for reverse charge. The tax is whatever it debits to the CGST, SGST,
    IGST and cess ledgers; it is ours to pay only when the same entry also credits a tax ledger. Returns the register fields
    with each supplier's GSTIN.
    """
    wanted = (
        JournalLine.objects.filter(
            entry__firm_id=run.firm_id,
            entry__client=run.client,
            entry__entry_date__gte=first,
            entry__entry_date__lt=after,
            entry__bill__isnull=True,
            entry__superseded_by_set__isnull=True,
            direction=Direction.DEBIT,
            ledger_account__name__iregex=REVERSE_CHARGE,
        )
        .exclude(ledger_account__group=LedgerGroup.DUTIES_AND_TAXES)
        .values_list("entry_id", flat=True)
    )
    by_entry: dict = {}
    for line in (
        JournalLine.objects.filter(entry_id__in=wanted)
        .select_related("entry", "entry__tally_voucher", "ledger_account", "party")
        .order_by("entry__entry_date", "entry__created_at", "created_at")
    ):
        by_entry.setdefault(line.entry_id, []).append(line)

    out = []
    for lines in by_entry.values():
        entry = lines[0].entry
        tax = {"igst_paise": 0, "cgst_paise": 0, "sgst_paise": 0, "cess_paise": 0}
        taxable, owed_by_us, source, party = 0, False, "", None
        for line in lines:
            name = line.ledger_account.name.lower()
            is_tax = line.ledger_account.group == LedgerGroup.DUTIES_AND_TAXES
            if line.direction == Direction.CREDIT:
                party = party or line.party
                owed_by_us = owed_by_us or (is_tax and ("gst" in name or "rcm" in name))
            elif not is_tax:
                taxable += line.amount_paise
                source = source or line.ledger_account.name
            else:
                head = next((h for h in ("cgst", "sgst", "utgst", "igst", "cess") if h in name), None)
                if head:
                    tax[f"{'sgst' if head == 'utgst' else head}_paise"] += line.amount_paise
        link = getattr(entry, "tally_voucher", None)
        number = (link.reference or link.tally_number) if link else ""
        fields = {
            "invoice_no": (number or str(entry.entry_no))[:64],
            "invoice_date": entry.entry_date,
            "supplier_name": party.canonical_name[:255] if party else "",
            "taxable_paise": taxable,
            "rcm": owed_by_us,
            "source": source[:128],
            **tax,
        }
        out.append((fields, party.gstin if party else ""))
    return out
