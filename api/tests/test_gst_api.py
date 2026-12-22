"""GST reconciliation over HTTP: permissions, isolation, and the whole flow."""

from __future__ import annotations

import io
import json

import pytest

from api.tests.conftest import member, sign_in
from core.identifiers import gstin_check_character
from core.models import Role
from core.provisioning import create_firm

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures("fixture_adapters")]

V1 = "/api/v1"


def _g(first):
    return first + gstin_check_character(first)


ME = _g("27AAAPL1234C1Z")
ACME = _g("29ABCPE1234F1Z")

REGISTER = (
    "GSTIN,Invoice No,Date,Taxable Value,CGST,SGST\n"
    f"{ACME},INV-1,12-08-2026,10000,900,900\n"
    f"{ACME},INV-3,25-08-2026,2000,180,180\n"
).encode()

PORTAL = json.dumps(
    {"data": {"gstin": ME, "rtnprd": "082026", "docdata": {"b2b": [{"ctin": ACME, "inv": [
        {"inum": "INV-1", "dt": "12-08-2026", "txval": 10000, "cgst": 900, "sgst": 900}]}]}}}
).encode()


def _file(name, data):
    f = io.BytesIO(data)
    f.name = name
    return {"file": f}


def _start(api, client_record):
    base = f"{V1}/clients/{client_record.pk}/gst"
    reg = api.post(f"{base}/registrations/", {"gstin": ME}, format="json")
    assert reg.status_code == 201, reg.content
    run = api.post(f"{base}/runs/", {"registration": reg.json()["id"], "period": "2026-08"}, format="json")
    assert run.status_code == 201, run.content
    return base, run.json()["id"]


def test_the_whole_flow_over_http(api, client_record):
    base, run = _start(api, client_record)
    assert api.post(f"{base}/runs/{run}/register/", _file("r.csv", REGISTER), format="multipart").status_code == 200
    assert api.post(f"{base}/runs/{run}/portal/", _file("2b.json", PORTAL), format="multipart").status_code == 200
    body = api.post(f"{base}/runs/{run}/reconcile/").json()

    assert body["summary"]["eligible_paise"] == 1800_00
    assert [g["kind"] for g in body["groups"]] == ["missing_in_2b", "matched"]
    assert any("Follow up" in a["text"] for a in body["actions"])

    out = api.get(f"{base}/runs/{run}/export/")
    assert out.status_code == 200 and out.content[:2] == b"PK"  # an xlsx is a zip

    signed = api.post(f"{base}/runs/{run}/sign-off/")
    assert signed.status_code == 200 and signed.json()["status"] == "signed_off"
    frozen = api.post(f"{base}/runs/{run}/reconcile/")
    assert frozen.status_code == 409 and frozen.json()["code"] == "gst_rule"


def test_a_file_that_is_not_2b_is_a_422_with_a_reason(api, client_record):
    base, run = _start(api, client_record)
    r = api.post(f"{base}/runs/{run}/portal/", _file("2b.json", b'{"a": 1}'), format="multipart")
    assert r.status_code == 422 and r.json()["code"] == "gst_file_unreadable"


def test_staff_can_prepare_but_not_sign_off(firm, client_record, staff_api, api):
    base, run = _start(staff_api, client_record)
    staff_api.post(f"{base}/runs/{run}/register/", _file("r.csv", REGISTER), format="multipart")
    staff_api.post(f"{base}/runs/{run}/portal/", _file("2b.json", PORTAL), format="multipart")
    staff_api.post(f"{base}/runs/{run}/reconcile/")
    assert staff_api.post(f"{base}/runs/{run}/sign-off/").status_code == 403


def test_a_reader_can_look_but_not_change(firm, client_record, api):
    _start(api, client_record)
    reader = sign_in(member(firm, Role.READ_ONLY, email="viewer@example.com").user)
    base = f"{V1}/clients/{client_record.pk}/gst"
    assert reader.get(f"{base}/registrations/").status_code == 200
    assert reader.post(f"{base}/registrations/", {"gstin": ACME}, format="json").status_code == 403


def test_another_firms_client_and_runs_are_not_found(api, client_record):
    other = create_firm("Other Firm")
    intruder = sign_in(member(other, Role.SENIOR_CA, email="x@other.example").user)
    base, run = _start(api, client_record)
    assert intruder.get(f"{base}/runs/{run}/").status_code == 404
    assert intruder.get(f"{base}/registrations/").status_code == 404


