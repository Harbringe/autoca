"""The GSTR-1 working for a month: B2B, B2C, credit notes, documents, and agreement with the 3B outward figure."""

from __future__ import annotations

import pytest

from api.tests.test_bills import base, make_ledger, make_party, post_bill, valid_gstin

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures("fixture_adapters")]


def gstr1(api, client, m="2025-10"):
    done = api.get(f"{base(client)}/reports/gstr1/", {"month": m})
    assert done.status_code == 200, done.content
    return done.json()


def sale(party, ledger, ref, taxable, *, kind="SALES", cgst=0, sgst=0, igst=0):
    return {
        "kind": kind, "party": party["id"], "reference": ref, "bill_date": "2025-10-05",
        "heads": [{"ledger": ledger["id"], "amount_paise": taxable}], "cgst_paise": cgst, "sgst_paise": sgst, "igst_paise": igst,
    }


@pytest.fixture
def parties(api, client_record):
    registered = make_party(api, client_record, "Mehta Stores", role="CUSTOMER", gstin=valid_gstin("27AAAAA0000A1Z"))
    walk_in = make_party(api, client_record, "Walk In", role="CUSTOMER", gstin="")
    return registered, walk_in, make_ledger(api, client_record, "Sales", "SALES")


def test_sales_fall_into_b2b_b2cl_and_b2cs_and_agree_with_the_3b_outward_figure(api, client_record, parties):
    registered, walk_in, sales = parties
    assert post_bill(api, client_record, sale(registered, sales, "B-1", 10_000_00, cgst=90_000, sgst=90_000)).status_code == 201
    assert post_bill(api, client_record, sale(walk_in, sales, "C-1", 3_000_000_00 // 10, igst=54_000_00)).status_code == 201  # large, inter-state
    assert post_bill(api, client_record, sale(walk_in, sales, "C-2", 5_000_00, cgst=45_000, sgst=45_000)).status_code == 201
    body = gstr1(api, client_record)
    assert [r["number"] for r in body["b2b"]["rows"]] == ["B-1"] and body["b2b"]["rows"][0]["gstin"]
    assert [r["number"] for r in body["b2cl"]["rows"]] == ["C-1"]
    assert body["b2cs"]["rows"] == [{"supply": "Intra-state", "pos": "", "rate": "18", "taxable_paise": 5_000_00, "igst_paise": 0, "cgst_paise": 45_000, "sgst_paise": 45_000, "cess_paise": 0}]
    assert body["agrees_with_3b"] is True
    assert [(d["from"], d["to"], d["count"]) for d in body["documents"]] == [("B-1", "B-1", 1), ("C-1", "C-2", 2)]  # a row for each series


def test_a_credit_note_is_listed_with_the_sign_of_a_reduction_and_taxless_sales_go_to_table_8(api, client_record, parties):
    registered, walk_in, sales = parties
    post_bill(api, client_record, sale(registered, sales, "B-1", 10_000_00, cgst=90_000, sgst=90_000))
    assert post_bill(api, client_record, sale(registered, sales, "CN-1", 1_000_00, kind="CREDIT_NOTE", cgst=9_000, sgst=9_000)).status_code == 201
    post_bill(api, client_record, sale(walk_in, sales, "X-1", 2_000_00))
    body = gstr1(api, client_record)
    assert body["credit_notes_registered"]["rows"][0]["taxable_paise"] == -1_000_00
    assert body["exempt_nil_non_gst"]["untaxed_sales_paise"] == 2_000_00
    assert body["agrees_with_3b"] is True


def test_a_bad_month_is_refused(api, client_record):
    assert api.get(f"{base(client_record)}/reports/gstr1/", {"month": "2025-00"}).status_code == 400


def cash_sale(client_record, taxable, cgst, sgst, *, voucher="SALES", day=31):
    """A day's cash sales as Tally keeps them: one voucher on the sales and tax ledgers, with no party and no invoice."""
    import datetime

    from django.utils import timezone

    from classify.models import LedgerAccount, LedgerGroup
    from core.db.session import firm_context
    from ledger.models import Direction, JournalEntry, JournalLine

    sign = (Direction.DEBIT, Direction.CREDIT) if voucher == "SALES" else (Direction.CREDIT, Direction.DEBIT)
    with firm_context(client_record.firm_id):
        def ledger(name, group):
            return LedgerAccount.objects.get_or_create(firm_id=client_record.firm_id, client=client_record, name=name, defaults={"group": group})[0]

        entry = JournalEntry.objects.create(
            firm_id=client_record.firm_id, client=client_record, entry_no=900 + day, financial_year=2025, entry_date=datetime.date(2025, 10, day),
            voucher_type="Sales" if voucher == "SALES" else "Credit Note", approved_at=timezone.now(), narration="Cash sales",
        )
        lines = [
            (ledger("Cash", LedgerGroup.CASH), sign[0], taxable + cgst + sgst), (ledger("Cash Sales", LedgerGroup.SALES), sign[1], taxable),
            (ledger("OUTPUT CGST", LedgerGroup.DUTIES_AND_TAXES), sign[1], cgst), (ledger("OUTPUT SGST", LedgerGroup.DUTIES_AND_TAXES), sign[1], sgst),
        ]
        JournalLine.objects.bulk_create(
            [JournalLine.build(entry=entry, ledger_account=a, direction=d, amount_paise=p) for a, d, p in lines if p]
        )


def test_cash_sales_with_no_invoice_are_in_b2cs_and_agree_with_the_3b_figure(api, client_record, parties):
    cash_sale(client_record, 100_000_00, 2_500_00, 2_500_00)
    body = gstr1(api, client_record)
    assert body["b2cs"]["rows"] == [
        {"supply": "Intra-state", "pos": "", "rate": "5", "taxable_paise": 100_000_00, "igst_paise": 0, "cgst_paise": 2_500_00, "sgst_paise": 2_500_00, "cess_paise": 0}
    ]
    assert body["agrees_with_3b"] is True


def test_a_small_unregistered_credit_note_is_netted_into_b2cs(api, client_record, parties):
    _, walk_in, sales = parties
    post_bill(api, client_record, sale(walk_in, sales, "C-1", 5_000_00, cgst=45_000, sgst=45_000))
    assert post_bill(api, client_record, sale(walk_in, sales, "CN-1", 1_000_00, kind="CREDIT_NOTE", cgst=9_000, sgst=9_000)).status_code == 201
    body = gstr1(api, client_record)
    assert body["credit_notes_unregistered"]["rows"] == []
    assert body["b2cs"]["rows"][0]["taxable_paise"] == 4_000_00 and body["b2cs"]["rows"][0]["cgst_paise"] == 36_000
    assert body["agrees_with_3b"] is True


@pytest.mark.parametrize("month, table", [("2024-07", "b2cs"), ("2024-08", "b2cl")])
def test_the_b2c_large_limit_fell_to_one_lakh_from_august_2024(api, client_record, parties, month, table):
    _, walk_in, sales = parties
    body = {**sale(walk_in, sales, "C-9", 150_000_00, igst=27_000_00), "bill_date": f"{month}-05"}
    assert post_bill(api, client_record, body).status_code == 201
    assert len(gstr1(api, client_record, month)[table]["rows"]) == 1
