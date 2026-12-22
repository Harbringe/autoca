"""A client with several GSTINs files a GSTR-1 and a GSTR-3B for each: one registration's sales never land in another's."""

from __future__ import annotations

import pytest

from api.tests.test_bills import base, make_ledger, make_party, post_bill, valid_gstin

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures("fixture_adapters")]

MAHARASHTRA = valid_gstin("27AABCU9603R1Z")
KARNATAKA = valid_gstin("29AABCU9603R1Z")


def register(api, client, gstin):
    done = api.post(f"{base(client)}/gst/registrations/", {"gstin": gstin}, format="json")
    assert done.status_code == 201, done.content
    return done.json()


def report(api, client, name, registration=None, month="2025-10"):
    params = {"month": month, **({"registration": registration["id"]} if registration else {})}
    done = api.get(f"{base(client)}/reports/{name}/", params)
    assert done.status_code == 200, done.content
    return done.json()


def sale(party, ledger, ref, taxable, own_gstin=""):
    tax = taxable * 9 // 100
    return {
        "kind": "SALES", "party": party["id"], "reference": ref, "bill_date": "2025-10-05",
        "heads": [{"ledger": ledger["id"], "amount_paise": taxable}], "cgst_paise": tax, "sgst_paise": tax, "own_gstin": own_gstin,
    }


@pytest.fixture
def two_gstins(api, client_record):
    mh, ka = register(api, client_record, MAHARASHTRA), register(api, client_record, KARNATAKA)
    buyer = make_party(api, client_record, "Mehta Stores", role="CUSTOMER", gstin=valid_gstin("27AAAAA0000A1Z"))
    sales = make_ledger(api, client_record, "Sales", "SALES")
    for ref, taxable, own in (("MH-1", 10_000_00, MAHARASHTRA), ("KA-1", 7_000_00, KARNATAKA), ("LOOSE-1", 1_000_00, "")):
        assert post_bill(api, client_record, sale(buyer, sales, ref, taxable, own)).status_code == 201
    return mh, ka


def test_each_gstin_gets_only_its_own_sales_and_the_unassigned_ones_are_counted(api, client_record, two_gstins):
    mh, ka = two_gstins
    for reg, number, taxable in ((mh, "MH-1", 10_000_00), (ka, "KA-1", 7_000_00)):
        body = report(api, client_record, "gstr1", reg)
        assert [r["number"] for r in body["b2b"]["rows"]] == [number]
        assert body["registration"]["id"] == reg["id"] and body["unassigned"] == 1
        assert body["agrees_with_3b"] is True and body["taxable_in_3b_paise"] == taxable
        assert report(api, client_record, "gstr3b", reg)["outward_taxable"]["taxable_paise"] == taxable
    assert {r["gstin"] for r in body["registrations"]} == {MAHARASHTRA, KARNATAKA}


def test_the_return_file_carries_the_chosen_gstin_and_only_its_invoices(api, client_record, two_gstins):
    mh, ka = two_gstins
    file = report(api, client_record, "gstr1/file", ka)["json"]
    assert file["gstin"] == KARNATAKA
    assert [inv["inum"] for party in file["b2b"] for inv in party["inv"]] == ["KA-1"]


def test_with_one_gstin_a_sale_booked_without_it_still_belongs_to_it(api, client_record):
    register(api, client_record, MAHARASHTRA)
    buyer = make_party(api, client_record, "Mehta Stores", role="CUSTOMER", gstin=valid_gstin("27AAAAA0000A1Z"))
    sales = make_ledger(api, client_record, "Sales", "SALES")
    post_bill(api, client_record, sale(buyer, sales, "A-1", 10_000_00))
    body = report(api, client_record, "gstr1")
    assert [r["number"] for r in body["b2b"]["rows"]] == ["A-1"] and body["unassigned"] == 0


def test_entered_figures_are_kept_for_each_gstin(api, client_record, two_gstins):
    mh, ka = two_gstins
    url = f"{base(client_record)}/reports/gstr3b/?month=2025-10&registration={ka['id']}"
    assert api.put(url, {"exempt_paise": 500_00}, format="json").status_code == 200
    assert report(api, client_record, "gstr3b", ka)["exempt_nil_paise"] == 500_00
    assert report(api, client_record, "gstr3b", mh)["exempt_nil_paise"] == 0


def test_another_clients_registration_is_refused(api, client_record, two_gstins):
    done = api.get(f"{base(client_record)}/reports/gstr1/", {"month": "2025-10", "registration": "00000000-0000-0000-0000-000000000000"})
    assert done.status_code == 400


def test_a_gstin_taken_off_the_client_does_not_make_it_look_like_it_has_two(api, client_record):
    register(api, client_record, MAHARASHTRA)
    wrong = register(api, client_record, KARNATAKA)
    assert api.delete(f"{base(client_record)}/gst/registrations/{wrong['id']}/").status_code < 300
    buyer = make_party(api, client_record, "Mehta Stores", role="CUSTOMER", gstin=valid_gstin("27AAAAA0000A1Z"))
    post_bill(api, client_record, sale(buyer, make_ledger(api, client_record, "Sales", "SALES"), "A-1", 10_000_00))
    body = report(api, client_record, "gstr1")
    assert [r["number"] for r in body["b2b"]["rows"]] == ["A-1"] and body["unassigned"] == 0
    assert [r["gstin"] for r in body["registrations"]] == [MAHARASHTRA]