def test_the_working_paper_never_turns_typed_text_into_a_formula_or_holds_an_illegal_character(api, client_record):
    from openpyxl import load_workbook

    base, run = _start(api, client_record)
    register = (
        "GSTIN,Invoice No,Date,Taxable Value,CGST,SGST,Supplier Name\n"
        f'{ACME},=1+1,12-08-2026,10000,900,900,"=HYPERLINK(""http://x.example"",""go"")"\n'
        f"{ACME},+SUM(A1),13-08-2026,100,9,9,-2+3\n"
        f"{ACME},@cmd,14-08-2026,100,9,9,\tTabbed\n"
        f"{ACME},INV-9,15-08-2026,100,9,9,Bad\x01Name\n"
    ).encode()
    assert api.post(f"{base}/runs/{run}/register/", _file("r.csv", register), format="multipart").status_code == 200
    assert api.post(f"{base}/runs/{run}/portal/", _file("2b.json", PORTAL), format="multipart").status_code == 200
    assert api.post(f"{base}/runs/{run}/reconcile/").status_code == 200

    out = api.get(f"{base}/runs/{run}/export/")

    assert out.status_code == 200
    wb = load_workbook(io.BytesIO(out.content))
    cells = [c for ws in wb for row in ws.iter_rows() for c in row if c.value is not None]
    # The paper's own totals are formulas; nothing another person typed is ever inside one.
    typed = ("1+1", "SUM(A1)", "HYPERLINK", "@cmd", "Bad", "Tabbed")
    assert not [c.value for c in cells if c.data_type == "f" and any(t in c.value for t in typed)]
    text = [str(c.value) for c in cells]
    # "=1+1" pairs with a portal invoice, whose number is shown; ours is quoted inside the remark.
    assert any("books '=1+1'" in t for t in text) and "'@cmd" in text and "'+SUM(A1)" in text
    assert any(t == "BadName" for t in text), [t for t in text if "Bad" in t or "INV" in t or "Tab" in t]


@pytest.mark.parametrize("mapping", ["[1]", '"x"', "5", '{"invoice_no": 3}'])
def test_a_column_mapping_that_is_not_an_object_of_strings_is_a_422(api, client_record, mapping):
    base, run = _start(api, client_record)
    r = api.post(
        f"{base}/runs/{run}/register/", {**_file("r.csv", REGISTER), "mapping": mapping}, format="multipart"
    )
    assert r.status_code == 422 and r.json()["code"] == "gst_file_unreadable"


@pytest.mark.parametrize(
    "document",
    [
        b'{"data":{"docdata":{"b2b":5}}}',
        b'{"data":{"docdata":{"b2b":["x"]}}}',
        b'{"data":{"docdata":{"b2b":[{"inv":"x"}]}}}',
        b'{"data":{"docdata":{"b2b":[{"inv":[{"items":3}]}]}}}',
        b'{"data":{"docdata":{"b2b":[{"ctin":[1],"inv":[{"txval":[1]}]}]}}}',
        b'{"data":{"docdata":[]}}',
        b"[" * 200_000,
    ],
    ids=["b2b-number", "b2b-string", "supplier-not-doc", "items-number", "odd-types", "docdata-list", "deep-nesting"],
)
def test_malformed_gstr2b_shapes_are_a_422_not_a_500(api, client_record, document):
    base, run = _start(api, client_record)
    r = api.post(f"{base}/runs/{run}/portal/", _file("2b.json", document), format="multipart")
    assert r.status_code == 422 and r.json()["code"] == "gst_file_unreadable"


def test_the_registrations_list_is_the_paginated_envelope(api, client_record):
    _start(api, client_record)
    body = api.get(f"{V1}/clients/{client_record.pk}/gst/registrations/").json()

    assert set(body) == {"count", "next", "previous", "results"}
    assert body["count"] == 1 and body["results"][0]["gstin"] == ME


def test_the_schema_documents_the_gst_and_assistant_responses():
    from drf_spectacular.generators import SchemaGenerator

    paths = SchemaGenerator().get_schema(request=None, public=True)["paths"]
    base = "/api/v1/clients/{client_id}/gst/"
    wanted = [
        (f"{base}registrations/", "get"), (f"{base}registrations/", "post"),
        (f"{base}runs/", "get"), (f"{base}runs/", "post"), (f"{base}runs/{{id}}/", "get"),
        (f"{base}runs/{{id}}/register/", "post"), (f"{base}runs/{{id}}/portal/", "post"),
        (f"{base}runs/{{id}}/reconcile/", "post"), (f"{base}runs/{{id}}/decisions/", "post"),
        (f"{base}runs/{{id}}/export/", "get"), (f"{base}runs/{{id}}/sign-off/", "post"),
        ("/api/v1/clients/{client_id}/assistant/next-batch/", "post"),
    ]
    for path, method in wanted:
        responses = paths[path][method]["responses"]
        ok = next(v for code, v in responses.items() if code.startswith("2"))
        assert ok["content"], (path, method)
    run_body = paths[f"{base}runs/"]["post"]["requestBody"]["content"]["application/json"]["schema"]["$ref"]
    assert run_body.endswith("RunCreateRequest")


