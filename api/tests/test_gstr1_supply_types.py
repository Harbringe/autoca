"""What kind of supply a sale is: said by a person, put in the right table of the GSTR-1 and the right row of the GSTR-3B."""

from __future__ import annotations

import pytest

from api.tests.test_bills import base, make_ledger, make_party, post_bill, valid_gstin
from api.tests.test_gstr1 import gstr1, sale
from api.tests.test_gstr1_by_gstin import register
from ledger.models import MasterChange

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures("fixture_adapters")]

OPERATOR = valid_gstin("29AABCF8078M1C")


@pytest.fixture
def books(api, client_record):
    register(api, client_record, valid_gstin("27AABCU9603R1Z"))
    registered = make_party(api, client_record, "Mehta Stores", role="CUSTOMER", gstin=valid_gstin("24AAACS1234A1Z"))
    abroad = make_party(api, client_record, "Walk In", role="CUSTOMER", gstin="")
    return registered, abroad, make_ledger(api, client_record, "Sales", "SALES")


def at(client):
    return f"{base(client)}/reports/gstr1/supply-types/"


def rows(api, client, show="untold", q=""):
    return api.get(at(client), {"month": "2025-10", "show": show, "q": q}).json()


def say(api, client, number, expect=204, **what):
    bill = next(r["bill"] for r in rows(api, client, "all")["rows"] if r["number"] == number)
    done = api.put(at(client), {"bills": [bill], **what}, format="json")
    assert done.status_code == expect, done.content
    return done.json() if done.content else None


def file(api, client):
    return api.get(f"{base(client)}/reports/gstr1/file/", {"month": "2025-10"}).json()["json"]


def three_b(api, client):
    return api.get(f"{base(client)}/reports/gstr3b/", {"month": "2025-10"}).json()


def test_exports_go_to_table_6a_and_the_zero_rated_row(api, client_record, books):
    _, abroad, sales = books
    post_bill(api, client_record, sale(abroad, sales, "E-1", 10_000_00, igst=1_800_00))
    post_bill(api, client_record, sale(abroad, sales, "E-2", 5_000_00))
    assert [r["number"] for r in rows(api, client_record)["rows"]] == ["E-2"]
    say(api, client_record, "E-1", supply_type="EXPORT_PAID", shipping_bill_no="1234567", shipping_bill_date="2025-10-07", port_code="innsa1")
    say(api, client_record, "E-2", supply_type="EXPORT_UNPAID")

    body = gstr1(api, client_record)
    assert [r["number"] for r in body["exports"]["rows"]] == ["E-1", "E-2"] and body["untold"] == 0
    assert body["needs_place_of_supply"] == [] and body["checks"]["blocking"] == [] and body["agrees_with_3b"]
    assert file(api, client_record)["exp"] == [
        {"exp_typ": "WPAY", "inv": [{
            "inum": "E-1", "idt": "05-10-2025", "val": 11800.0, "sbpcode": "INNSA1", "sbnum": "1234567", "sbdt": "07-10-2025",
            "itms": [{"txval": 10000.0, "rt": 18.0, "iamt": 1800.0, "csamt": 0.0}],
        }]},
        {"exp_typ": "WOPAY", "inv": [{"inum": "E-2", "idt": "05-10-2025", "val": 5000.0, "itms": [{"txval": 5000.0, "rt": 0.0, "iamt": 0.0, "csamt": 0.0}]}]},
    ]
    after = three_b(api, client_record)
    assert after["outward_taxable"]["taxable_paise"] == 0 and after["zero_rated_paise"] == 15_000_00
    assert after["zero_rated_tax"]["igst_paise"] == 1_800_00 == after["liability"]["igst_paise"]  # still owed
    assert after["untaxed_unexplained_paise"] == 0


