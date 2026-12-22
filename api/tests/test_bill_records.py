"""A bill keeps every line and detail printed on it, typed or uploaded, and changing the bill does not lose them."""

from __future__ import annotations

import json

import pytest
from django.core.management import call_command
from django.db import connection

from api.tests.test_bills import base, make_ledger, make_party, post_bill, voucher
from core.crypto import encrypt_for_firm
from core.db.session import firm_context
from ledger import bill_records, inventory
from ledger.audit import record_master_change
from ledger.invoice_intake import PAYLOAD_PURPOSE
from ledger.models import Bill, BillDetail, BillLine, InvoiceReading, StockItem

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures("fixture_adapters")]

LINE = {
    "description": "Namuna Gold Soyabean Ref Oil 1 Ltr 12 Pack", "read_description": "Namuna Gold Soyabean Ref.Oil 1 Ltr Pp (12 Pack)",
    "item_code": "KG112", "pack_size": "12 x 1 LTR", "batch_no": "B-77", "hsn_sac": "1507", "boxes": "50", "pieces": "600",
    "weight": "546", "quantity": "50", "unit": "Box", "rate_paise": 200_000, "discount_paise": 500, "amount_paise": 10_000_000,
    "gst_rate": 5.0, "cgst_paise": 250_000, "sgst_paise": 250_000, "igst_paise": None, "total_paise": 10_500_000,
}
DETAILS = {
    "vehicle_no": "MH12AB1234", "transport_name": "Shree Roadlines", "po_number": "PO-9", "freight_paise": 0, "hamali_paise": 1_500,
    "bank_account_no": "50100012345678", "supplier_address": "12 Market Yard, Pune",
}


@pytest.fixture
def ravi(api, client_record):
    return make_party(api, client_record)


@pytest.fixture
def purchases(api, client_record):
    return make_ledger(api, client_record)


def said(details):
    return {k: v for k, v in details.items() if v}


def booked(api, client_record, ravi, purchases, **extra):
    response = post_bill(api, client_record, voucher(ravi, purchases, **{"items": [LINE], "details": DETAILS, **extra}))
    assert response.status_code == 201, response.content
    return response.json()


def test_a_typed_bill_keeps_every_line_field_and_detail(api, client_record, ravi, purchases):
    bill = booked(api, client_record, ravi, purchases)

    assert {k: v for k, v in bill["items"][0].items() if k in LINE} == LINE
    assert said(bill["details"]) == said(DETAILS)
    again = api.get(f"{base(client_record)}/bills/{bill['id']}/").json()
    assert again["items"] == bill["items"] and again["details"] == bill["details"]


def test_addresses_and_account_numbers_are_not_stored_in_the_clear(api, client_record, firm, ravi, purchases):
    booked(api, client_record, ravi, purchases)
    with firm_context(firm.pk), connection.cursor() as cursor:
        cursor.execute("SELECT row_to_json(d)::text FROM ledger_bill_detail d")
        row = cursor.fetchone()[0]
    assert "MH12AB1234" in row
    assert "50100012345678" not in row and "Market Yard" not in row


def test_the_list_of_bills_does_not_carry_the_private_details(api, client_record, ravi, purchases):
    booked(api, client_record, ravi, purchases)
    assert "50100012345678" not in api.get(f"{base(client_record)}/bills/").content.decode()


def test_changing_a_bill_without_naming_its_lines_keeps_them(api, client_record, ravi, purchases):
    bill = booked(api, client_record, ravi, purchases)
    changed = api.post(f"{base(client_record)}/bills/{bill['id']}/revise/", voucher(ravi, purchases, reference="INV-2"), format="json")
    assert changed.status_code == 200, changed.content
    assert changed.json()["items"] == bill["items"] and changed.json()["details"] == bill["details"]


def test_changing_the_lines_replaces_them(api, client_record, firm, ravi, purchases):
    bill = booked(api, client_record, ravi, purchases)
    body = voucher(ravi, purchases, items=[{**LINE, "quantity": "48"}], details={"vehicle_no": "MH14X1"})
    changed = api.post(f"{base(client_record)}/bills/{bill['id']}/revise/", body, format="json").json()
    assert [i["quantity"] for i in changed["items"]] == ["48"]
    assert said(changed["details"]) == {"vehicle_no": "MH14X1"}
    with firm_context(firm.pk):
        assert BillLine.objects.count() == 1 and BillDetail.objects.count() == 1


def test_removing_a_bill_takes_its_lines_with_it(api, client_record, firm, ravi, purchases):
    bill = booked(api, client_record, ravi, purchases)
    assert api.post(f"{base(client_record)}/bills/{bill['id']}/remove/", {}, format="json").status_code == 204
    with firm_context(firm.pk):
        assert not BillLine.objects.exists() and not BillDetail.objects.exists()


def test_a_typed_bill_counts_in_the_stock_register(api, client_record, firm, ravi, purchases):
    booked(api, client_record, ravi, purchases)
    with firm_context(firm.pk):
        report = inventory.build(client_record, 2025)
    assert [(i.name, i.closing_qty, i.closing_value_paise) for i in report.items] == [(LINE["description"], 50, 10_000_000)]
    assert report.bills_left_out == 0


