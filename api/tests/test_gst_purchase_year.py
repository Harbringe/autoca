"""A year's purchases against GSTR-2B: late bills found in another month, what is left open, and fetching the year's months."""

from __future__ import annotations

import datetime
import io
import json

import pytest
from openpyxl import load_workbook

from api.tests.conftest import member, sign_in
from api.tests.test_bills import make_ledger, make_party
from api.tests.test_gst_api import ACME, ME, _file, _g
from api.tests.test_gst_from_books import book
from core.models import Role
from core.provisioning import create_firm
from gst import services
from gst.models import GstRegistration, ReconRun
from integrations.gstportal.base import PortalError, PortalSessionExpired
from integrations.gstportal.stub import StubGstPortal
from integrations.registry import reset_adapter_cache

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures("fixture_adapters")]

BOLT = _g("29ABCPE1234F2Z")


@pytest.fixture(autouse=True)
def _setup(settings, monkeypatch):
    settings.INTEGRATIONS = {**settings.INTEGRATIONS, "gstportal": "integrations.gstportal.stub.StubGstPortal"}
    reset_adapter_cache()
    monkeypatch.setattr("django.utils.timezone.localdate", lambda *a, **k: datetime.date(2026, 12, 22))
    yield
    reset_adapter_cache()


@pytest.fixture
def base(api, client_record):
    root = f"/api/v1/clients/{client_record.pk}/gst"
    reg = api.post(f"{root}/registrations/", {"gstin": ME}, format="json").json()["id"]
    return root, reg


@pytest.fixture
def buy(api, client_record):
    parties = {ACME: make_party(api, client_record, "Acme Supplies", gstin=ACME), BOLT: make_party(api, client_record, "Bolt Traders", gstin=BOLT)}
    purchases = make_ledger(api, client_record)
    return lambda number, on, taxable, who=ACME: book(api, client_record, parties[who], purchases, number, on, taxable * 100, taxable * 9)


def inv(number, on, taxable, who=ACME, **extra):
    y, m, d = on.split("-")
    return who, {"inum": number, "dt": f"{d}-{m}-{y}", "txval": taxable, "cgst": taxable * 0.09, "sgst": taxable * 0.09, **extra}


def two_b(month, *invoices, amended=()):
    y, m = month.split("-")
    docs = {table: [{"ctin": who, "inv": [doc]} for who, doc in found] for table, found in (("b2b", invoices), ("b2ba", amended))}
    return json.dumps({"data": {"gstin": ME, "rtnprd": f"{m}{y}", "docdata": docs}}).encode()


def load(api, base, month, *invoices, amended=()):
    root, reg = base
    run = api.post(f"{root}/runs/", {"registration": reg, "period": month}, format="json").json()["id"]
    got = api.post(f"{root}/runs/{run}/portal/", _file("2b.json", two_b(month, *invoices, amended=amended)), format="multipart")
    assert got.status_code == 200, got.content
    return run


def year(api, base, fy=2025):
    got = api.get(f"{base[0]}/registrations/{base[1]}/purchase-year/?fy={fy}")
    assert got.status_code == 200, got.content
    data = got.json()
    # Every document is in exactly one status, so the statuses, the months and the two sides always tie.
    for side in ("books", "portal"):
        assert sum(t[f"{side}_tax"] for t in data["totals"]) == sum((p[side] or {"tax": 0})["tax"] for p in data["periods"])
    assert sum(p["timing"] for p in data["periods"]) == 0
    return data


def found(data):
    return {(x["number"], x["status"]) for x in data["lines"]}


def count(data, status):
    return next((t["count"] for t in data["totals"] if t["status"] == status), 0)


def test_a_march_bill_filed_in_may_is_found_in_another_month(api, base, buy):
    buy("INV-1", "2025-06-10", 1000)
    buy("INV-2", "2026-03-20", 500)
    buy("INV-3", "2025-07-05", 200)
    load(api, base, "2025-06", inv("INV-1", "2025-06-10", 1000))
    load(api, base, "2026-05", inv("INV-2", "2026-03-20", 500), inv("NEXT-1", "2026-05-02", 900))
    data = year(api, base)

    assert found(data) == {("INV-2", "other_month"), ("INV-3", "waiting")} and count(data, "matched") == 1
    late = next(x for x in data["lines"] if x["number"] == "INV-2")
    assert (late["books_month"], late["portal_month"], late["open"]) == ("2026-03", "2026-05", False)
    months = {p["month"]: p for p in data["periods"]}
    assert months["2026-03"]["timing"] == 90_00 and months["2026-05"]["timing"] == -90_00
    assert months["2026-05"]["portal"]["tax"] == 90_00, "next year's own bills are not this year's"
    assert months["2025-07"]["open"] == 0 and list(months)[-1] == "2026-10"
    load(api, base, "2025-07")
    assert ("INV-3", "not_in_2b") in found(year(api, base)), "missing only once its own month is here"


