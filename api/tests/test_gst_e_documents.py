"""E-invoices and e-way bills, through the real Sandbox client against a stand-in for NIC."""

from __future__ import annotations

import datetime

import pytest

from api.tests.conftest import member, sign_in
from api.tests.test_bills import (
    base,
    make_ledger,
    make_party,
    post_bill,
    valid_gstin,
    voucher,
)
from api.tests.test_gstr1 import sale
from api.tests.test_gstr1_by_gstin import register
from api.tests.test_gstr1_filing import GSTIN, connect
from api.tests.test_gstr1_sandbox import portal  # noqa: F401 -- the fixture
from api.tests.test_gstr1_supply_types import say
from core.models import Role
from gst.models import GstEDocument, GstNicLogin
from integrations.nic import moment
from integrations.tests.fake_nic import FakeNic, refuse
from ledger.models import MasterChange

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures("fixture_adapters")]

BUYER = valid_gstin("24AAACS1234A1Z")
WHERE = {
    "seller_address": "12 MG Road", "seller_place": "Pune", "seller_pin": "411001", "buyer_address": "5 Ring Road", "buyer_place": "Surat", "buyer_pin": "395002",
}
TRUCK = {"distance_km": 420, "vehicle_no": "MH 12 AB 1234"}


@pytest.fixture
def nic(portal, settings):  # noqa: F811
    settings.GST_EINVOICE_ENABLED = True
    return portal.nic


def login(api, client, reg, service="EINVOICE", expect=200, **more):
    body = {"service": service, "username": FakeNic.USERNAME, "password": FakeNic.PASSWORD, **more}
    done = api.post(f"{base(client)}/gst/registrations/{reg['id']}/nic-logins/", body, format="json")
    assert done.status_code == expect, done.content
    return done.json()


@pytest.fixture
def shop(api, client_record, nic):
    reg = register(api, client_record, GSTIN)
    login(api, client_record, reg)
    buyer = make_party(api, client_record, "Mehta Stores", role="CUSTOMER", gstin=BUYER)
    return reg, buyer, make_ledger(api, client_record, "Sales", "SALES")


def sell(api, client, shop, number="B-1", taxable=60_000_00, igst=10_800_00, hsn="5208", party=None, **more):
    _, buyer, sales = shop
    body = sale(party or buyer, sales, number, taxable, igst=igst, **more)
    body["items"] = [{"description": "Cotton cloth", "hsn_sac": hsn, "quantity": "100", "unit": "Mtrs", "amount_paise": taxable}]
    made = post_bill(api, client, body)
    assert made.status_code == 201, made.content
    return made.json()["id"]


def act(api, client, bill, step="", body=None, expect=200):
    at = f"{base(client)}/bills/{bill}/e-document/{step + '/' if step else ''}"
    done = api.post(at, body or {}, format="json") if step else api.get(at)
    assert done.status_code == expect, done.content
    return done.json()


def remove(api, client, bill):
    return api.post(f"{base(client)}/bills/{bill}/remove/", {"note": "x"}, format="json")


def test_a_sale_is_registered_printed_and_cancelled_and_the_books_hold_still_meanwhile(api, client_record, shop, nic):
    bill = sell(api, client_record, shop)
    start = act(api, client_record, bill)
    assert start["can_issue"] and start["enabled"] and start["logins"] == {"EINVOICE": True, "EWAYBILL": False} and start["irn"] == ""
    assert "pincode" in act(api, client_record, bill, "irn", expect=409)["detail"] and not nic.invoices

    made = act(api, client_record, bill, "irn", WHERE)
    ((irn, held),) = nic.invoices.items()
    assert made["irn"] == irn and made["irn_cancellable"] and made["details"]["buyer_pin"] == "395002"
    sent = held["invoice"]
    assert sent["TranDtls"]["SupTyp"] == "B2B" and sent["BuyerDtls"]["Pos"] == "24" and sent["BuyerDtls"]["Pin"] == 395002
    (item,) = sent["ItemList"]
    assert (item["HsnCd"], item["IsServc"], item["Unit"], item["Qty"]) == ("5208", "N", "MTR", 100.0)
    assert "already registered" in act(api, client_record, bill, "irn", WHERE, expect=409)["detail"]
    assert act(api, client_record, bill, "pdf", {"which": "einvoice"})["url"].startswith("https://")

    # The register has it, so the books do not change it, nor what kind of supply it is.
    gone = remove(api, client_record, bill)
    assert gone.status_code == 409 and "e-invoice" in gone.json()["detail"]
    assert "e-invoice" in str(say(api, client_record, "B-1", expect=400, supply_type="DEEMED_EXPORT"))

    done = act(api, client_record, bill, "irn/cancel", {"reason": "2", "remark": "Wrong rate"})
    assert done["irn_cancelled_at"] and nic.invoices[irn]["status"] == "CNL"
    assert "never takes a number twice" in act(api, client_record, bill, "irn", WHERE, expect=409)["detail"]
    assert MasterChange.objects.filter(label__startswith="B-1: e-invoice").count() == 2
    assert remove(api, client_record, bill).status_code == 204


