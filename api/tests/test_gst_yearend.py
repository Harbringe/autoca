"""A quarterly filer's monthly tax, and the GSTR-9C: made ready here, finished on the portal."""

from __future__ import annotations

import datetime
import io

import openpyxl
import pytest

from api.tests.conftest import member, sign_in
from api.tests.test_bills import base, make_ledger, post_bill, voucher
from api.tests.test_gst_returns import (  # noqa: F401 -- the fixtures
    books,
    nine,
    year,
)
from api.tests.test_gstr1 import sale
from api.tests.test_gstr1_sandbox import portal  # noqa: F401 -- the fixture
from core.models import Role
from gst.models import GstPortalReturn

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures("fixture_adapters")]


def _at(client, reg, rest):
    return f"{base(client)}/gst/registrations/{reg['id']}/{rest}/"


def monthly(api, client, reg, month="2025-10", step="", body=None, expect=200):
    at = _at(client, reg, f"monthly-tax/{month}" + (f"/{step}" if step else ""))
    done = api.get(at) if body is None and not step else api.post(at, body or {}, format="json")
    assert done.status_code == expect, done.content
    return done.json()


@pytest.fixture
def quarterly(api, client_record, books, portal):  # noqa: F811
    reg = books[0]
    assert api.patch(f"{base(client_record)}/gst/registrations/{reg['id']}/", {"filing_frequency": "quarterly"}, format="json").status_code == 200
    portal.preference = "Q"
    return reg


def _last_quarter(portal, igst=3_000, cgst=101):  # noqa: F811
    portal.three_b["092025"] = {}
    portal.filed["092025"] = {"arn": "AA9", "ret_prd": "092025", "rtntype": "GSTR1", "status": "Filed", "valid": "Y"}
    portal.saved_3b["092025"] = {"tx_pmt": {"pdcash": [{"trans_typ": 30002, "ipd": igst, "cpd": cgst, "i_intrpd": 99}, {"trans_typ": 30003, "ipd": 0}]}}


def test_a_monthly_filer_pays_with_the_return(api, client_record, books, portal):  # noqa: F811
    reg = books[0]
    assert "files by the month" in monthly(api, client_record, reg)["why"]
    assert "files by the month" in monthly(api, client_record, reg, step="fetch", expect=409)["detail"]


def test_both_ways_are_worked_out_and_a_deposit_is_seen_to_arrive(api, client_record, quarterly, portal):  # noqa: F811
    reg = quarterly
    assert "GSTR-3B" in monthly(api, client_record, reg, "2025-12")["why"]
    start = monthly(api, client_record, reg)
    # 1,800 of IGST less 300 and 300 of credit.
    assert start["applies"] and start["due_on"] == "2025-11-25" and start["self_assessed"]["amounts"]["igst"] == 1_200_00 and not start["fixed"]["available"]
    assert "Read the ledgers" in monthly(api, client_record, reg, body={"method": "fixed"}, expect=409)["detail"]

    assert "is not filed" in monthly(api, client_record, reg, step="fetch")["fixed"]["why"]
    portal.three_b["092025"] = {}
    assert "did not show what was paid" in monthly(api, client_record, reg, step="fetch")["fixed"]["why"]  # not taken for nothing
    _last_quarter(portal)
    portal.cash["igst"]["tx"] = 200
    got = monthly(api, client_record, reg, step="fetch")
    assert got["fixed"]["amounts"] == {"igst": 1_050_00, "cgst": 35_00, "sgst": 0, "cess": 0} and "35%" in got["fixed"]["why"]  # interest is no part of it
    assert got["self_assessed"]["still"]["igst"] == 1_000_00 and not got["nothing_needed"]
    assert monthly(api, client_record, reg, body={"method": "fixed"})["method"] == "fixed"

    portal.cash["igst"]["tx"] = 1_250
    portal.cash_lines = [
        {"dpt_dt": "20/11/2025", "ref_no": "CPIN1", "tr_typ": "Cr", "igst": {"tx": 1_050}, "cgst": {"tx": 0}, "sgst": {"tx": 0}, "cess": {"tx": 0}},
        {"dpt_dt": "21/11/2025", "ref_no": "DR1", "tr_typ": "Dr", "igst": {"tx": 5}},
    ]
    done = monthly(api, client_record, reg, step="fetch")
    assert done["method"] == "fixed" and done["fixed"]["still"] == {"igst": 0, "cgst": 35_00, "sgst": 0, "cess": 0}
    assert [d["reference"] for d in done["deposits"]] == ["CPIN1"] and done["nothing_needed"]


def test_the_second_month_counts_the_first_and_a_monthly_past_pays_its_last_month(api, client_record, books, quarterly, portal):  # noqa: F811
    reg, buyer, sales, *_ = books
    assert post_bill(api, client_record, {**sale(buyer, sales, "N-1", 1_000_00, igst=180_00), "bill_date": "2025-11-05"}).status_code == 201
    portal.preference = "M"
    _last_quarter(portal)
    portal.cash["igst"]["tx"] = 1_200  # October's, deposited
    got = monthly(api, client_record, reg, "2025-11", step="fetch")
    assert got["fixed"]["amounts"]["igst"] == 3_000_00 and "September 2025" in got["fixed"]["why"]
    assert got["self_assessed"]["amounts"]["igst"] == 1_380_00 and got["self_assessed"]["still"]["igst"] == 180_00


