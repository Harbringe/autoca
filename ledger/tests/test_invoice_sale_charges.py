"""A sale booked by the system from its file is never short of what the file charges outside its value."""

from __future__ import annotations

import json

import pytest

from classify.models import PartyRole
from core.crypto import encrypt_for_firm
from documents.models import Document, DocumentKind
from ledger import invoice_intake
from ledger.invoice_intake import PAYLOAD_PURPOSE
from ledger.models import Bill, InvoiceReading
from ledger.tests.test_approval import (  # noqa: F401  (fixtures)
    client,
    firm,
    ledger,
    membership_for,
    senior,
)
from ledger.tests.test_billing import books, make_party  # noqa: F401  (fixtures)

pytestmark = pytest.mark.django_db

CUSTOMER_GSTIN = "29AABCC9999D1Z"


def reading_of(books, **charges):
    from core.identifiers import gstin_check_character

    gstin = CUSTOMER_GSTIN + gstin_check_character(CUSTOMER_GSTIN)
    make_party(books, "Cee Retail", PartyRole.CUSTOMER, gstin=gstin)
    fields = {
        "counterparty_gstin": gstin, "buyer_name": "Cee Retail", "invoice_no": "AC/12", "invoice_date": "2025-10-01",
        "taxable_paise": 100_000_00, "cgst_paise": 9_000_00, "sgst_paise": 9_000_00, "total_paise": 118_000_00 + sum(charges.values()),
        **charges,
    }
    document = Document.objects.create(firm_id=books.firm_id, client=books, kind=DocumentKind.SALES_INVOICE, sha256="s" * 64)
    return InvoiceReading.objects.create(
        firm_id=books.firm_id, client=books, document=document, kind="SALES", proved=True,
        payload_enc=encrypt_for_firm(json.dumps(fields), books.firm_id, PAYLOAD_PURPOSE),
    )


@pytest.mark.parametrize("charge", ["other_charges_paise", "tcs_paise"])
def test_a_sale_with_charges_outside_its_value_waits_for_a_person(books, senior, charge):
    reason = invoice_intake._book(reading_of(books, **{charge: 500_00}), senior)

    assert "500.00" in reason and "part of the value" in reason
    assert not Bill.objects.exists()


def test_a_sale_with_no_such_charges_is_booked(books, senior):
    assert invoice_intake._book(reading_of(books), senior) == ""
    assert Bill.objects.get().total_paise == 118_000_00