def test_an_e_invoice_is_cancelled_only_within_a_day(api, client_record, shop, nic):
    bill = sell(api, client_record, shop)
    act(api, client_record, bill, "irn", WHERE)
    GstEDocument.objects.update(irn_at=moment("2025-10-05 10:00:00"))
    assert not act(api, client_record, bill)["irn_cancellable"]
    assert "24 hours" in act(api, client_record, bill, "irn/cancel", {"reason": "1", "remark": "x"}, expect=409)["detail"]


def test_a_lost_answer_is_found_again_and_another_bills_e_invoice_is_not_taken(api, client_record, shop, nic):
    bill = sell(api, client_record, shop)
    nic.fail["register"] = "lost"
    assert act(api, client_record, bill, "irn", WHERE)["irn"] in nic.invoices and len(nic.invoices) == 1

    other = sell(api, client_record, shop, "B-2")
    nic.fail |= {"register": "lost", "find": "lost"}
    assert "not known" in act(api, client_record, other, "irn", WHERE, expect=409)["detail"]
    held = next(h for h in nic.invoices.values() if h["invoice"]["DocDtls"]["No"] == "B-2")
    value = held["invoice"]["ValDtls"]["TotInvVal"]
    held["invoice"]["ValDtls"]["TotInvVal"] = 1.0
    assert "another buyer or value" in act(api, client_record, other, "irn", WHERE, expect=409)["detail"]
    held["invoice"]["ValDtls"]["TotInvVal"] = value
    assert act(api, client_record, other, "irn", WHERE)["irn"] == held["irn"] and len(nic.invoices) == 2

    third = sell(api, client_record, shop, "B-3")
    nic.fail["register"] = refuse("3074", "The GSTIN is cancelled")
    assert "GSTIN is cancelled" in act(api, client_record, third, "irn", WHERE, expect=409)["detail"]
    assert act(api, client_record, third)["irn"] == ""


