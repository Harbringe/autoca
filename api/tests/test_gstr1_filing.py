"""Sending a GSTR-1 to the portal and filing it: upload, compare, make the summary, then file with the signatory's OTP.

Runs against the stub portal. Writing to the portal is switched off unless the server says otherwise.
"""

from __future__ import annotations

import pytest

from api.tests.test_bills import base, make_ledger, make_party, post_bill, valid_gstin
from api.tests.test_gstr1 import sale
from api.tests.test_gstr1_by_gstin import register
from ledger.models import MasterChange

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures("fixture_adapters")]

GSTIN = valid_gstin("27AABCU9603R1Z")
PAN = "ABCDE1234F"


@pytest.fixture(autouse=True)
def switched_on(settings):
    settings.GST_FILING_ENABLED = True
    settings.GST_FILING_ALLOW_STUB = True  # the stand-in portal, for tests only


@pytest.fixture
def books(api, client_record):
    reg = register(api, client_record, GSTIN)
    buyer = make_party(api, client_record, "Mehta Stores", role="CUSTOMER", gstin=valid_gstin("24AAACS1234A1Z"))
    sales = make_ledger(api, client_record, "Sales", "SALES")
    assert post_bill(api, client_record, sale(buyer, sales, "B-1", 10_000_00, igst=1_800_00)).status_code == 201
    return reg, buyer, sales


def url(client, reg, step=""):
    return f"{base(client)}/gst/registrations/{reg['id']}/gstr1/2025-10/{step + '/' if step else ''}"


def connect(api, client, reg):
    at = f"{base(client)}/gst/registrations/{reg['id']}/portal"
    assert api.post(f"{at}/otp/", {"username": "taxpayer"}, format="json").status_code == 204
    assert api.post(f"{at}/verify/", {"username": "taxpayer", "otp": "123456"}, format="json").status_code == 200


def step(api, client, reg, name, body=None, expect=200):
    done = api.post(url(client, reg, name), body or {}, format="json")
    assert done.status_code == expect, done.content
    return done.json() if done.content else None


def test_it_is_uploaded_compared_summarised_and_filed(api, client_record, books):
    reg, *_ = books
    connect(api, client_record, reg)
    assert step(api, client_record, reg, "upload")["status"] == "UPLOADED"
    checked = step(api, client_record, reg, "check")
    assert checked["portal_state"] == "processed" and checked["differences"] == []
    prepared = step(api, client_record, reg, "proceed")
    assert prepared["status"] == "PROCEEDED" and prepared["summary"]
    step(api, client_record, reg, "evc", {"pan": PAN}, expect=204)
    filed = step(api, client_record, reg, "file", {"pan": PAN, "otp": "123456", "gstin": GSTIN})
    assert filed["status"] == "FILED" and filed["ack_num"]
    assert step(api, client_record, reg, "upload", expect=409)["code"] == "gst_rule"
    assert api.get(url(client_record, reg)).json()["ack_num"] == filed["ack_num"]
    labels = [c.label for c in MasterChange.objects.filter(client=client_record)]
    assert any("GSTR-1" in label and "filed" in label for label in labels)


def test_nothing_is_sent_unless_the_server_has_filing_switched_on(api, client_record, books, settings):
    reg, *_ = books
    connect(api, client_record, reg)
    settings.GST_FILING_ENABLED = False
    assert "not switched on" in step(api, client_record, reg, "upload", expect=409)["detail"]
    assert api.get(url(client_record, reg)).json()["enabled"] is False


def test_an_upload_is_refused_while_something_blocks_it(api, client_record, books):
    reg, buyer, sales = books
    connect(api, client_record, reg)
    post_bill(api, client_record, sale(buyer, sales, "A NUMBER FAR TOO LONG", 1_000_00, igst=180_00))
    assert "16 characters" in step(api, client_record, reg, "upload", expect=409)["detail"]


def test_without_a_portal_session_it_asks_for_one(api, client_record, books):
    reg, *_ = books
    assert "Connect" in step(api, client_record, reg, "upload", expect=409)["detail"]


