"""What a GSTR-1 carries besides its own month's sales: amendments and late sales, advances, and the quarter's IFFs. And GSTR-1A, read back.

Through the real Sandbox adapter against the stand-in portal.
"""

from __future__ import annotations

import datetime

import pytest

from api.tests.test_bills import base, make_party, post_bill
from api.tests.test_gstr1 import sale
from api.tests.test_gstr1_filing import GSTIN, PAN, connect  # noqa: F401
from api.tests.test_gstr1_recon import (  # noqa: F401 -- the fixture
    OTHER,
    b2b,
    book,
    books,
    decide,
    fetch,
    inv,
    line,
    on_portal,
    statuses,
)
from api.tests.test_gstr1_sandbox import portal  # noqa: F401 -- the fixture

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures("fixture_adapters")]


@pytest.fixture(autouse=True)
def in_time(portal, settings, monkeypatch):  # noqa: F811
    settings.GST_FILING_ENABLED = True
    monkeypatch.setattr("gst.sales_recon._today", lambda: datetime.date(2026, 1, 15))


def step(api, client, reg, name, body=None, month="2025-11", expect=200):
    done = api.post(f"{base(client)}/gst/registrations/{reg['id']}/gstr1/{month}/{name}/", body or {}, format="json")
    assert done.status_code == expect, done.content
    return done.json() if done.content else None


def state(api, client, reg, month="2025-11"):
    return api.get(f"{base(client)}/gst/registrations/{reg['id']}/gstr1/{month}/").json()


def three_b(api, client, month="2025-11"):
    return api.get(f"{base(client)}/reports/gstr3b/", {"month": month}).json()


def file_it(api, client, reg, month="2025-11"):
    step(api, client, reg, "upload", month=month)
    assert (checked := step(api, client, reg, "check", month=month))["differences"] == [], checked
    step(api, client, reg, "proceed", month=month)
    step(api, client, reg, "evc", {"pan": PAN}, month=month, expect=204)
    assert step(api, client, reg, "file", {"pan": PAN, "otp": "123456", "gstin": GSTIN}, month=month)["status"] == "FILED"


def test_a_wrong_invoice_and_a_missed_one_go_into_the_next_return_once(api, client_record, books, portal):  # noqa: F811
    reg, buyer, sales = books
    book(api, client_record, buyer, sales, "B-1")
    book(api, client_record, buyer, sales, "B-2", 5_000_00, 900_00)
    book(api, client_record, buyer, sales, "N-1", 1_000_00, 180_00, day="2025-11-03")
    on_portal(portal, b2b=b2b(inv("B-1", 9_000, 1_620), inv("GHOST", 700, 126)))
    report = fetch(api, client_record, reg)
    assert state(api, client_record, reg)["carried"] == []  # nobody has decided
    decide(api, client_record, reg, line(report, "Invoice B-1"), "amend")
    decide(api, client_record, reg, line(report, "Invoice B-2"), "add_later")
    decide(api, client_record, reg, line(report, "Invoice GHOST"), "amend")
    assert {(c["what"], c["how"]) for c in state(api, client_record, reg)["carried"]} == {
        ("Invoice B-1", "amended"), ("Invoice B-2", "added"), ("Invoice GHOST", "brought to nothing"),
    }
    # 1,000 of its own, 1,000 more on B-1, 5,000 late, less the 700 that never was.
    after = three_b(api, client_record)
    assert (after["outward_taxable"]["taxable_paise"], after["liability"]["igst_paise"]) == (6_300_00, 1_134_00)
    assert after["adjustments"]["taxable_paise"] == 5_300_00
    assert three_b(api, client_record, "2025-12")["outward_taxable"]["taxable_paise"] == 5_300_00  # until November's is filed

    file_it(api, client_record, reg)
    sent = portal.saved["112025"]
    assert {i["oinum"]: (i["inum"], i["oidt"], i["itms"][0]["itm_det"]["txval"]) for i in sent["b2ba"][0]["inv"]} == {
        "B-1": ("B-1", "05-10-2025", 10000.0), "GHOST": ("GHOST", "05-10-2025", 0),
    }
    assert set(sent["b2b"]) == {"N-1", "B-2"}
    assert state(api, client_record, reg, "2025-12")["carried"] == []
    assert three_b(api, client_record)["adjustments"]["taxable_paise"] == 5_300_00  # as filed
    assert three_b(api, client_record, "2025-12")["outward_taxable"]["taxable_paise"] == 0

    fetch(api, client_record, reg, "2025-11")
    again = api.get(f"{base(client_record)}/gst/registrations/{reg['id']}/sales-recon/2025-10/").json()
    assert statuses(again)["Invoice B-1"] == "amended_later"