def test_each_kind_of_supply_is_registered_as_what_it_is(api, client_record, shop, nic):
    abroad = make_party(api, client_record, "Gulf Traders", role="CUSTOMER", gstin="")
    cases = (
        ("X-1", {"party": abroad}, {"supply_type": "EXPORT_PAID", "shipping_bill_no": "1234567", "port_code": "INNSA1"}, "EXPWP"),
        ("X-2", {"party": abroad, "igst": 0}, {"supply_type": "EXPORT_UNPAID"}, "EXPWOP"),
        ("S-1", {}, {"supply_type": "SEZ_PAID"}, "SEZWP"), ("S-2", {"igst": 0}, {"supply_type": "SEZ_UNPAID"}, "SEZWOP"),
        ("D-1", {}, {"supply_type": "DEEMED_EXPORT"}, "DEXP"), ("R-1", {"igst": 0}, {"supply_type": "REVERSE_CHARGE", "buyer_rate": "5"}, "B2B"),
        ("N-1", {}, {"is_debit_note": True}, "B2B"),
    )
    sent = {}
    for number, more, what, kind in cases:
        bill = sell(api, client_record, shop, number, **more)
        say(api, client_record, number, **what)
        act(api, client_record, bill, "irn", {**WHERE, "country": "AE"})
        sent[number] = next(h["invoice"] for h in nic.invoices.values() if h["invoice"]["DocDtls"]["No"] == number)
        assert sent[number]["TranDtls"]["SupTyp"] == kind, number
    buyer = sent["X-1"]["BuyerDtls"]
    assert (buyer["Gstin"], buyer["Pos"], buyer["Stcd"], buyer["Pin"]) == ("URP", "96", "96", 999999)
    assert sent["X-1"]["ExpDtls"] == {"ShipBNo": "1234567", "Port": "INNSA1", "CntCode": "AE"}
    assert sent["R-1"]["TranDtls"]["RegRev"] == "Y" and sent["R-1"]["ValDtls"]["IgstVal"] == 3000.0
    assert sent["N-1"]["DocDtls"]["Typ"] == "DBN"

    walk_in = sell(api, client_record, shop, "C-1", party=abroad)
    assert "no GSTIN" in act(api, client_record, walk_in, "irn", WHERE, expect=409)["detail"]
    exempt = sell(api, client_record, shop, "E-1", igst=0)
    say(api, client_record, "E-1", supply_type="EXEMPT")
    assert "exempt" in act(api, client_record, exempt, "irn", WHERE, expect=409)["detail"]


def test_an_eway_bill_on_an_e_invoice_stops_the_cancelling_until_it_is_cancelled_itself(api, client_record, shop, nic):
    bill = sell(api, client_record, shop)
    act(api, client_record, bill, "irn", WHERE)
    assert "vehicle" in act(api, client_record, bill, "eway", {"distance_km": 10}, expect=409)["detail"]
    made = act(api, client_record, bill, "eway", TRUCK)
    (held,) = nic.eways.values()
    assert made["ewb_no"] == held["no"] and made["ewb_valid_until"] and made["ewb_cancellable"]
    assert held["body"] == {"Irn": made["irn"], "Distance": 420, "TransMode": "1", "VehNo": "MH12AB1234", "VehType": "R"}
    assert "e-way bill first" in act(api, client_record, bill, "irn/cancel", {"reason": "1", "remark": "x"}, expect=409)["detail"]
    act(api, client_record, bill, "eway/cancel", {"reason": "2", "remark": "Order cancelled"})
    assert act(api, client_record, bill, "irn/cancel", {"reason": "3", "remark": "Order cancelled"})["irn_cancelled_at"]


def test_an_eway_bill_without_an_e_invoice_is_made_moved_handed_over_extended_and_printed(api, client_record, shop, nic):
    walk_in = make_party(api, client_record, "Walk In", role="CUSTOMER", gstin="")
    bill = sell(api, client_record, shop, party=walk_in)
    assert "place of supply" in act(api, client_record, bill, "eway", {**WHERE, **TRUCK}, expect=409)["detail"]
    put = api.put(f"{base(client_record)}/reports/gstr1/place-of-supply/?month=2025-10", {"bill": bill, "place_of_supply": "24"}, format="json")
    assert put.status_code in (200, 204), put.content

    nic.fail["eway"] = "lost"
    made = act(api, client_record, bill, "eway", {**WHERE, "distance_km": 0, "transporter_id": BUYER})
    (held,) = nic.eways.values()
    assert made["ewb_no"] == held["no"] and made["ewb_valid_until"] is None  # no vehicle yet
    body = held["body"]
    assert body["toGstin"] == "URP" and body["toStateCode"] == 24 and body["transDistance"] == "0" and body["transporterId"] == BUYER and "vehicleNo" not in body
    assert body["itemList"][0]["hsnCode"] == 5208 and body["docType"] == "INV" and "userGstin" not in body

    gone = remove(api, client_record, bill)
    assert gone.status_code == 409 and "e-way bill" in gone.json()["detail"]
    moving = {"remark": "Loaded", "place": "Pune", "state": "27"}
    act(api, client_record, bill, "eway/vehicle", {**moving, "reason": "4"}, expect=400)
    seen = act(api, client_record, bill, "eway/vehicle", {**moving, "reason": "4", "vehicle_no": "MH12AB1234"})
    assert seen["ewb_valid_until"] and held["changed"]["fromState"] == 27 and held["changed"]["vehicleNo"] == "MH12AB1234"
    longer = act(api, client_record, bill, "eway/extend", {**moving, "reason": "99", "vehicle_no": "MH12AB1234", "distance_km": 90, "pin": "411001"})
    assert longer["ewb_valid_until"] > seen["ewb_valid_until"] and held["changed"]["consignmentStatus"] == "M"
    act(api, client_record, bill, "eway/transporter", {"transporter_id": GSTIN})
    assert held["changed"]["transporterId"] == GSTIN
    assert act(api, client_record, bill, "pdf", {"which": "eway"})["url"].startswith("https://")

    held["status"] = "CNL"  # cancelled on NIC's own site
    assert act(api, client_record, bill, "refresh")["ewb_cancelled_at"]