# -- GSTR-9C


def nine_c(api, client, reg, body=None, step="", expect=200):
    at = _at(client, reg, "gstr9c/2024-25" + (f"/{step}" if step else ""))
    done = api.get(at) if body is None else api.post(at, body, format="json") if step else api.put(at, body, format="json")
    assert done.status_code == expect, done.content
    return done.json()


def _rows(state):
    return {r["key"]: r["values"] for r in state["rows"]}


def test_the_9c_sets_the_accounts_against_the_gstr9(api, client_record, books, year, portal):  # noqa: F811
    reg, buyer, sales, vendor, _ = books
    freight = make_ledger(api, client_record, "Freight Inward", "DIRECT_EXPENSE")
    assert post_bill(api, client_record, {**sale(buyer, sales, "Y-1", 11_000_00, igst=1_980_00), "bill_date": "2024-07-05"}).status_code == 201
    cart = voucher(vendor, freight, reference="F-1", cgst_paise=9_00, sgst_paise=9_00, heads=[{"ledger": freight["id"], "amount_paise": 100_00}], bill_date="2024-08-06")
    assert post_bill(api, client_record, cart).status_code == 201
    assert "Bring the GSTR-9" in nine_c(api, client_record, reg)["problems"][0]
    nine(api, client_record, reg, "fetch")
    got = nine_c(api, client_record, reg)
    r = _rows(got)
    assert (r["5A"]["txval"], r["5P"]["txval"], r["5Q"]["txval"], r["5R"]["txval"]) == (11_000_00, 11_000_00, 10_000_00, -1_000_00)
    assert (r["7E"]["txval"], r["7F"]["txval"], r["7G"]["txval"]) == (11_000_00, 10_000_00, -1_000_00)
    assert r["9E"] == {"txval": 11_000_00, "iamt": 1_980_00, "camt": 0, "samt": 0, "csamt": 0} and r["9F"]["camt"] == 90_00  # reverse charge on its own row
    assert (r["9P"]["iamt"], r["9Q"]["iamt"], r["9R"]["iamt"]) == (1_980_00, 1_800_00, -180_00)
    # 300+300 and 90+90 of purchases, and 9+9 on freight, against 390+390 taken.
    assert (r["12A"]["itc"], r["12E"]["itc"], r["12F"]["itc"]) == (798_00, 780_00, -18_00)
    assert r["14B"] == {"value": 100_00, "itc": 18_00, "eligible": 18_00} and r["14A"]["itc"] == 780_00 and r["14T"]["eligible"] == -18_00
    assert len([p for p in got["problems"] if "reason" in p]) == 4

    typed = {"rows": {"5O": {"txval": -1_000_00}, "12C": {"itc": 18_00}}, "reasons": {"10": ["Tax on 5O", " "]}}
    after = nine_c(api, client_record, reg, typed)
    r = _rows(after)
    assert r["5R"]["txval"] == r["7G"]["txval"] == r["12F"]["itc"] == 0 and after["reasons"]["10"] == ["Tax on 5O"] and after["problems"] == []
    assert "nothing to type" in nine_c(api, client_record, reg, {"rows": {"5P": {"txval": 1}}}, expect=409)["detail"]

    sheet = openpyxl.load_workbook(io.BytesIO(api.get(_at(client_record, reg, "gstr9c/2024-25/export")).content)).active
    cells = {row[0]: row for row in sheet.iter_rows(values_only=True) if row[0]}
    assert cells["5A"][2] == 11_000 and cells["5O"][2] == -1_000 and cells["10A"][1] == "Reason 1: Tax on 5O" and "Part V" in cells


def test_a_filed_9c_is_written_down_by_a_senior_after_the_gstr9(api, client_record, firm, year):  # noqa: F811
    reg = year
    filed = {"ack_num": "AC2703250000031", "filed_on": "2025-11-01"}
    assert "GSTR-9 is filed first" in nine_c(api, client_record, reg, filed, "filed", expect=409)["detail"]
    GstPortalReturn.objects.create(firm=firm, client_id=client_record.pk, registration_id=reg["id"], form="GSTR9", period_start=datetime.date(2024, 4, 1), status="FILED", ack_num="X")
    junior = sign_in(member(firm, Role.STAFF).user)
    assert junior.post(_at(client_record, reg, "gstr9c/2024-25/filed"), filed, format="json").status_code in (403, 404)
    assert "after the year is over" in nine_c(api, client_record, reg, {**filed, "filed_on": "2025-03-01"}, "filed", expect=409)["detail"]
    nine_c(api, client_record, reg, {**filed, "ack_num": "AC"}, "filed", expect=400)
    assert nine_c(api, client_record, reg, filed, "filed")["ack_num"] == filed["ack_num"]
    assert "is filed" in nine_c(api, client_record, reg, {"rows": {}}, expect=409)["detail"]