def test_books_that_change_after_the_upload_stop_it_until_uploaded_again(api, client_record, books):
    reg, buyer, sales = books
    connect(api, client_record, reg)
    step(api, client_record, reg, "upload")
    post_bill(api, client_record, sale(buyer, sales, "B-2", 2_000_00, igst=360_00))
    checked = step(api, client_record, reg, "check")
    assert any("B-2" in d and "not on the portal" in d for d in checked["differences"])
    step(api, client_record, reg, "proceed", expect=409)
    step(api, client_record, reg, "upload")
    step(api, client_record, reg, "proceed")
    post_bill(api, client_record, sale(buyer, sales, "B-3", 2_000_00, igst=360_00))
    body = {"pan": PAN, "otp": "123456", "gstin": GSTIN}
    assert "changed" in step(api, client_record, reg, "file", body, expect=409)["detail"]


def test_books_that_change_after_filing_are_reported(api, client_record, books):
    reg, buyer, sales = books
    connect(api, client_record, reg)
    for name in ("upload", "proceed"):
        step(api, client_record, reg, name)
    filed = step(api, client_record, reg, "file", {"pan": PAN, "otp": "123456", "gstin": GSTIN})
    assert filed["books_changed"] is False
    post_bill(api, client_record, sale(buyer, sales, "B-2", 2_000_00, igst=360_00))
    after = api.get(url(client_record, reg)).json()
    assert after["status"] == "FILED" and after["books_changed"] is True


def test_filing_is_a_seniors_act_and_needs_the_gstin_repeated(api, staff_api, client_record, books):
    reg, *_ = books
    connect(api, client_record, reg)
    step(api, client_record, reg, "upload")
    step(api, client_record, reg, "proceed")
    body = {"pan": PAN, "otp": "123456", "gstin": GSTIN}
    step(staff_api, client_record, reg, "evc", {"pan": PAN}, expect=403)
    step(staff_api, client_record, reg, "file", body, expect=403)
    assert "GSTIN" in step(api, client_record, reg, "file", {**body, "gstin": valid_gstin("29AABCU9603R1Z")}, expect=409)["detail"]
    assert "OTP" in step(api, client_record, reg, "file", {**body, "otp": "000000"}, expect=409)["detail"]
    assert api.get(url(client_record, reg)).json()["status"] == "PROCEEDED"


def test_a_quarterly_filers_first_two_months_are_sent_by_iff(api, client_record, books):
    reg, *_ = books
    connect(api, client_record, reg)
    at = f"{base(client_record)}/gst/registrations/{reg['id']}/"
    assert api.patch(at, {"filing_frequency": "quarterly"}, format="json").status_code == 200
    assert step(api, client_record, reg, "upload")["is_iff"] is True


def test_a_server_with_no_real_provider_never_records_a_filing(api, client_record, books, settings):
    reg, *_ = books
    connect(api, client_record, reg)
    settings.GST_FILING_ALLOW_STUB = False
    assert "provider" in step(api, client_record, reg, "upload", expect=409)["detail"]


def test_the_filing_request_always_names_the_gstin_and_the_period(api, client_record, books, monkeypatch):
    from integrations.gstportal.stub import StubGstPortal

    reg, *_ = books
    connect(api, client_record, reg)
    step(api, client_record, reg, "upload")
    step(api, client_record, reg, "proceed")
    sent = {}
    monkeypatch.setattr(StubGstPortal, "gstr1_summary", lambda self, token, year, month: {"sec_sum": [], "chksum": "x"})
    monkeypatch.setattr(StubGstPortal, "file_gstr1", lambda self, token, year, month, pan, otp, summary: sent.update(summary) or "ACK1")
    step(api, client_record, reg, "file", {"pan": PAN, "otp": "123456", "gstin": GSTIN})
    assert sent["gstin"] == GSTIN and sent["ret_period"] == "102025" and sent["chksum"] == "x"
