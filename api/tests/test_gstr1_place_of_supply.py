"""Place of supply on the GSTR-1: worked out where the books settle it, asked for where they cannot."""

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


def put_place(api, client, bill, place):
    return api.put(f"{base(client)}/reports/gstr1/place-of-supply/?month=2025-10", {"bill": bill, "place_of_supply": place}, format="json")


def test_the_buyers_gstin_and_an_in_state_tax_settle_it_without_asking(api, client_record, books):
    registered, walk_in, sales = books
    post_bill(api, client_record, sale(registered, sales, "B-1", 10_000_00, igst=1_800_00))
    post_bill(api, client_record, sale(walk_in, sales, "C-1", 5_000_00, cgst=45_000, sgst=45_000))
    body = gstr1(api, client_record)
    assert body["b2b"]["rows"][0]["pos"] == "24"
    assert body["b2cs"]["rows"][0]["pos"] == "27"
    assert body["needs_place_of_supply"] == []


def test_an_inter_state_sale_to_an_unregistered_buyer_is_asked_for_then_kept(api, client_record, books):
    _, walk_in, sales = books
    post_bill(api, client_record, sale(walk_in, sales, "C-1", 5_000_00, igst=900_00))
    post_bill(api, client_record, sale(walk_in, sales, "L-1", 150_000_00, igst=27_000_00))
    body = gstr1(api, client_record)
    wanted = {row["number"]: row["bill"] for row in body["needs_place_of_supply"]}
    assert set(wanted) == {"C-1", "L-1"}
    file = api.get(f"{base(client_record)}/reports/gstr1/file/", {"month": "2025-10"}).json()
    assert any("place of supply" in m.lower() for m in file["missing"])

    for bill in wanted.values():
        assert put_place(api, client_record, bill, "29").status_code == 200
    body = gstr1(api, client_record)
    assert body["needs_place_of_supply"] == []
    assert {r["number"]: r["pos"] for r in body["place_of_supply_rows"]} == {"C-1": "29", "L-1": "29"}  # still changeable
    assert body["b2cl"]["rows"][0]["pos"] == "29" and body["b2cs"]["rows"][0]["pos"] == "29"
    file = api.get(f"{base(client_record)}/reports/gstr1/file/", {"month": "2025-10"}).json()
    assert file["json"]["b2cl"][0]["pos"] == "29" and file["json"]["b2cs"][0]["pos"] == "29"
    assert not any("place of supply" in m.lower() for m in file["missing"])


def test_inter_state_small_sales_are_totalled_by_state(api, client_record, books):
    _, walk_in, sales = books
    for ref in ("C-1", "C-2"):
        post_bill(api, client_record, sale(walk_in, sales, ref, 5_000_00, igst=900_00))
    first, second = gstr1(api, client_record)["needs_place_of_supply"]
    put_place(api, client_record, first["bill"], "29")
    put_place(api, client_record, second["bill"], "24")
    assert sorted(r["pos"] for r in gstr1(api, client_record)["b2cs"]["rows"]) == ["24", "29"]


def test_a_state_that_contradicts_the_tax_charged_is_reported(api, client_record, books):
    _, walk_in, sales = books
    post_bill(api, client_record, sale(walk_in, sales, "C-1", 5_000_00, igst=900_00))
    (row,) = gstr1(api, client_record)["needs_place_of_supply"]
    put_place(api, client_record, row["bill"], "27")  # our own state, though IGST was charged
    assert any("C-1" in m for m in gstr1(api, client_record)["place_of_supply_conflicts"])


def test_only_a_known_state_and_one_of_this_clients_sales_are_accepted(api, client_record, books):
    _, walk_in, sales = books
    post_bill(api, client_record, sale(walk_in, sales, "C-1", 5_000_00, igst=900_00))
    (row,) = gstr1(api, client_record)["needs_place_of_supply"]
    assert put_place(api, client_record, row["bill"], "55").status_code == 400
    assert put_place(api, client_record, "00000000-0000-0000-0000-000000000000", "29").status_code == 400