def test_what_is_not_fetched_is_named_and_so_is_the_last_chance(api, base, buy):
    buy("INV-1", "2026-09-10", 1000)
    load(api, base, "2026-09")
    data = year(api, base, 2026)
    assert "2026-10" in data["missing"] and "2026-09" not in data["missing"] and "2026-12" not in data["missing"]
    assert year(api, base)["lines"] == []
    assert data["lines"][0]["remark"] == "Not in the GSTR-2Bs fetched so far. Not fetched: October 2026 and November 2026."
    load(api, base, "2026-10")
    load(api, base, "2026-11")
    assert "October 2027's return is the last" in year(api, base, 2026)["lines"][0]["remark"]


def test_last_years_bill_reported_late_is_not_taken_for_this_years_of_the_same_number(api, base, buy):
    buy("1", "2025-05-10", 1000)
    load(api, base, "2025-04", inv("1", "2025-03-28", 700), inv("88", "2025-03-30", 300))
    assert found(year(api, base)) == {("1", "waiting"), ("1", "previous_year"), ("88", "previous_year")}
    load(api, base, "2025-05", inv("1", "2025-05-10", 1000))
    data = year(api, base)
    assert found(data) == {("1", "previous_year"), ("88", "previous_year")} and count(data, "matched") == 1


def test_a_bill_the_supplier_dated_in_march_and_the_books_in_april_is_one_bill(api, base, buy):
    buy("7", "2025-04-02", 1000)
    load(api, base, "2025-04", inv("7", "2025-03-31", 1000))
    assert count(year(api, base), "matched") == 1


def test_a_bill_the_supplier_dated_in_april_and_the_books_in_march_is_one_bill(api, base, buy):
    buy("9", "2026-03-31", 1000)
    load(api, base, "2026-04", inv("9", "2026-04-01", 1000), inv("10", "2026-04-02", 1000))
    data = year(api, base)
    assert found(data) == {("9", "other_month")}, "and next year's own bill stays out"
    assert next(p for p in data["periods"] if p["month"] == "2026-04")["portal"]["tax"] == 180_00


def test_equal_bills_with_the_same_number_every_year_are_kept_apart(api, base, buy):
    buy("12", "2026-03-01", 1000)
    load(api, base, "2025-04", inv("12", "2025-03-01", 1000))
    load(api, base, "2026-03", inv("12", "2026-03-01", 1000))
    data = year(api, base)
    assert found(data) == {("12", "previous_year")} and count(data, "matched") == 1


def test_last_years_bill_amended_leaves_this_years_of_that_number_alone(api, base, buy):
    buy("1", "2025-04-10", 1000)
    load(api, base, "2025-04", inv("1", "2025-04-10", 1000))
    load(api, base, "2025-06", amended=(inv("1A", "2025-02-10", 700, oinum="1"),))
    data = year(api, base)
    assert found(data) == {("1A", "previous_year")} and count(data, "matched") == 1


def test_an_amendment_in_a_later_month_takes_the_originals_place(api, base, buy):
    buy("A-1", "2025-05-10", 1000)
    buy("A-9", "2025-05-12", 400)
    load(api, base, "2025-05", inv("A-1", "2025-05-10", 900), inv("A-2", "2025-05-12", 400))
    assert found(year(api, base)) == {("A-1", "differs"), ("A-9", "to_confirm")}
    load(api, base, "2025-08", amended=(inv("A-1", "2025-05-10", 1000, oinum="A-1"), inv("A-9", "2025-05-12", 400, oinum="A-2")))
    assert found(year(api, base)) == {("A-1", "other_month"), ("A-9", "other_month")}


def test_equal_monthly_bills_are_not_offered_as_each_other(api, base, buy):
    buy("R-05", "2025-05-01", 1000)
    load(api, base, "2025-05")
    load(api, base, "2025-06", inv("R-06", "2025-06-01", 1000))
    assert found(year(api, base)) == {("R-05", "not_in_2b"), ("R-06", "not_in_books")}


