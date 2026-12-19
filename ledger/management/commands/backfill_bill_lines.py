"""Keep the lines and details of bills booked before they had records of their own, from the invoices they were read from.

    python manage.py backfill_bill_lines --firm <uuid>            # a preview: nothing is written
    python manage.py backfill_bill_lines --firm <uuid> --apply

Safe to run again: a bill that has lines, or details, keeps the ones it has. No posting, stock item or ledger is made or changed.
"""

from __future__ import annotations

from django.core.management.base import BaseCommand
from django.db import transaction

from core.db.session import firm_context
from ledger import bill_records
from ledger.invoice_intake import fields_of
from ledger.models import Bill, BillDetail, BillLine, InvoiceReading


class Command(BaseCommand):
    help = "Store the item lines and details of bills already booked from an invoice file."

    def add_arguments(self, parser):
        parser.add_argument("--firm", required=True)
        parser.add_argument("--client", default="", help="Only this client, by id.")
        parser.add_argument("--apply", action="store_true", help="Write them. Without it, only say how many there are.")

    def handle(self, *args, firm, client, apply, **options):
        with firm_context(firm):
            scope = {"firm_id": firm, **({"client_id": client} if client else {})}
            have_lines = set(BillLine.objects.filter(**scope).values_list("bill_id", flat=True))
            have_details = set(BillDetail.objects.filter(**scope).values_list("bill_id", flat=True))
            lines = details = 0
            for reading in InvoiceReading.objects.filter(**scope, bill__isnull=False).select_related("bill__client"):
                bill: Bill = reading.bill
                fields = fields_of(reading)
                items = [] if bill.pk in have_lines else [i for i in fields.get("items") or [] if str(i.get("description") or "").strip()]
                extra = {} if bill.pk in have_details else bill_records.details_from_reading(fields)
                lines += len(items)
                details += bool(extra)
                if apply and (items or extra):
                    with transaction.atomic():
                        bill_records.save(bill, items, extra)
            verb = "Stored" if apply else "Would store"
            self.stdout.write(f"{verb} {lines} line(s) and the details of {details} bill(s)")