def test_a_service_has_no_eway_bill(api, client_record, shop, nic):
    service = sell(api, client_record, shop, hsn="998314")
    assert "service" in act(api, client_record, service, "eway", {**WHERE, **TRUCK}, expect=409)["detail"]
    assert not nic.eways


def test_goods_a_customer_sends_back_travel_on_an_eway_bill_from_them_to_the_client(api, client_record, shop, nic):
    note = sell(api, client_record, shop, "CN-1", kind="CREDIT_NOTE")
    act(api, client_record, note, "irn", WHERE)
    assert next(iter(nic.invoices.values()))["invoice"]["DocDtls"]["Typ"] == "CRN"
    start = act(api, client_record, note)
    assert start["can_issue"] and start["can_travel"] and start["going"] == "from_customer"
    login(api, client_record, shop[0], "EWAYBILL")
    made = act(api, client_record, note, "eway", {**WHERE, **TRUCK})  # from the note itself: the register makes none from a credit note's IRN
    ((number, held),) = nic.eways.items()
    sent = held["body"]
    assert made["ewb_no"] == number and (sent["supplyType"], sent["subSupplyType"], sent["docType"]) == ("I", "7", "CHL")
    assert (sent["fromGstin"], sent["fromPincode"], sent["actFromStateCode"], sent["toGstin"], sent["toPlace"]) == (BUYER, 395002, 24, GSTIN, "Pune")
    assert act(api, client_record, note, "eway/cancel", {"reason": "2", "remark": "Not sent"})["ewb_cancelled_at"]


def test_goods_sent_back_to_a_supplier_travel_on_an_eway_bill_and_need_no_e_invoice(api, client_record, shop, nic):
    login(api, client_record, shop[0], "EWAYBILL")
    vendor, purchases = make_party(api, client_record, "Cloth Mills", gstin=valid_gstin("29AAACS9999A1Z")), make_ledger(api, client_record)
    body = voucher(vendor, purchases, kind="DEBIT_NOTE", reference="DN-1", cgst_paise=0, sgst_paise=0, igst_paise=9_000_00, heads=[{"ledger": purchases["id"], "amount_paise": 50_000_00}])
    body["items"] = [{"description": "Cotton cloth", "hsn_sac": "5208", "quantity": "100", "unit": "Mtrs", "amount_paise": 50_000_00}]
    made = post_bill(api, client_record, body)
    assert made.status_code == 201, made.content
    note = made.json()["id"]
    drafts = api.post(f"{base(client_record)}/bills/{note}/e-documents/", WHERE, format="json").json()
    assert drafts["e_invoice"] is None and drafts["eway_bill"]["json"]["billLists"][0]["docType"] == "CHL"
    start = act(api, client_record, note)
    assert not start["can_issue"] and start["can_travel"] and start["going"] == "to_supplier"
    assert "customer" in act(api, client_record, note, "irn", WHERE, expect=409)["detail"]
    act(api, client_record, note, "eway", {**WHERE, **TRUCK})
    ((_, held),) = nic.eways.items()
    sent = held["body"]
    assert (sent["supplyType"], sent["subSupplyType"], sent["subSupplyDesc"]) == ("O", "8", "Purchase return") and sent["fromGstin"] == GSTIN and sent["toStateCode"] == 29