def test_item_wise_booking_makes_a_tidy_stock_item_and_links_the_line(api, client_record, firm, ravi, purchases):
    bill = booked(api, client_record, ravi, purchases, itemwise=True, items=[{**LINE, "description": LINE["read_description"]}])
    with firm_context(firm.pk):
        item = StockItem.objects.get()
        assert (item.name, item.size, item.packs_per_unit) == ("Namuna Gold Soyabean Ref Oil 1 Ltr 12 Pack", "1 Ltr", 12)
        assert (item.unit, item.hsn_sac, float(item.gst_rate)) == ("Box", "1507", 5.0)
    assert bill["items"][0]["stock_item"] == str(item.pk) and bill["items"][0]["stock_item_name"] == item.name


def test_an_existing_items_name_is_left_alone(api, client_record, firm, ravi, purchases):
    with firm_context(firm.pk):
        made = StockItem.objects.create(firm=firm, client=client_record, name="NAMUNA GOLD SOYABEAN REF.OIL 12X1 LTR")
        record_master_change(client_record, "ITEM", made.pk, "CREATED", label=made.name, before={}, after={}, actor=None)
    booked(api, client_record, ravi, purchases, itemwise=True)
    with firm_context(firm.pk):
        item = StockItem.objects.get()
        assert item.name == "NAMUNA GOLD SOYABEAN REF.OIL 12X1 LTR" and item.hsn_sac == "1507" and item.gst_rate is None


def test_old_bills_are_filled_from_their_readings_once(api, client_record, firm, ravi, purchases):
    from core.tests.factories import _document

    bill = booked(api, client_record, ravi, purchases, items=[], details=None)
    with firm_context(firm.pk):
        fields = {"items": [LINE], "details": {"vehicle_no": "MH12AB1234"}, "supplier_address": "12 Market Yard, Pune"}
        InvoiceReading.objects.create(
            firm=firm, client=client_record, document=_document(firm, client=client_record), kind="PURCHASE", status="BOOKED",
            bill_id=bill["id"], payload_enc=encrypt_for_firm(json.dumps(fields), firm.pk, PAYLOAD_PURPOSE),
        )
        # Before the fill, the reading answers for the bill.
        assert bill_records.lines_of(Bill.objects.get())[0]["batch_no"] == "B-77"
        before = inventory.build(client_record, 2025).items

    call_command("backfill_bill_lines", firm=str(firm.pk))
    with firm_context(firm.pk):
        assert not BillLine.objects.exists()
    for _ in range(2):
        call_command("backfill_bill_lines", firm=str(firm.pk), apply=True)
    with firm_context(firm.pk):
        assert BillLine.objects.count() == 1 and BillDetail.objects.count() == 1
        assert bill_records.details_of(Bill.objects.get()) == {"vehicle_no": "MH12AB1234", "supplier_address": "12 Market Yard, Pune"}
        assert inventory.build(client_record, 2025).items == before


def test_a_bill_whose_tax_is_no_usual_rate_is_booked_with_its_tds(api, client_record, ravi, purchases):
    items = [{"description": f"Sample work {n}", "amount_paise": paise, "gst_rate": 10} for n, paise in enumerate((17_900_000, 34_950_000, 16_245_000, 27_892_000))]
    response = post_bill(api, client_record, voucher(
        ravi, purchases, heads=[{"ledger": purchases["id"], "amount_paise": 96_987_000}], items=items, cgst_paise=4_849_350, sgst_paise=4_849_350,
        tds_paise=1_939_700, tds_section="194C",
    ))

    assert response.status_code == 201, response.content
    bill = response.json()
    assert bill["total_paise"] == 104_746_000 and [i["gst_rate"] for i in bill["items"]] == [10.0] * 4
    lines = api.get(f"{base(client_record)}/bills/{bill['id']}/").json()["lines"]
    sides = {side: sum(i["amount_paise"] for i in lines if i["direction"] == side) for side in ("DR", "CR")}
    assert sides["DR"] == sides["CR"] == 106_685_700
    assert [(i["ledger_name"], i["amount_paise"]) for i in lines if i["tds_section"] == "194C"] == [("TDS Payable", 1_939_700)]


def test_a_freight_line_on_an_itemwise_sale_goes_to_sales_and_is_no_stock_item(api, client_record, firm):
    customer = make_party(api, client_record, "Mehta Stores", "CUSTOMER", "")
    sales = make_ledger(api, client_record, "Sales", "SALES")
    freight = {"description": "Freight", "quantity": "", "amount_paise": 50_000}
    bill = post_bill(api, client_record, voucher(
        customer, sales, kind="SALES", reference="S-1", cgst_paise=0, sgst_paise=0, itemwise=True,
        heads=[{"ledger": sales["id"], "amount_paise": 10_050_000}], items=[LINE, freight],
    ))
    assert bill.status_code == 201, bill.content
    with firm_context(firm.pk):
        assert StockItem.objects.count() == 1 and not StockItem.objects.filter(name__icontains="freight").exists()
        credits = {line.ledger_account.name: line.amount_paise for line in Bill.objects.get().entry.lines.select_related("ledger_account") if line.direction == "CR"}
    assert credits["Sales"] == 50_000 and sum(credits.values()) == 10_050_000