def test_sales_to_unregistered_buyers_are_amended_by_state(api, client_record, books, portal):  # noqa: F811
    reg, _, sales = books
    walk_in = make_party(api, client_record, "Walk In", role="CUSTOMER", gstin="")
    assert post_bill(api, client_record, sale(walk_in, sales, "C-1", 1_000_00, cgst=90_00, sgst=90_00)).status_code == 201
    row = {"sply_ty": "INTRA", "typ": "OE", "pos": "27", "iamt": 0, "csamt": 0}
    on_portal(portal, b2cs=[{**row, "rt": 18, "txval": 800, "camt": 72, "samt": 72}, {**row, "rt": 5, "txval": 100, "camt": 2.5, "samt": 2.5}])
    report = fetch(api, client_record, reg)
    decide(api, client_record, reg, line(report, "Sales to unregistered buyers, Maharashtra at 18%"), "amend")
    file_it(api, client_record, reg)
    amended = portal.saved["112025"]["b2csa"][0]
    assert (amended["omon"], amended["pos"]) == ("102025", "27")
    assert {i["rt"]: i["txval"] for i in amended["itms"]} == {5.0: 100.0, 18.0: 1000.0}  # 5% was not asked about, so it stays as filed
    assert three_b(api, client_record)["adjustments"] == {"taxable_paise": 200_00, "igst_paise": 0, "cgst_paise": 18_00, "sgst_paise": 18_00, "cess_paise": 0}


def test_an_amendment_cannot_move_a_sale_to_another_table(api, client_record, books, portal):  # noqa: F811
    reg, buyer, sales = books
    book(api, client_record, buyer, sales, "B-1", 200_000_00, 36_000_00)
    on_portal(portal, b2cl=[{"pos": "24", "inv": [inv("B-1", 200_000, 36_000)]}])
    decide(api, client_record, reg, line(fetch(api, client_record, reg), "Invoice B-1"), "amend")
    said = state(api, client_record, reg)
    assert said["carried"] == [] and "cannot change" in said["remarks"][0]


def advances(api, client, reg, **body):
    at = f"{base(client)}/gst/registrations/{reg['id']}/advances/"
    if not body:
        return api.get(at, {"month": "2025-11"}).json()
    return api.post(at, {"kind": "RECEIVED", "place_of_supply": "27", "rate": "18", "amount_paise": 1_000_00, "month": "2025-11", **body}, format="json")


def test_advances_fill_table_11_and_the_3b_and_can_be_corrected_later(api, client_record, books, portal):  # noqa: F811
    reg, *_ = books
    assert advances(api, client_record, reg, month="2025-10").status_code == 201
    assert advances(api, client_record, reg, month="2025-10", place_of_supply="24", amount_paise=2_000_00).status_code == 201
    got = advances(api, client_record, reg, kind="ADJUSTED", amount_paise=400_00)
    assert got.status_code == 201, got.content
    assert three_b(api, client_record, "2025-10")["outward_taxable"] == {"taxable_paise": 3_000_00, "igst_paise": 360_00, "cgst_paise": 90_00, "sgst_paise": 90_00, "cess_paise": 0}
    file_it(api, client_record, reg, "2025-10")
    assert portal.saved["102025"]["at"] == [
        {"pos": "24", "sply_ty": "INTER", "itms": [{"rt": 18.0, "ad_amt": 2000.0, "iamt": 360.0, "csamt": 0.0}]},
        {"pos": "27", "sply_ty": "INTRA", "itms": [{"rt": 18.0, "ad_amt": 1000.0, "camt": 90.0, "samt": 90.0, "csamt": 0.0}]},
    ]
    assert advances(api, client_record, reg, month="2025-10").status_code == 409  # filed: correct it in a later month
    assert advances(api, client_record, reg, corrects="2025-10", amount_paise=1_500_00).status_code == 201
    # 500 more than first reported, less the 400 set against an invoice.
    assert three_b(api, client_record)["outward_taxable"]["taxable_paise"] == 100_00
    file_it(api, client_record, reg)
    sent = portal.saved["112025"]
    assert (sent["ata"][0]["omon"], sent["ata"][0]["itms"][0]["ad_amt"], sent["txpd"][0]["itms"][0]["ad_amt"]) == ("102025", 1500.0, 400.0)