def test_a_signed_off_month_is_read_never_changed_and_its_decisions_hold(api, base, buy):
    root, reg = base
    buy("INV-1", "2025-06-10", 1000)
    buy("INV-2", "2025-06-11", 1000)
    buy("INV-3", "2025-06-12", 1000)
    run = load(api, base, "2025-06", inv("INV-1", "2025-06-10", 1000), inv("INV-2", "2025-06-11", 900), inv("INV-3", "2025-06-12", 900))
    api.post(f"{root}/runs/{run}/register-from-books/")
    rows = {r["book"]["invoice_no"]: r["id"] for g in api.post(f"{root}/runs/{run}/reconcile/").json()["groups"] for r in g["rows"]}
    api.post(f"{root}/runs/{run}/decisions/", {"match": rows["INV-2"], "kind": "accept_match", "note": "Rounded"}, format="json")
    api.post(f"{root}/runs/{run}/decisions/", {"match": rows["INV-3"], "kind": "defer"}, format="json")
    assert api.post(f"{root}/runs/{run}/sign-off/").status_code == 200
    before = api.get(f"{root}/runs/{run}/").json()

    data = year(api, base)
    assert found(data) == {("INV-2", "decided"), ("INV-3", "differs")} and count(data, "matched") == 1
    assert "Rounded" in next(x["remark"] for x in data["lines"] if x["number"] == "INV-2")
    assert next(p for p in data["periods"] if p["month"] == "2025-06")["signed_off"] is True
    connect(reg)
    assert api.post(f"{root}/registrations/{reg}/purchase-year/2025-06/fetch/").status_code == 409
    assert api.get(f"{root}/runs/{run}/").json() == before


def test_an_uploaded_register_stands_for_its_month(api, base, buy):
    root, _reg = base
    buy("INV-1", "2025-06-10", 1000)
    run = load(api, base, "2025-06", inv("UP-1", "2025-06-15", 1000))
    api.post(f"{root}/runs/{run}/register/", _file("r.csv", f"GSTIN,Invoice No,Date,Taxable Value,CGST,SGST\n{ACME},UP-1,15-06-2025,1000,90,90\n".encode()), format="multipart")
    data = year(api, base)
    assert found(data) == set() and count(data, "matched") == 1
    assert next(p for p in data["periods"] if p["month"] == "2025-06")["source"] == "file"


def test_a_quarterly_filer_has_quarters_up_to_september_after_the_year(api, base, buy):
    root, reg = base
    api.patch(f"{root}/registrations/{reg}/", {"filing_frequency": "quarterly"}, format="json")
    buy("INV-1", "2025-07-10", 1000)
    load(api, base, "2025-09", inv("INV-1", "2025-07-10", 1000))
    data = year(api, base)
    assert [p["month"] for p in data["periods"]] == ["2025-06", "2025-09", "2025-12", "2026-03", "2026-06", "2026-09"]
    assert count(data, "matched") == 1 and data["periods"][1]["covers"] == ["2025-07", "2025-08", "2025-09"]
    connect(reg)
    assert api.post(f"{root}/registrations/{reg}/purchase-year/2025-08/fetch/").status_code == 409


def connect(reg):
    services.portal_finish(GstRegistration.objects.get(pk=reg), "owner", "123456")


