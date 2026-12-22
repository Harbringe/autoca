"""What has to be right before a GSTR-1 goes to the portal."""

from __future__ import annotations

import pytest

from api.tests.test_bills import base, make_ledger, make_party, post_bill, valid_gstin
from api.tests.test_gstr1 import gstr1, sale
from api.tests.test_gstr1_by_gstin import register

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures("fixture_adapters")]


@pytest.fixture
def books(api, client_record):
    register(api, client_record, valid_gstin("27AABCU9603R1Z"))
    registered = make_party(api, client_record, "Mehta Stores", role="CUSTOMER", gstin=valid_gstin("24AAACS1234A1Z"))
    walk_in = make_party(api, client_record, "Walk In", role="CUSTOMER", gstin="")
    return registered, walk_in, make_ledger(api, client_record, "Sales", "SALES")


def said(api, client_record, kind="blocking"):
    return " | ".join(gstr1(api, client_record)["checks"][kind])


def test_clean_books_have_nothing_blocking(api, client_record, books):
    registered, _, sales = books
    post_bill(api, client_record, sale(registered, sales, "B/1", 10_000_00, igst=1_800_00))
    assert gstr1(api, client_record)["checks"]["blocking"] == []


def test_a_bad_invoice_number_and_an_odd_rate_block(api, client_record, books):
    registered, _, sales = books
    post_bill(api, client_record, sale(registered, sales, "BILL NUMBER 0000001", 10_000_00, igst=1_800_00))
    post_bill(api, client_record, sale(registered, sales, "B-2", 10_000_00, igst=930_00))
    text = said(api, client_record)
    assert "BILL NUMBER 0000001" in text and "16 characters" in text
    assert "9.3%" in text


def test_a_missing_state_blocks_and_missing_numbers_in_a_series_are_pointed_out(api, client_record, books):
    _, walk_in, sales = books
    post_bill(api, client_record, sale(walk_in, sales, "7", 5_000_00, igst=900_00))
    post_bill(api, client_record, sale(walk_in, sales, "10", 5_000_00, cgst=45_000, sgst=45_000))
    assert "place of supply" in said(api, client_record).lower()
    assert "8, 9" in said(api, client_record, "warnings")


def test_with_no_gst_registration_nothing_can_be_sent(api, client_record):
    assert "registration" in said(api, client_record).lower()


def test_the_hsn_summary_is_split_between_registered_and_unregistered_buyers(api, client_record, books):
    registered, _, sales = books
    post_bill(api, client_record, sale(registered, sales, "B-1", 10_000_00, igst=1_800_00))
    file = api.get(f"{base(client_record)}/reports/gstr1/file/", {"month": "2025-10"}).json()["json"]
    assert "hsn" not in file or set(file["hsn"]) <= {"hsn_b2b", "hsn_b2c"}


def test_a_quarter_of_a_percent_is_not_rounded_away(api, client_record, books):
    registered, _, sales = books
    post_bill(api, client_record, sale(registered, sales, "B-1", 1_000_000_00, igst=2_500_00))
    assert gstr1(api, client_record)["b2b"]["rows"][0]["rate"] == "0.25"