@pytest.mark.parametrize("wrong", [{"rate": "17"}, {"place_of_supply": "98"}, {"amount_paise": 0}, {"corrects": "2025-12"}, {"month": "2025-13"}])
def test_a_wrong_advance_is_refused(api, client_record, books, wrong):  # noqa: F811
    assert advances(api, client_record, books[0], **wrong).status_code == 400


def test_an_advance_can_be_taken_out_again(api, client_record, books):  # noqa: F811
    reg = books[0]
    row = advances(api, client_record, reg, amount_paise=100_00).json()["rows"][0]
    assert row["tax_paise"] == 18_00
    assert api.delete(f"{base(client_record)}/gst/registrations/{reg['id']}/advances/{row['id']}/").json()["rows"] == []


def quarterly(api, client, reg, portal):  # noqa: F811
    assert api.patch(f"{base(client)}/gst/registrations/{reg['id']}/", {"filing_frequency": "quarterly"}, format="json").status_code == 200
    portal.preference = "Q"


def test_an_iff_sends_registered_sales_and_the_quarter_leaves_them_out(api, client_record, books, portal):  # noqa: F811
    reg, buyer, sales = books
    quarterly(api, client_record, reg, portal)
    walk_in = make_party(api, client_record, "Walk In", role="CUSTOMER", gstin="")
    book(api, client_record, buyer, sales, "B-1")
    assert post_bill(api, client_record, sale(walk_in, sales, "C-1", 1_000_00, cgst=90_00, sgst=90_00)).status_code == 201
    assert state(api, client_record, reg, "2025-10")["is_iff"]
    file_it(api, client_record, reg, "2025-10")
    assert set(portal.saved["102025"]["b2b"]) == {"B-1"} and not portal.saved["102025"]["b2cs"] and "hsn" not in portal.saved["102025"]
    step(api, client_record, reg, "nil", month="2025-11", expect=409)  # an IFF with nothing is simply not sent

    book(api, client_record, buyer, sales, "B-3", day="2025-12-05")
    file_it(api, client_record, reg, "2025-12")
    sent = portal.saved["122025"]
    assert set(sent["b2b"]) == {"B-3"} and [r["txval"] for r in sent["b2cs"].values()] == [1000.0]


def test_what_an_iff_filed_elsewhere_sent_is_read_first_and_amended_if_the_books_moved(api, client_record, books, portal):  # noqa: F811
    reg, buyer, sales = books
    quarterly(api, client_record, reg, portal)
    book(api, client_record, buyer, sales, "B-1")
    book(api, client_record, buyer, sales, "B-2", 5_000_00, 900_00)
    on_portal(portal, b2b=b2b(inv("B-1"), inv("B-2", 4_000, 720), inv("GHOST")))
    file_it(api, client_record, reg, "2025-12")
    sent = portal.saved["122025"]
    assert not sent["b2b"] and [(i["oinum"], i["itms"][0]["itm_det"]["txval"]) for i in sent["b2ba"][0]["inv"]] == [("B-2", 5000.0)]
    said = state(api, client_record, reg, "2025-12")
    assert "GHOST was sent by IFF" in " ".join(said["remarks"])
    report = fetch(api, client_record, reg, "2025-12")
    assert statuses(report) == {"Invoice B-1": "matched", "Invoice B-2": "amended_later", "Invoice GHOST": "portal_only"}