def test_a_gstin_can_be_removed_and_added_back_with_its_runs(api, client_record):
    base, run = _start(api, client_record)
    registrations = f"{base}/registrations/"
    reg_id = api.get(registrations).json()["results"][0]["id"]

    assert api.delete(f"{registrations}{reg_id}/").status_code == 204
    assert api.get(registrations).json()["count"] == 0
    # its reconciliations are hidden with it
    assert api.get(f"{base}/runs/").json() == []

    # the same GSTIN added again is the same registration, history and all
    again = api.post(registrations, {"gstin": ME}, format="json")
    assert again.status_code == 201 and again.json()["id"] == reg_id
    assert [r["id"] for r in api.get(f"{base}/runs/").json()] == [run]


def test_a_gstin_with_a_signed_off_return_cannot_be_removed(api, client_record):
    from gst.models import ReconRun, RunStatus

    base, run = _start(api, client_record)
    reg_id = api.get(f"{base}/registrations/").json()["results"][0]["id"]
    ReconRun.objects.filter(pk=run).update(status=RunStatus.SIGNED_OFF)

    refused = api.delete(f"{base}/registrations/{reg_id}/")
    assert refused.status_code == 409 and refused.json()["code"] == "gst_rule"
    assert api.get(f"{base}/registrations/").json()["count"] == 1


def test_removing_a_gstin_needs_the_permission_to_prepare_and_a_gstin_that_exists(firm, client_record, api):
    base, _ = _start(api, client_record)
    reg_id = api.get(f"{base}/registrations/").json()["results"][0]["id"]
    reader = sign_in(member(firm, Role.READ_ONLY, email="viewer2@example.com").user)
    assert reader.delete(f"{base}/registrations/{reg_id}/").status_code == 403
    assert api.get(f"{base}/registrations/").json()["count"] == 1
    assert api.delete(f"{base}/registrations/00000000-0000-4000-8000-000000000000/").status_code == 404


def test_a_removed_gstin_cannot_have_its_run_signed_off_behind_its_back(api, client_record):
    from gst.models import ReconRun

    base, run = _start(api, client_record)
    reg_id = api.get(f"{base}/registrations/").json()["results"][0]["id"]
    assert api.delete(f"{base}/registrations/{reg_id}/").status_code == 204

    refused = api.post(f"{base}/runs/{run}/sign-off/")
    assert refused.status_code == 409 and "removed" in refused.json()["detail"]
    assert ReconRun.objects.get(pk=run).status != "signed_off"



def test_a_draft_run_can_be_deleted_with_its_rows_and_its_files(api, client_record):
    from documents.models import Document
    from gst.models import Gstr2bInvoice, ReconMatch, ReconRun, RegisterInvoice

    base, run = _start(api, client_record)
    api.post(f"{base}/runs/{run}/register/", _file("r.csv", REGISTER), format="multipart")
    api.post(f"{base}/runs/{run}/portal/", _file("2b.json", PORTAL), format="multipart")
    api.post(f"{base}/runs/{run}/reconcile/")
    files = list(Document.objects.filter(client=client_record).values_list("pk", flat=True))
    assert len(files) == 2

    assert api.delete(f"{base}/runs/{run}/").status_code == 204

    assert not ReconRun.objects.filter(pk=run).exists()
    assert not RegisterInvoice.objects.filter(run_id=run).exists() and not Gstr2bInvoice.objects.filter(run_id=run).exists()
    assert not ReconMatch.objects.filter(run_id=run).exists()
    assert not Document.objects.filter(pk__in=files).exists()
    assert api.get(f"{base}/runs/{run}/").status_code == 404
    # The month can be started again afresh.
    reg_id = api.get(f"{base}/registrations/").json()["results"][0]["id"]
    assert api.post(f"{base}/runs/", {"registration": reg_id, "period": "2026-08"}, format="json").status_code == 201


