"""The GSTR-1 steps through the real Sandbox adapter, against a stand-in that answers as Sandbox's published reference does."""

from __future__ import annotations

import pytest

from api.tests.test_bills import base, make_ledger, make_party, post_bill, valid_gstin
from api.tests.test_gstr1 import sale
from api.tests.test_gstr1_by_gstin import register
from api.tests.test_gstr1_filing import GSTIN, PAN, connect, step, url
from gst.models import GstReturnFiling
from integrations.sandbox_client import SandboxClient
from integrations.tests.fake_sandbox import FakeSandbox, no

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures("fixture_adapters")]
FILE = {"pan": PAN, "otp": "123456", "gstin": GSTIN}


@pytest.fixture
def portal(monkeypatch, settings):
    from integrations.gstportal.sandbox import SandboxGstPortal

    fake = FakeSandbox()
    monkeypatch.setattr(SandboxClient, "_send", lambda self, method, path, **kw: fake.send(method, path, **kw))
    adapter = SandboxGstPortal("key_test_x", "secret")
    for module in ("gst.filing", "gst.services", "gst.sales_recon", "integrations.registry"):
        monkeypatch.setattr(f"{module}.get_gstportal", lambda: adapter)
    settings.GST_FILING_ENABLED = True
    return fake


@pytest.fixture
def books(api, client_record, portal):
    reg = register(api, client_record, GSTIN)
    buyer = make_party(api, client_record, "Mehta Stores", role="CUSTOMER", gstin=valid_gstin("24AAACS1234A1Z"))
    sales = make_ledger(api, client_record, "Sales", "SALES")
    assert post_bill(api, client_record, sale(buyer, sales, "B-1", 10_000_00, igst=1_800_00)).status_code == 201
    connect(api, client_record, reg)
    return reg, buyer, sales


def test_the_whole_path_with_a_portal_that_takes_its_time(api, client_record, books, portal):
    reg, *_ = books
    portal.waits = 1
    step(api, client_record, reg, "upload")
    assert step(api, client_record, reg, "check")["portal_state"] == "pending"
    ready = step(api, client_record, reg, "check")
    assert ready["portal_state"] == "processed" and ready["differences"] == [] and ready["notes"] == []
    made = step(api, client_record, reg, "proceed")
    assert made["status"] == "PROCEEDED" and made["portal_state"] == "pending" and made["summary"] == []
    later = step(api, client_record, reg, "check")  # the summary was not ready then; comparing again shows it
    assert later["portal_state"] == "processed" and [r["sec_nm"] for r in later["summary"]] == ["B2B"]
    step(api, client_record, reg, "evc", {"pan": PAN}, expect=204)
    filed = step(api, client_record, reg, "file", FILE)
    assert filed["status"] == "FILED" and filed["ack_num"] == portal.filed["102025"]["arn"]
    assert [c[0] for c in portal.calls].count("file") == 1


def test_the_summary_shows_each_section_once(api, client_record, books):
    reg, *_ = books
    step(api, client_record, reg, "upload")
    assert [r["sec_nm"] for r in step(api, client_record, reg, "proceed")["summary"]] == ["B2B"]


def test_a_filing_whose_answer_is_lost_is_found_filed_and_not_sent_again(api, client_record, books, portal):
    reg, *_ = books
    step(api, client_record, reg, "upload")
    step(api, client_record, reg, "proceed")
    portal.fail["file"] = "lost"
    filed = step(api, client_record, reg, "file", FILE)
    assert filed["status"] == "FILED" and filed["ack_num"] and filed["books_changed"] is False
    assert "already filed" in step(api, client_record, reg, "file", FILE, expect=409)["detail"]
    assert [c[0] for c in portal.calls].count("file") == 1


def test_when_even_that_cannot_be_asked_it_says_the_outcome_is_not_known(api, client_record, books, portal):
    reg, *_ = books
    step(api, client_record, reg, "upload")
    step(api, client_record, reg, "proceed")
    portal.fail |= {"file": "lost", "track": "lost"}
    assert "not known whether" in step(api, client_record, reg, "file", FILE, expect=409)["detail"]
    assert step(api, client_record, reg, "check")["status"] == "FILED"