def test_an_iff_above_fifty_lakh_is_refused(api, client_record, books, portal):  # noqa: F811
    reg, buyer, sales = books
    quarterly(api, client_record, reg, portal)
    book(api, client_record, buyer, sales, "B-1", 50_00_000_00, 9_00_000_00)
    assert "50 lakh" in step(api, client_record, reg, "upload", month="2025-10", expect=409)["detail"]


def test_what_a_gstr_1a_put_right_is_part_of_the_return(api, client_record, books, portal):  # noqa: F811
    reg, buyer, sales = books
    other = make_party(api, client_record, "Rao Stores", role="CUSTOMER", gstin=OTHER)
    book(api, client_record, buyer, sales, "B-1")
    book(api, client_record, other, sales, "B-2")
    on_portal(portal, b2b=b2b(inv("B-1", 9_000, 1_620)))
    portal.saved_1a["102025"] = {"b2ba": b2b({**inv("B-1"), "oinum": "B-1", "oidt": "05-10-2025"}), "b2b": b2b(inv("B-2", pos="29"), to=OTHER)}
    report = fetch(api, client_record, reg)
    assert statuses(report) == {"Invoice B-1": "matched", "Invoice B-2": "matched"}
    assert any("GSTR-1A" in r for r in report["remarks"])


def test_the_periods_own_gstr_1a_is_made_ready_and_what_it_carried_is_not_carried_again(api, client_record, books, portal):  # noqa: F811
    reg, buyer, sales = books
    at = f"{base(client_record)}/gst/registrations/{reg['id']}/sales-recon/2025-10/gstr1a/"
    other = make_party(api, client_record, "Rao Stores", role="CUSTOMER", gstin=OTHER)
    book(api, client_record, buyer, sales, "B-1")
    book(api, client_record, buyer, sales, "B-2", 5_000_00, 900_00)
    book(api, client_record, other, sales, "B-3")
    assert "Fetch this period" in api.get(at).json()["why"]
    on_portal(portal, b2b=b2b(inv("B-1", 9_000, 1_620), inv("B-3")))
    report = fetch(api, client_record, reg)
    for what, kind in (("Invoice B-1", "amend"), ("Invoice B-2", "add_later"), ("Invoice B-3", "amend")):
        decide(api, client_record, reg, line(report, what), kind)
    ready = api.get(at).json()
    assert ready["possible"] and {(i["what"], i["how"]) for i in ready["items"]} == {("Invoice B-1", "amended"), ("Invoice B-2", "added")}
    assert "cannot change the buyer's GSTIN" in ready["problems"][0] and ready["on_portal"] == []
    assert ready["payload"]["b2ba"][0]["inv"][0]["oinum"] == "B-1" and ready["payload"]["b2b"][0]["inv"][0]["inum"] == "B-2"
    later = state(api, client_record, reg)
    assert len(later["carried"]) == 3 and any("If a GSTR-1A has gone since" in r for r in later["remarks"])

    portal.saved_1a["102025"] = {k: ready["payload"][k] for k in ("b2ba", "b2b")}  # done on the portal
    fetch(api, client_record, reg)
    after = api.get(at).json()
    assert after["items"] == [] and after["payload"] is None and {t["table"] for t in after["on_portal"]} == {"B2BA", "B2B"}
    assert [c["what"] for c in state(api, client_record, reg)["carried"]] == ["Invoice B-3"]

    portal.three_b["102025"] = {}
    fetch(api, client_record, reg)
    assert not api.get(at).json()["possible"] and "later GSTR-1" in api.get(at).json()["why"]


def test_a_quarterly_filer_has_a_gstr_1a_for_the_quarter_only(api, client_record, books, portal):  # noqa: F811
    reg = books[0]
    quarterly(api, client_record, reg, portal)
    at = f"{base(client_record)}/gst/registrations/{reg['id']}/sales-recon"
    for month in ("2025-10", "2025-11"):
        refused = api.get(f"{at}/{month}/gstr1a/")
        assert refused.status_code == 409 and "Choose December 2025" in refused.json()["detail"]
    assert "Fetch this period" in api.get(f"{at}/2025-12/gstr1a/").json()["why"]
