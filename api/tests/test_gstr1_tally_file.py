"""Filing a GSTR-1 that Tally made, instead of the books' own: attached, compared with the books, then the same steps."""

from __future__ import annotations

import json

import pytest
from django.core.files.uploadedfile import SimpleUploadedFile

from api.tests.test_bills import valid_gstin
from api.tests.test_gstr1_filing import GSTIN, step, url
from api.tests.test_gstr1_sandbox import FILE, books, portal  # noqa: F401
from gst.models import GstReturnFile

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures("fixture_adapters")]
BUYER = valid_gstin("24AAACS1234A1Z")


def invoice(number="B-1", taxable=10000.0, tax=1800.0):
    item = {"num": 1, "itm_det": {"rt": 18, "txval": taxable, "iamt": tax, "csamt": 0}}
    return {"inum": number, "idt": "05-10-2025", "val": taxable + tax, "pos": "24", "rchrg": "N", "inv_typ": "R", "itms": [item]}


def tally(*invoices, **extra):
    return {"gstin": GSTIN, "fp": "102025", "version": "GST3.2", "hash": "hash", "b2b": [{"ctin": BUYER, "inv": list(invoices or [invoice()])}], **extra}


def attach(api, client, reg, body, expect=200):
    data = body if isinstance(body, bytes) else json.dumps(body).encode()
    done = api.post(url(client, reg, "source"), {"file": SimpleUploadedFile("GSTR1_Oct.json", data)}, format="multipart")
    assert done.status_code == expect, done.content
    return done.json()


def test_a_tally_file_is_sent_in_place_of_the_books_and_filed(api, client_record, books, portal):  # noqa: F811
    reg, *_ = books
    exports = [{"exp_typ": "WOPAY", "inv": [{"inum": "X-1", "idt": "09-10-2025", "val": 500, "itms": [{"txval": 500, "rt": 0, "iamt": 0}]}]}]
    nil = {"inv": [{"sply_ty": "INTRAB2C", "expt_amt": 40, "nil_amt": 0, "ngsup_amt": 0}]}
    got = attach(api, client_record, reg, tally(invoice(), invoice("B-2", 200.0, 36.0), exp=exports, nil=nil))["file"]
    assert got["filename"] == "GSTR1_Oct.json" and got["extra_tables"] == ["Exports", "Nil-rated, exempt and non-GST sales"]
    assert got["differences"] == ["Invoice B-2: in the file but not in the books."]
    step(api, client_record, reg, "upload")
    sent = next(c for c in portal.calls if c[0] == "save")[3]
    assert [i["inum"] for i in sent["b2b"][0]["inv"]] == ["B-1", "B-2"] and sent["exp"] == exports and "hash" not in sent
    checked = step(api, client_record, reg, "check")
    assert checked["differences"] == [], "compared with the file, not the books"
    portal.saved["102025"]["exp"] = []
    assert any(line.startswith("Exports: the amounts add up to 0.00") for line in step(api, client_record, reg, "check")["differences"])
    portal.saved["102025"]["exp"] = exports
    step(api, client_record, reg, "proceed")
    assert step(api, client_record, reg, "file", FILE)["status"] == "FILED"
    assert "already filed" in attach(api, client_record, reg, tally(), expect=409)["detail"]
    assert api.delete(url(client_record, reg, "source")).status_code == 409


def test_exports_left_on_the_portal_are_pointed_out(api, client_record, books, portal):  # noqa: F811
    reg, *_ = books
    attach(api, client_record, reg, tally(exp=[{"exp_typ": "WOPAY", "inv": [{"inum": "X-1", "itms": [{"txval": 500}]}]}]))
    step(api, client_record, reg, "upload")
    attach(api, client_record, reg, tally())  # the corrected file has no exports, but the portal keeps what was saved
    step(api, client_record, reg, "upload")
    assert step(api, client_record, reg, "check")["differences"] == ["Exports: on the portal but not in the Tally file. Clear the portal's copy and upload again."]
    api.delete(url(client_record, reg, "source"))
    step(api, client_record, reg, "upload")
    checked = step(api, client_record, reg, "check")  # with the books, a person may have typed them there on purpose
    assert checked["differences"] == [] and any(line.startswith("Exports: on the portal, and filed") for line in checked["notes"])


def test_changing_what_is_sent_after_the_upload_needs_a_new_upload(api, client_record, books):  # noqa: F811
    reg, *_ = books
    step(api, client_record, reg, "upload")
    assert attach(api, client_record, reg, tally(invoice("B-9")))["books_changed"] is True
    step(api, client_record, reg, "proceed", expect=409)
    back = api.delete(url(client_record, reg, "source")).json()
    assert back["file"] is None and back["books_changed"] is False


@pytest.mark.parametrize(
    ("body", "said"),
    [
        (b"PK\x03\x04", "not a GSTR-1 JSON"),
        ({"hello": 1}, "names no GSTIN"),
        ({**tally(), "gstin": valid_gstin("29AABCU9603R1Z")}, "is for GSTIN 29"),
        ({**tally(), "fp": "092025"}, "period 092025"),
        ({"gstin": GSTIN, "fp": "102025"}, "no sales in this file"),
        (tally(ecom=[1]), "could not be read"),
        ({**tally(), "b2b": [{"ctin": BUYER, "inv": "x"}]}, "could not be read"),
        (tally({**invoice(), "itms": [{"itm_det": {"txval": "lots"}}]}), "could not be read"),
        (b'{"gstin": "x", "fp": NaN}', "not a GSTR-1 JSON"),
        (b"[" * 100_000, "not a GSTR-1 JSON"),
    ],
    ids=["not json", "other json", "other gstin", "other period", "empty", "e-commerce", "bad table", "bad amount", "nan", "nested too deep"],
)
def test_a_file_that_is_not_this_return_is_refused(api, client_record, books, body, said):  # noqa: F811
    reg, *_ = books
    assert said in attach(api, client_record, reg, body, expect=409)["detail"]
    assert not GstReturnFile.objects.exists()


def test_the_books_blocking_checks_do_not_stop_a_file_and_it_is_kept_encrypted(api, client_record, books):  # noqa: F811
    from api.tests.test_bills import make_party, post_bill
    from api.tests.test_gstr1 import sale

    reg, _, sales = books
    walk_in = make_party(api, client_record, "Walk In", role="CUSTOMER", gstin="")
    assert post_bill(api, client_record, sale(walk_in, sales, "W-1", 100_00, igst=18_00)).status_code == 201  # no state, so the books block
    step(api, client_record, reg, "upload", expect=409)
    attach(api, client_record, reg, tally())
    assert BUYER.encode() not in bytes(GstReturnFile.objects.get().payload_enc)
    assert step(api, client_record, reg, "upload")["status"] == "UPLOADED"


def test_a_period_with_a_file_is_not_nil(api, client_record, books):  # noqa: F811
    reg, *_ = books
    at = url(client_record, reg).replace("2025-10", "2025-09")
    body = {**tally(), "fp": "092025"}
    done = api.post(f"{at}source/", {"file": SimpleUploadedFile("a.json", json.dumps(body).encode())}, format="multipart").json()
    assert done["nil_possible"] is False and done["file"]["books_empty"] is True and done["file"]["differences"] == []
    assert "not a nil return" in api.post(f"{at}nil/").json()["detail"]