ON_THE_WAY = {"vehicle_no": "MH 12 AB 1234", "place": "Pune", "state": "27"}


def trips(api, client, reg, step="", body=None, expect=200):
    at = f"{base(client)}/gst/registrations/{reg['id']}/consolidated-eways/{step + '/' if step else ''}"
    done = api.post(at, body, format="json") if body is not None else api.get(at)
    assert done.status_code == expect, done.content
    return done.json()


def test_several_eway_bills_go_on_one_vehicle_then_another(api, client_record, shop, nic):
    reg = shop[0]
    login(api, client_record, reg, "EWAYBILL")
    numbers = [act(api, client_record, sell(api, client_record, shop, f"B-{n}"), "eway", {**WHERE, **TRUCK})["ewb_no"] for n in (1, 2, 3)]
    assert {r["ewb_no"] for r in trips(api, client_record, reg)["can_go"]} == set(numbers)
    trips(api, client_record, reg, body={**ON_THE_WAY, "eways": numbers[:1]}, expect=400)
    assert "at least two" in trips(api, client_record, reg, body={**ON_THE_WAY, "eways": [numbers[0]] * 2}, expect=409)["detail"]
    trips(api, client_record, reg, body={"place": "Pune", "state": "27", "eways": numbers}, expect=400)  # no vehicle
    (made,) = trips(api, client_record, reg, body={**ON_THE_WAY, "eways": numbers[:2]})["made"]
    assert made["eways"] == numbers[:2] and made["vehicle_no"] == "MH12AB1234" and nic.trips[made["number"]]["body"]["fromState"] == 27
    assert [b["ewb_no"] for b in trips(api, client_record, reg, "look-up", {"number": made["number"]})["bills"]] == numbers[:2]
    assert "nothing under that number" in trips(api, client_record, reg, "look-up", {"number": "2299999999"}, expect=409)["detail"]

    moved = {**ON_THE_WAY, "vehicle_no": "MH14XY9", "reason": "1", "remark": "Broke down"}
    after = trips(api, client_record, reg, f"{made['id']}/vehicle", moved)["made"]
    assert len(after) == 2 and {r["replaced_by"] for r in after} == {"", next(r["number"] for r in after if not r["replaced_by"])}
    assert "newer one" in trips(api, client_record, reg, f"{made['id']}/vehicle", moved, expect=409)["detail"]


def test_a_cancelled_or_unknown_eway_bill_is_not_consolidated_and_a_lost_answer_is_told(api, client_record, shop, nic, settings):
    reg = shop[0]
    login(api, client_record, reg, "EWAYBILL")
    first, second = (sell(api, client_record, shop, f"B-{n}") for n in (1, 2))
    one, two = (act(api, client_record, b, "eway", {**WHERE, **TRUCK})["ewb_no"] for b in (first, second))
    assert "refused" in trips(api, client_record, reg, body={**ON_THE_WAY, "eways": [one, "999999999999"]}, expect=409)["detail"]
    nic.fail["trip"] = "lost"
    assert "may have been made" in trips(api, client_record, reg, body={**ON_THE_WAY, "eways": [one, two]}, expect=409)["detail"]
    act(api, client_record, first, "eway/cancel", {"reason": "1", "remark": "x"})
    assert one in trips(api, client_record, reg, body={**ON_THE_WAY, "eways": [one, two]}, expect=409)["detail"]
    settings.GST_EINVOICE_ENABLED = False
    assert "not switched on" in trips(api, client_record, reg, body={**ON_THE_WAY, "eways": [two, "171010000009"]}, expect=409)["detail"]