def test_fetching_a_month(api, base, buy, monkeypatch):
    root, reg = base
    url = f"{root}/registrations/{reg}/purchase-year"
    refused = api.post(f"{url}/2025-06/fetch/")
    assert refused.status_code == 409 and refused.json()["code"] == "gst_portal_sign_in"
    connect(reg)
    buy("INV-1", "2025-06-10", 1000)
    monkeypatch.setattr(StubGstPortal, "fetch_gstr2b", lambda self, token, y, m: two_b(f"{y}-{m:02d}", inv("INV-1", "2025-06-10", 1000)))
    assert api.post(f"{url}/2025-06/fetch/").json() == {"month": "2025-06", "rows": 1}
    assert api.post(f"{url}/2026-12/fetch/").status_code == 409  # not over
    assert api.post(f"{url}/soon/fetch/").status_code == 409

    # The month opens with the booked bills in and matched, not asking for either side again.
    run = ReconRun.objects.get()
    opened = api.get(f"{root}/runs/{run.pk}/").json()
    assert (opened["register_from_books"], opened["register_rows"], opened["portal_fetched"], opened["portal_rows"]) == (True, 1, True, 1)
    assert [x["status"] for x in opened["lines"]] == ["Matched"]
    # Fetched again, it is matched again.
    api.post(f"{url}/2025-06/fetch/")
    assert run.matches.count() == 1

    # A month the portal refuses leaves nothing behind, and the session ending has a code of its own.
    def refuse(error):
        def fetch(self, token, y, m):
            raise error("no")
        monkeypatch.setattr(StubGstPortal, "fetch_gstr2b", fetch)

    monkeypatch.setattr(StubGstPortal, "fetch_gstr2b", lambda self, token, y, m: b'{"a": 1}')
    assert api.post(f"{url}/2025-07/fetch/").status_code == 422 and ReconRun.objects.count() == 1
    refuse(PortalError)
    got = api.post(f"{url}/2025-07/fetch/")
    assert got.status_code == 409 and got.json()["code"] == "gst_rule"
    refuse(PortalSessionExpired)
    assert api.post(f"{url}/2025-07/fetch/").json()["code"] == "gst_portal_sign_in"
    assert ReconRun.objects.count() == 1 and not services.portal_connected(GstRegistration.objects.get(pk=reg))


def test_fetching_a_month_leaves_an_uploaded_register_alone_and_waits_when_nothing_is_booked(api, base, buy, monkeypatch):
    root, reg = base
    connect(reg)
    monkeypatch.setattr(StubGstPortal, "fetch_gstr2b", lambda self, token, y, m: two_b(f"{y}-{m:02d}", inv("INV-1", f"{y}-{m:02d}-10", 1000)))
    api.post(f"{root}/registrations/{reg}/purchase-year/2025-06/fetch/")
    empty = api.get(f"{root}/runs/{ReconRun.objects.get().pk}/").json()
    assert empty["has_portal"] and not empty["has_register"] and not empty["lines"]

    buy("INV-1", "2025-07-10", 1000)
    run = api.post(f"{root}/runs/", {"registration": reg, "period": "2025-07"}, format="json").json()["id"]
    sheet = f"Supplier Name,GSTIN,Invoice No,Date,Taxable Value,CGST,SGST\nAcme,{ACME},UP-1,10-07-2025,500,45,45\n"
    api.post(f"{root}/runs/{run}/register/", _file("r.csv", sheet.encode()), format="multipart")
    api.post(f"{root}/registrations/{reg}/purchase-year/2025-07/fetch/")
    kept = api.get(f"{root}/runs/{run}/").json()
    assert not kept["register_from_books"] and kept["register_rows"] == 1 and kept["portal_rows"] == 1


def test_the_excel_has_the_months_and_only_what_is_open(api, base, buy):
    root, reg = base
    buy("INV-1", "2025-06-10", 1000)
    buy("=HACK()", "2025-07-10", 1000)
    load(api, base, "2025-06")
    load(api, base, "2025-07")
    load(api, base, "2025-08", inv("INV-1", "2025-06-10", 1000))
    out = api.get(f"{root}/registrations/{reg}/purchase-year/export/?fy=2025")
    assert out.status_code == 200 and "FY2025" in out["Content-Disposition"]
    book_ = load_workbook(io.BytesIO(out.content))
    months, opened = book_.worksheets
    assert months["A3"].value.startswith("INCOMPLETE. GSTR-2B not fetched for: April 2025,")
    assert months["A8"].value == "June 2025" and months["D8"].value == 180 and months["H8"].value == 180
    assert [r[3].value for r in opened.iter_rows(min_row=6, max_row=6)] == ["'=HACK()"] or not str(opened["D6"].value).startswith("=")
    assert opened["A7"].value == "Total" and opened["L7"].value == "=SUM(L6:L6)"


def test_another_firm_sees_and_fetches_nothing(api, client_record):
    stranger = sign_in(member(create_firm("Other Firm"), Role.FIRM_ADMIN, email="x@other.example").user)
    root = f"/api/v1/clients/{client_record.pk}/gst"
    reg = api.post(f"{root}/registrations/", {"gstin": ME}, format="json").json()["id"]
    url = f"{root}/registrations/{reg}/purchase-year"
    assert api.get(f"{url}/").status_code == 400  # no year asked for
    assert api.get(f"{url}/?fy=2025").status_code == 200
    assert stranger.get(f"{url}/?fy=2025").status_code == 404 and stranger.post(f"{url}/2025-06/fetch/").status_code == 404
