"""What a Tally import leaves in the books is what GSTR-2B is matched against: the supplier's own invoice number, the
reverse-charge flag, and transport booked as a journal."""

from __future__ import annotations

import pytest

from api.tests.test_gst_api import ACME, ME, _start
from api.tests.test_tally_vouchers_api import post_run, upload
from classify.models import LedgerGroup as G
from classify.models import Party
from core.db.session import firm_context
from gst.models import RegisterInvoice
from ledger.models import Bill
from ledger.tests.support import make_ledger
from ledger.tests.tally_voucher_xml import line, voucher

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures("fixture_adapters")]


@pytest.fixture
def chart(firm, client_record):
    with firm_context(firm.pk):
        for name, group in [
            ("Zed Supplies", G.CREDITOR), ("Quick Carriers", G.CREDITOR), ("Purchases", G.PURCHASE),
            ("Input CGST", G.DUTIES_AND_TAXES), ("Input SGST", G.DUTIES_AND_TAXES),
            ("RCM CGST Payable", G.DUTIES_AND_TAXES), ("RCM SGST Payable", G.DUTIES_AND_TAXES),
            ("Transport Expenses 5% Rcm", G.INDIRECT_EXPENSE), ("Rent", G.INDIRECT_EXPENSE),
        ]:
            make_ledger(client_record, name, group)


def purchase(guid, number, *, reference="", bills=(), extra=(), tax=9.0):
    party = line("Zed Supplies", -(100.0 + 2 * tax), party=True, bills=list(bills))
    return voucher(
        guid=guid, vtype="Purchase", number=number, date="20260812", party="Zed Supplies", gstin=ACME, own_gstin=ME,
        reference=reference,
        lines=[party, line("Purchases", 100.0), line("Input CGST", tax), line("Input SGST", tax), *extra],
    )


def transport(guid, number="7", reference="LR-5501"):
    return voucher(
        guid=guid, vtype="Journal", number=number, date="20260814", party="Quick Carriers", gstin=ACME, own_gstin=ME,
        reference=reference,
        lines=[
            line("Transport Expenses 5% Rcm", 1000.0), line("Input CGST", 25.0), line("Input SGST", 25.0),
            line("Quick Carriers", -1050.0, party=True),
        ],
    )


def imported(api, firm, client_record, *vouchers):
    run = upload(api, client_record, list(vouchers)).json()
    queued, done = post_run(api, client_record, run["id"])
    assert queued.status_code == 202 and done["status"] == "CONFIRMED", done


def register(api, firm, client_record):
    base, run = _start(api, client_record)
    loaded = api.post(f"{base}/runs/{run}/register-from-books/")
    assert loaded.status_code == 200, loaded.content
    with firm_context(firm.pk):
        return list(RegisterInvoice.objects.filter(run_id=run).order_by("source_row")), loaded.json()


def test_a_purchase_bill_carries_the_suppliers_invoice_number_not_tallys_own(api, firm, client_record, chart):
    imported(api, firm, client_record, purchase("g1", "17", reference="ZS/881"), purchase("g2", "18"))
    with firm_context(firm.pk):
        assert sorted(b.reference for b in Bill.objects.filter(client=client_record)) == ["18", "ZS/881"]


def test_the_name_tally_gave_the_bill_wins_so_payments_still_find_it(api, firm, client_record, chart):
    imported(api, firm, client_record, purchase("g1", "17", reference="ref-x", bills=[("ZS-9", "New Ref", 118.0)]))
    with firm_context(firm.pk):
        assert [b.reference for b in Bill.objects.filter(client=client_record)] == ["ZS-9"]


def test_a_reverse_charge_purchase_keeps_its_tax_and_is_flagged(api, firm, client_record, chart):
    voucher_ = purchase("g1", "19", extra=[line("RCM CGST Payable", -9.0), line("RCM SGST Payable", -9.0)])
    # Under reverse charge the supplier is owed the goods only; the tax is booked in and out on our side.
    voucher_["lines"][0] = line("Zed Supplies", -100.0, party=True)
    imported(api, firm, client_record, voucher_)
    with firm_context(firm.pk):
        bill = Bill.objects.get(client=client_record)
    assert (bill.rcm, bill.taxable_paise, bill.cgst_paise, bill.sgst_paise, bill.total_paise) == (True, 100_00, 9_00, 9_00, 100_00)


def test_transport_booked_as_a_journal_is_in_the_register(api, firm, client_record, chart):
    imported(api, firm, client_record, transport("t1"), purchase("g1", "17"))

    rows, body = register(api, firm, client_record)

    assert body["rows"] == 2
    carried = rows[1]
    assert (carried.invoice_no, carried.supplier_name, carried.gstin, carried.source) == (
        "LR-5501", "Quick Carriers", ACME, "Transport Expenses 5% Rcm",
    )
    assert (carried.taxable_paise, carried.cgst_paise, carried.sgst_paise, carried.rcm) == (1000_00, 25_00, 25_00, False)
    assert rows[0].source == "Purchase register"
    with firm_context(firm.pk):
        assert Party.objects.get(client=client_record, canonical_name="Quick Carriers").gstin == ACME


def test_a_journal_without_a_reverse_charge_ledger_stays_out(api, firm, client_record, chart):
    rent = voucher(
        guid="j1", vtype="Journal", number="3", date="20260814", party="Quick Carriers",
        lines=[line("Rent", 500.0), line("Quick Carriers", -500.0, party=True)],
    )
    imported(api, firm, client_record, rent, purchase("g1", "17"))

    rows, _ = register(api, firm, client_record)

    assert [r.invoice_no for r in rows] == ["17"]