def test_sez_deemed_export_and_reverse_charge_are_marked_on_the_b2b_invoice(api, client_record, books):
    registered, _, sales = books
    for ref, tax in (("S-1", 1_800_00), ("S-2", 0), ("D-1", 1_800_00), ("R-1", 0)):
        post_bill(api, client_record, sale(registered, sales, ref, 10_000_00, igst=tax))
    say(api, client_record, "S-1", supply_type="SEZ_PAID")
    say(api, client_record, "S-2", supply_type="SEZ_UNPAID")
    say(api, client_record, "D-1", supply_type="DEEMED_EXPORT")
    say(api, client_record, "R-1", supply_type="REVERSE_CHARGE", buyer_rate="5")
    found = {i["inum"]: i for i in file(api, client_record)["b2b"][0]["inv"]}
    assert {n: (i["inv_typ"], i["rchrg"]) for n, i in found.items()} == {"S-1": ("SEWP", "N"), "S-2": ("SEWOP", "N"), "D-1": ("DE", "N"), "R-1": ("R", "Y")}
    assert found["R-1"]["itms"][0]["itm_det"] == {"rt": 5.0, "txval": 10000.0, "iamt": 500.0, "camt": 0.0, "samt": 0.0, "csamt": 0.0}
    after = three_b(api, client_record)
    assert after["zero_rated_paise"] == 20_000_00 and after["outward_taxable"]["taxable_paise"] == 10_000_00
    assert after["buyer_pays_paise"] == 10_000_00 and after["liability"]["igst_paise"] == 3_600_00  # none of it the buyer's
    assert gstr1(api, client_record)["agrees_with_3b"]


def test_nil_exempt_and_non_gst_sales_fill_table_8_by_buyer_and_state(api, client_record, books):
    registered, walk_in, sales = books
    for party, ref, kind in ((registered, "N-1", "SALES"), (walk_in, "N-2", "SALES"), (walk_in, "N-3", "SALES"), (walk_in, "NC-1", "CREDIT_NOTE")):
        post_bill(api, client_record, sale(party, sales, ref, 1_000_00, kind=kind))
    say(api, client_record, "N-1", supply_type="EXEMPT")
    say(api, client_record, "N-2", supply_type="NIL_RATED")
    say(api, client_record, "N-3", supply_type="NON_GST")
    assert "no table yet" in " ".join(gstr1(api, client_record)["checks"]["warnings"])  # the credit note
    say(api, client_record, "NC-1", supply_type="NIL_RATED")
    assert file(api, client_record)["nil"]["inv"] == [
        {"sply_ty": "INTRB2B", "nil_amt": 0.0, "expt_amt": 1000.0, "ngsup_amt": 0.0}, {"sply_ty": "INTRAB2C", "nil_amt": 0.0, "expt_amt": 0.0, "ngsup_amt": 1000.0},
    ]
    after = three_b(api, client_record)
    assert (after["exempt_nil_paise"], after["non_gst_outward_paise"], after["untaxed_sales_paise"]) == (1_000_00, 1_000_00, 0)


def test_a_debit_note_to_a_customer_is_booked_as_a_sale_and_reported_as_a_note(api, client_record, books):
    registered, abroad, sales = books
    post_bill(api, client_record, sale(registered, sales, "DN-1", 1_000_00, igst=180_00))
    post_bill(api, client_record, sale(abroad, sales, "DN-2", 2_000_00, igst=360_00))
    say(api, client_record, "DN-1", is_debit_note=True)
    say(api, client_record, "DN-2", is_debit_note=True, supply_type="EXPORT_PAID")
    sent = file(api, client_record)
    assert "b2b" not in sent and (sent["cdnr"][0]["nt"][0]["ntty"], sent["cdnr"][0]["nt"][0]["itms"][0]["itm_det"]["txval"]) == ("D", 1000.0)
    assert (sent["cdnur"][0]["ntty"], sent["cdnur"][0]["typ"], "pos" in sent["cdnur"][0]) == ("D", "EXPWP", False)
    assert [d["doc_num"] for d in sent["doc_issue"]["doc_det"]] == [4]
    body = gstr1(api, client_record)
    assert body["credit_notes_registered"]["rows"][0]["taxable_paise"] == 1_000_00 and body["agrees_with_3b"]  # it adds