def test_a_return_filed_on_the_portal_itself_is_recorded_not_uploaded(api, client_record, books, portal):
    reg, *_ = books
    portal.filed["102025"] = {"arn": "AA1", "ret_prd": "102025", "dof": "08-11-2025", "rtntype": "GSTR1", "status": "Filed", "valid": "Y"}
    done = step(api, client_record, reg, "upload")
    assert done["status"] == "FILED" and done["ack_num"] == "AA1" and done["books_changed"] is False
    assert done["filed_at"].startswith("2025-11-08")
    assert "save" not in [c[0] for c in portal.calls]


def test_something_typed_on_the_portal_after_the_summary_is_not_filed(api, client_record, books, portal):
    reg, *_ = books
    step(api, client_record, reg, "upload")
    step(api, client_record, reg, "proceed")
    portal.saved["102025"]["b2b"]["OLD-9"] = (valid_gstin("24AAACS1234A1Z"), {"inum": "OLD-9", "pos": "24", "itms": [{"num": 1, "itm_det": {"rt": 18, "txval": 5}}]})
    assert "OLD-9" in step(api, client_record, reg, "file", FILE, expect=409)["detail"]
    assert portal.filed == {}


def test_a_wrong_otp_files_nothing(api, client_record, books, portal):
    reg, *_ = books
    step(api, client_record, reg, "upload")
    step(api, client_record, reg, "proceed")
    assert "Invalid OTP" in step(api, client_record, reg, "file", {**FILE, "otp": "999999"}, expect=409)["detail"]
    assert portal.filed == {} and api.get(url(client_record, reg)).json()["status"] == "PROCEEDED"


def test_someone_who_is_not_the_signatory_is_refused_in_the_portals_words(api, client_record, books):
    reg, *_ = books
    step(api, client_record, reg, "upload")
    step(api, client_record, reg, "proceed")
    assert "authorized signatory" in step(api, client_record, reg, "evc", {"pan": "ZZZZZ9999Z"}, expect=409)["detail"]


def test_an_earlier_3b_not_filed_is_said_as_the_portal_says_it(api, client_record, books, portal):
    reg, *_ = books
    step(api, client_record, reg, "upload")
    portal.fail["proceed"] = no("RET192409", "As per Rule 59(6) this GSTR-1 cannot be Filed as GSTR-3B for September-2025 is not Filed.")
    assert "September-2025 is not Filed" in step(api, client_record, reg, "proceed", expect=409)["detail"]
    assert api.get(url(client_record, reg)).json()["status"] == "UPLOADED"


def test_a_refused_invoice_is_named(api, client_record, books, portal):
    reg, *_ = books
    step(api, client_record, reg, "upload")
    request = next(iter(portal.requests.values()))
    request["outcome"] = {"status_cd": "PE", "error_report": {"b2b": [{"ctin": "24X", "error_cd": "RET191114", "error_msg": "Date is Invalid.", "inv": [{"inum": "B-1"}]}]}}
    assert step(api, client_record, reg, "check")["errors"] == ["B-1: Date is Invalid. (RET191114)"]
    step(api, client_record, reg, "proceed", expect=409)


def test_an_invoice_only_the_portal_has_stops_filing_until_its_copy_is_cleared(api, staff_api, client_record, books, portal):
    reg, *_ = books
    step(api, client_record, reg, "upload")
    portal.saved["102025"]["b2b"]["OLD-9"] = (valid_gstin("24AAACS1234A1Z"), {"inum": "OLD-9", "pos": "24", "itms": [{"num": 1, "itm_det": {"rt": 18, "txval": 5}}]})
    assert any("OLD-9" in line for line in step(api, client_record, reg, "check")["differences"])
    step(api, client_record, reg, "proceed", expect=409)
    step(staff_api, client_record, reg, "clear", expect=403)
    portal.waits = 1
    assert step(api, client_record, reg, "clear")["status"] == "CLEARED"
    assert "clearing" in step(api, client_record, reg, "upload", expect=409)["detail"]
    portal.waits = 0
    step(api, client_record, reg, "upload")
    assert step(api, client_record, reg, "check")["differences"] == []