def test_a_file_another_run_still_uses_stays_when_one_run_is_deleted(api, client_record):
    from documents.models import Document

    base, run = _start(api, client_record)
    reg_id = api.get(f"{base}/registrations/").json()["results"][0]["id"]
    other = api.post(f"{base}/runs/", {"registration": reg_id, "period": "2026-09"}, format="json").json()["id"]
    api.post(f"{base}/runs/{run}/register/", _file("r.csv", REGISTER), format="multipart")
    api.post(f"{base}/runs/{other}/register/", _file("r.csv", REGISTER), format="multipart")

    assert api.delete(f"{base}/runs/{run}/").status_code == 204
    assert Document.objects.filter(client=client_record).count() == 1


def test_a_run_with_a_decision_or_a_sign_off_is_kept(api, client_record):
    from gst.models import ReconRun, RunStatus

    base, run = _start(api, client_record)
    api.post(f"{base}/runs/{run}/register/", _file("r.csv", REGISTER), format="multipart")
    api.post(f"{base}/runs/{run}/portal/", _file("2b.json", PORTAL), format="multipart")
    groups = api.post(f"{base}/runs/{run}/reconcile/").json()["groups"]
    match = next(g for g in groups if g["kind"] == "missing_in_2b")["rows"][0]["id"]
    assert api.post(f"{base}/runs/{run}/decisions/", {"match": match, "kind": "defer"}, format="json").status_code == 200

    decided = api.delete(f"{base}/runs/{run}/")
    assert decided.status_code == 409 and "Decisions" in decided.json()["detail"]


    reg_id = api.get(f"{base}/registrations/").json()["results"][0]["id"]
    signed = api.post(f"{base}/runs/", {"registration": reg_id, "period": "2026-07"}, format="json").json()["id"]
    ReconRun.objects.filter(pk=signed).update(status=RunStatus.SIGNED_OFF)
    refused = api.delete(f"{base}/runs/{signed}/")
    assert refused.status_code == 409 and "signed off" in refused.json()["detail"]
    assert ReconRun.objects.filter(pk__in=[run, signed]).count() == 2


def test_deleting_a_run_needs_the_permission_to_prepare(firm, client_record, api):
    base, run = _start(api, client_record)
    reader = sign_in(member(firm, Role.READ_ONLY, email="viewer3@example.com").user)
    assert reader.delete(f"{base}/runs/{run}/").status_code == 403
    assert api.get(f"{base}/runs/{run}/").status_code == 200


def _no_gstin_run(api, client_record, portal):
    register = b"Supplier Name,GSTIN,Invoice No,Date,Taxable Value,CGST,SGST\nAcme Ltd Regular,,A-1,04-08-2026,1000,90,90\nAcme Ltd Regular,,A-2,05-08-2026,5002,450.30,450.30\n"
    base, run = _start(api, client_record)
    docs = [{"ctin": g, "trdnm": "ACME LIMITED", "inv": [{"inum": no, "dt": on, "txval": t, "cgst": t * 0.09, "sgst": t * 0.09}]} for g, no, on, t in portal]
    data = json.dumps({"data": {"gstin": ME, "rtnprd": "082026", "docdata": {"b2b": docs}}}).encode()
    assert api.post(f"{base}/runs/{run}/register/", _file("r.csv", register), format="multipart").status_code == 200
    assert api.post(f"{base}/runs/{run}/portal/", _file("2b.json", data), format="multipart").status_code == 200
    return [g["kind"] for g in api.post(f"{base}/runs/{run}/reconcile/").json()["groups"]]


def test_a_bill_with_no_gstin_takes_its_suppliers_from_that_suppliers_other_bills(api, client_record):
    other = _g("27ABCPE1234F1Z")
    # A-2 is out by Rs 2: one bill to look at, not one missing on each side. The second Acme GSTIN keeps the 2B name from settling it.
    kinds = _no_gstin_run(api, client_record, [(ACME, "A-1", "04-08-2026", 1000), (ACME, "A-2", "05-08-2026", 5000), (other, "Z-9", "06-08-2026", 70)])
    assert sorted(kinds) == ["amount_mismatch", "matched", "missing_in_books"]


def test_a_supplier_whose_other_bills_are_two_gstins_is_left_for_a_person(api, client_record):
    other = _g("27ABCPE1234F1Z")
    register_a1_is_ambiguous = [(ACME, "A-1", "04-08-2026", 1000), (other, "A-1", "04-08-2026", 1000), (ACME, "A-2", "05-08-2026", 5000)]
    assert "invalid_gstin" in _no_gstin_run(api, client_record, register_a1_is_ambiguous)