def test_e_commerce_sales_fill_tables_14_and_15(api, client_record, books):
    registered, walk_in, sales = books
    post_bill(api, client_record, sale(walk_in, sales, "T-1", 1_000_00, cgst=90_00, sgst=90_00))
    post_bill(api, client_record, sale(walk_in, sales, "T-2", 200_00, kind="CREDIT_NOTE", cgst=18_00, sgst=18_00))
    post_bill(api, client_record, sale(walk_in, sales, "P-1", 3_000_00))
    post_bill(api, client_record, sale(registered, sales, "O-1", 4_000_00, igst=200_00))
    post_bill(api, client_record, sale(walk_in, sales, "O-2", 5_000_00, cgst=125_00, sgst=125_00))
    for ref in ("T-1", "T-2"):
        say(api, client_record, ref, ecommerce="TCS", ecommerce_gstin=OPERATOR)
    say(api, client_record, "P-1", ecommerce="OPERATOR_PAYS", ecommerce_gstin=OPERATOR.lower())
    say(api, client_record, "O-1", ecommerce="AS_OPERATOR", ecommerce_gstin=valid_gstin("27AAACS1234A1Z"))
    say(api, client_record, "O-2", ecommerce="AS_OPERATOR")
    sent = file(api, client_record)
    assert sent["supeco"]["clttx"] == [{"etin": OPERATOR, "suppval": 800.0, "igst": 0.0, "cgst": 72.0, "sgst": 72.0, "cess": 0.0, "flag": "N"}]
    assert sent["supeco"]["paytx"][0]["suppval"] == 3000.0
    assert sent["b2cs"][0]["txval"] == 800.0  # a TCS sale is reported as usual too
    assert sent["ecom"]["b2b"][0]["inv"][0]["inum"] == "O-1" and sent["ecom"]["urp2c"][0]["txval"] == 5000.0 and "b2b" not in sent
    after = three_b(api, client_record)
    assert after["by_operator_paise"] == 3_000_00 and after["as_operator"]["taxable_paise"] == 9_000_00
    assert after["liability"]["igst_paise"] == 0 and after["paid_in_cash"]["igst_paise"] == 200_00  # never from credit


@pytest.mark.parametrize(
    ("ref", "what", "words"),
    [
        ("B-1", {"supply_type": "EXPORT_PAID"}, "Indian GSTIN"), ("B-1", {"supply_type": "NIL_RATED"}, "GST is charged"),
        ("B-1", {"supply_type": "SEZ_UNPAID"}, "GST is charged"), ("C-1", {"supply_type": "SEZ_PAID"}, "needs the buyer's GSTIN"),
        ("Z-1", {"supply_type": "REVERSE_CHARGE"}, "rate the buyer pays"), ("Z-1", {"supply_type": "DEEMED_EXPORT"}, "this bill has none"),
        ("B-1", {"ecommerce": "TCS"}, "operator's GSTIN"), ("B-1", {"ecommerce": "TCS", "ecommerce_gstin": "29AABCF8078M1XX"}, "not valid"),
        ("CN-1", {"is_debit_note": True}, "is a credit note"),
    ],
)
def test_what_the_bill_contradicts_is_refused_and_nothing_is_saved(api, client_record, books, ref, what, words):
    registered, walk_in, sales = books
    post_bill(api, client_record, sale(registered, sales, "B-1", 10_000_00, igst=1_800_00))
    post_bill(api, client_record, sale(registered, sales, "Z-1", 10_000_00))
    post_bill(api, client_record, sale(walk_in, sales, "C-1", 1_000_00, cgst=90_00, sgst=90_00))
    post_bill(api, client_record, sale(registered, sales, "CN-1", 1_000_00, kind="CREDIT_NOTE", igst=180_00))
    assert words in str(say(api, client_record, ref, expect=400, **what))
    assert rows(api, client_record, "special")["total"] == 0


def test_many_at_once_are_audited_and_changing_one_thing_leaves_the_rest(api, client_record, books):
    _, walk_in, sales = books
    for n in (1, 2):
        post_bill(api, client_record, sale(walk_in, sales, f"N-{n}", 1_000_00))
    bills = [r["bill"] for r in rows(api, client_record)["rows"]]
    assert api.put(at(client_record), {"bills": bills, "supply_type": "NIL_RATED"}, format="json").status_code == 204
    assert rows(api, client_record)["total"] == 0 and rows(api, client_record, "special", q="n-2")["total"] == 1
    say(api, client_record, "N-1", ecommerce="TCS", ecommerce_gstin=OPERATOR)
    assert {r["number"]: (r["supply_type"], r["ecommerce"]) for r in rows(api, client_record, "special")["rows"]} == {"N-1": ("NIL_RATED", "TCS"), "N-2": ("NIL_RATED", "")}
    assert MasterChange.objects.filter(client=client_record, label="Supply type of N-1").count() == 2
    assert api.put(at(client_record), {"bills": bills}, format="json").status_code == 400
