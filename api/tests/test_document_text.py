"""A stored file that is words rather than pages (JSON, CSV, XML, text) is shown as text in the viewer."""

from __future__ import annotations

import pytest

from api.tests.conftest import member, sign_in
from api.tests.test_gst_api import PORTAL, REGISTER, _file, _start
from core.models import Role
from core.provisioning import create_firm
from documents.preview import as_text, text_kind

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures("fixture_adapters")]


def _stored_files(api, client_record):
    from documents.models import Document

    base, run = _start(api, client_record)
    api.post(f"{base}/runs/{run}/register/", _file("purchases.csv", REGISTER), format="multipart")
    api.post(f"{base}/runs/{run}/portal/", _file("2b.json", PORTAL), format="multipart")
    return {d.original_filename: str(d.pk) for d in Document.objects.filter(client=client_record)}


def test_json_and_csv_files_come_back_as_their_text(api, client_record):
    files = _stored_files(api, client_record)

    csv_ = api.get(f"/api/v1/documents/{files['purchases.csv']}/text/")
    json_ = api.get(f"/api/v1/documents/{files['2b.json']}/text/")

    assert csv_.status_code == 200 and csv_.json()["kind"] == "csv" and csv_.json()["text"] == REGISTER.decode()
    assert json_.json()["kind"] == "json" and json_.json()["text"] == PORTAL.decode() and json_.json()["truncated"] is False


def test_another_firm_cannot_read_the_text(api, client_record):
    intruder = sign_in(member(create_firm("Other Firm"), Role.SENIOR_CA, email="x@other.example").user)
    files = _stored_files(api, client_record)
    assert intruder.get(f"/api/v1/documents/{files['2b.json']}/text/").status_code == 404


def test_tally_utf16_xml_and_windows_text_decode_and_binary_is_refused():
    assert as_text("<ENVELOPE>₹</ENVELOPE>".encode("utf-16")) == "<ENVELOPE>₹</ENVELOPE>"
    assert as_text("<ENVELOPE/>".encode("utf-16-le")) == "<ENVELOPE/>"
    assert as_text("Café".encode("cp1252")) == "Café"
    assert as_text(b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR") is None
    assert as_text(b"PK\x03\x04\x14\x00\x06\x00") is None
    assert [text_kind(n) for n in ("a.JSON", "b.csv", "c.xml", "d.txt", "e.bin")] == ["json", "csv", "xml", "text", "text"]
