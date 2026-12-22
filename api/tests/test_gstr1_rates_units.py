"""What the return needs from an invoice's item lines: each rate on its own, the portal's unit codes, and number series in order."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from api.tests.test_bills import base, make_ledger, make_party, post_bill, valid_gstin
from api.tests.test_gstr1_by_gstin import KARNATAKA, MAHARASHTRA, register, report, sale
from ledger import gstr1
from ledger.gst_uqc import uqc
from ledger.models import MasterChange


@pytest.mark.parametrize(
    ("unit", "hsn", "code"),
    [("kg", "1507", "KGS"), ("Litre", "1507", "LTR"), ("Ltr.", "", "LTR"), ("Pcs", "", "PCS"), ("Tin", "", "OTH"), ("", "", "OTH"), ("NOS", "", "NOS"), ("Nos", "998399", "NA")],
)
def test_a_printed_unit_becomes_a_code_the_portal_knows(unit, hsn, code):
    assert uqc(unit, hsn) == code


def bill(taxable, cgst, sgst, reference="A-1"):
    return SimpleNamespace(pk=reference, reference=reference, kind="SALES", taxable_paise=taxable, igst_paise=0, cgst_paise=cgst, sgst_paise=sgst, cess_paise=0)


LINES = [{"amount_paise": 1000_00, "gst_rate": 5, "hsn_sac": "1507", "unit": "kg", "quantity": "10"}, {"amount_paise": 500_00, "gst_rate": 18, "hsn_sac": "3401", "unit": "pcs", "quantity": "4"}]


def test_an_invoice_with_two_rates_is_split_and_adds_back_to_what_was_booked():
    booked = bill(1500_00, 70_00, 70_00)
    parts = gstr1._parts(booked, LINES)
    assert [(p["rate"], p["taxable_paise"], p["cgst_paise"]) for p in parts] == [("5", 1000_00, 25_00), ("18", 500_00, 45_00)]
    rows, without = gstr1._hsn([booked], {"A-1": LINES})
    assert without == 0 and [(r["hsn"], r["unit"], r["rate"], r["cgst_paise"]) for r in rows] == [("1507", "KGS", "5", 25_00), ("3401", "PCS", "18", 45_00)]


def test_lines_that_do_not_explain_the_tax_are_not_trusted_to_split_it():
    assert len(gstr1._parts(bill(1500_00, 100_00, 100_00), LINES)) == 1


def test_invoice_numbers_are_in_number_order_and_by_series():
    bills = [bill(1, 0, 0, n) for n in ("A-9", "A-10", "A-2", "B-1")]
    got = gstr1._documents(bills, "", "x", {b.pk: "" for b in bills})
    assert [(d["from"], d["to"], d["count"]) for d in got] == [("A-2", "A-10", 3), ("B-1", "B-1", 1)]


@pytest.mark.django_db
@pytest.mark.usefixtures("fixture_adapters")
def test_sales_under_no_gstin_stop_the_return_until_a_person_says_whose_they_are(api, client_record):
    mh, ka = register(api, client_record, MAHARASHTRA), register(api, client_record, KARNATAKA)
    buyer = make_party(api, client_record, "Mehta Stores", role="CUSTOMER", gstin=valid_gstin("27AAAAA0000A1Z"))
    sales = make_ledger(api, client_record, "Sales", "SALES")
    for ref, own in (("MH-1", MAHARASHTRA), ("LOOSE-1", "")):
        assert post_bill(api, client_record, sale(buyer, sales, ref, 10_000_00, own)).status_code == 201
    before = report(api, client_record, "gstr1", mh)
    assert [b["number"] for b in before["unassigned_bills"]] == ["LOOSE-1"]
    assert any("Choose the GSTIN" in line for line in before["checks"]["blocking"])

    at, loose = f"{base(client_record)}/reports/bills-gstin/", before["unassigned_bills"][0]["bill"]
    named = before["b2b"]["rows"][0]["bill"]
    assert api.put(at, {"bills": [named], "registration": ka["id"]}, format="json").status_code == 400
    assert api.put(at, {"bills": [loose], "registration": mh["id"]}, format="json").status_code == 204
    after = report(api, client_record, "gstr1", mh)
    assert [r["number"] for r in after["b2b"]["rows"]] == ["LOOSE-1", "MH-1"] and after["unassigned"] == 0
    assert after["agrees_with_3b"] is True and not any("GSTIN" in line for line in after["checks"]["blocking"])
    assert report(api, client_record, "gstr1", ka)["b2b"]["rows"] == []
    assert MasterChange.objects.filter(client=client_record, label="GSTIN of LOOSE-1").exists()