def test_a_month_with_no_sales_is_filed_nil(api, client_record, books, portal):
    reg, *_ = books
    at = url(client_record, reg).replace("2025-10", "2025-09")
    assert api.get(at).json()["nil_possible"] is True and api.get(url(client_record, reg)).json()["nil_possible"] is False
    assert "not a nil return" in step(api, client_record, reg, "nil", expect=409)["detail"]
    made = api.post(f"{at}nil/").json()
    assert made["status"] == "PROCEEDED" and made["is_nil"] is True
    assert api.post(f"{at}evc/", {"pan": PAN}, format="json").status_code == 204
    assert api.post(f"{at}file/", FILE, format="json").json()["status"] == "FILED"
    sent = {c[0]: c for c in portal.calls}
    assert sent["proceed"][2] == {"is_nil": "Y"}
    assert sent["file"][3] == {"gstin": GSTIN, "ret_period": "092025", "isnil": "Y"}


def test_a_nil_return_is_refused_when_the_portal_holds_sales(api, client_record, books, portal):
    reg, *_ = books
    portal.saved["092025"] = {"b2cs": {("27", 5): {"pos": "27", "rt": 5, "txval": 10}}}
    done = api.post(url(client_record, reg).replace("2025-10", "2025-09") + "nil/")
    assert done.status_code == 409 and "already holds sales" in done.json()["detail"]
    portal.saved.clear()
    portal.fail["summary"] = {"code": 200, "data": {"status_cd": "1", "data": {"sec_sum": [{"sec_nm": "EXP", "ttl_rec": 1, "ttl_tax": 500}]}}}
    assert api.post(url(client_record, reg).replace("2025-10", "2025-09") + "nil/").status_code == 409, "an export typed on the portal"


def test_a_quarterly_filer_sends_the_whole_quarter_in_its_last_month(api, client_record, books, portal):
    reg, buyer, sales = books
    portal.preference = "Q"
    assert "monthly" not in step(api, client_record, reg, "upload", expect=409)["detail"]
    assert api.patch(f"{base(client_record)}/gst/registrations/{reg['id']}/", {"filing_frequency": "quarterly"}, format="json").status_code == 200
    post_bill(api, client_record, {**sale(buyer, sales, "B-2", 2_000_00, igst=360_00), "bill_date": "2025-12-05"})
    work = api.get(f"{base(client_record)}/reports/gstr1/", {"month": "2025-12"}).json()
    assert [r["number"] for r in work["b2b"]["rows"]] == ["B-1", "B-2"] and work["agrees_with_3b"] is True
    assert work["covers"] == ["2025-10", "2025-11", "2025-12"]


def test_an_hsn_code_too_short_for_the_turnover_is_refused_before_the_upload(api, client_record, books, portal):
    from gst import filing

    reg = GstReturnFiling._meta.get_field("registration").related_model.objects.get(pk=books[0]["id"])
    payload = {"hsn": {"hsn_b2b": [{"hsn_sc": "1507"}]}}
    filing._agrees_with_portal_profile(reg, filing._period("2025-10"), payload)
    portal.turnover = 6_00_00_000
    with pytest.raises(filing.GstError, match="6 digits: 1507"):
        filing._agrees_with_portal_profile(reg, filing._period("2025-10"), payload)
    portal.preference = "Q"
    with pytest.raises(filing.GstError, match="filing quarterly"):
        filing._agrees_with_portal_profile(reg, filing._period("2025-10"), payload)


def test_no_iff_is_sent_once_the_quarter_is_filed(client_record, api, books, portal):
    from gst import filing
    from gst.models import GstRegistration

    reg = GstRegistration.objects.get(pk=books[0]["id"])
    reg.filing_frequency, portal.preference = "quarterly", "Q"
    portal.filed["122025"] = {"arn": "AA2", "ret_prd": "122025", "rtntype": "GSTR1", "status": "Filed", "valid": "Y"}
    with pytest.raises(filing.GstError, match="December 2025 is already filed"):
        filing._agrees_with_portal_profile(reg, filing._period("2025-11"), {})