def test_a_login_is_tried_first_kept_secret_and_renewed_when_nic_ends_it(api, client_record, shop, nic):
    reg = shop[0]
    assert "108" in login(api, client_record, reg, "EWAYBILL", expect=409, password="not-it")["detail"]
    kept = GstNicLogin.objects.get()
    assert FakeNic.PASSWORD.encode() not in bytes(kept.password_enc) and FakeNic.USERNAME.encode() not in bytes(kept.username_enc)
    seen = api.get(f"{base(client_record)}/gst/registrations/{reg['id']}/nic-logins/")
    assert seen.json() == {"enabled": True, "logins": {"EINVOICE": True, "EWAYBILL": False}} and FakeNic.USERNAME not in str(MasterChange.objects.values())

    nic.ended.add("nic-1")
    act(api, client_record, sell(api, client_record, shop), "irn", WHERE)
    assert nic.sessions == 2
    # The login was changed at NIC: the kept one is tried once, and nothing is sent.
    GstNicLogin.objects.update(token_expires_at=datetime.datetime.now(datetime.UTC))
    nic.USERNAME = "changed"
    tries = sum(step == "sign_in" for step, _, _ in nic.calls)
    assert "Check it" in act(api, client_record, sell(api, client_record, shop, "B-9"), "irn", WHERE, expect=409)["detail"]
    assert sum(step == "sign_in" for step, _, _ in nic.calls) == tries + 1 and len(nic.invoices) == 1
    gone = api.delete(f"{base(client_record)}/gst/registrations/{reg['id']}/nic-logins/?service=EINVOICE")
    assert gone.json()["logins"] == {"EINVOICE": False, "EWAYBILL": False} and not GstNicLogin.objects.exists()


def test_it_is_off_until_switched_on_and_not_for_a_reader(api, client_record, shop, nic, firm, settings):
    bill = sell(api, client_record, shop)
    reader = sign_in(member(firm, Role.READ_ONLY).user)
    act(reader, client_record, bill, "irn", WHERE, expect=403)
    settings.GST_EINVOICE_ENABLED = False
    assert act(api, client_record, bill)["enabled"] is False
    for step, body in (("irn", WHERE), ("eway", {**WHERE, **TRUCK})):
        assert "not switched on" in act(api, client_record, bill, step, body, expect=409)["detail"]
    login(api, client_record, shop[0], expect=409)
    assert not nic.invoices and not nic.eways


def test_whether_it_applies_and_an_e_invoice_looked_up_by_its_number(api, client_record, shop, nic, portal):  # noqa: F811
    reg = shop[0]
    at = f"{base(client_record)}/gst/registrations/{reg['id']}"
    assert api.post(f"{at}/e-invoicing-applies/").status_code == 409  # not connected
    connect(api, client_record, reg)
    assert api.post(f"{at}/e-invoicing-applies/").json()["applies"] is False
    portal.turnover = 6_00_00_000
    over = api.post(f"{at}/e-invoicing-applies/").json()
    assert over["applies"] and over["years_over"][0] == "2017-18"

    bill = sell(api, client_record, shop)
    irn = act(api, client_record, bill, "irn", WHERE)["irn"]
    found = api.post(f"{at}/e-invoice/", {"irn": irn}, format="json").json()
    assert found["sold"] and found["bill"] == bill and found["agrees"] and found["party"] == "Mehta Stores" and found["total_paise"] == 70_800_00
    missing = api.post(f"{at}/e-invoice/", {"irn": "a" * 64}, format="json")
    assert missing.status_code == 409 and "No record" in missing.json()["detail"]


def test_the_reconciliation_says_which_sales_are_registered(api, client_record, shop, nic, portal):  # noqa: F811
    connect(api, client_record, shop[0])
    act(api, client_record, sell(api, client_record, shop), "irn", WHERE)
    sell(api, client_record, shop, "B-2")
    at = f"{base(client_record)}/gst/registrations/{shop[0]['id']}/sales-recon/2025-10/"
    api.post(f"{at}fetch/")
    body = api.get(at)
    assert body.status_code == 200, body.content
    marks = {line["ours"]["number"]: line["einvoice"] for line in body.json()["lines"] if line["group"] == "document"}
    assert marks == {"B-1": True, "B-2": False}


def test_nics_ways_of_writing_a_time():
    assert moment("2024-02-22 17:42:00").hour == 17 and moment("01/05/2024 07:00:00 PM").hour == 19 and moment("21/05/2024 23:59:00 PM").hour == 23
    assert moment("") is None and moment(None) is None
