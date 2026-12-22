"""The GSTR-3B (save, compare, pay, file, nil) and the GSTR-9, through the real Sandbox adapter against the stand-in portal."""

from __future__ import annotations

import datetime

import pytest
from django.utils import timezone

from api.tests.conftest import member, sign_in
from api.tests.test_bills import base, make_ledger, make_party, post_bill, valid_gstin, voucher
from api.tests.test_gstr1 import sale
from api.tests.test_gstr1_by_gstin import register
from api.tests.test_gstr1_filing import GSTIN, PAN, connect
from api.tests.test_gstr1_sandbox import portal  # noqa: F401 -- the fixture
from core.models import Role
from gst.models import GstPortalReturn, GstRegistration

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures("fixture_adapters")]
FILE = {"pan": PAN, "otp": "123456", "gstin": GSTIN}
OCT = "102025"


@pytest.fixture
def books(api, client_record, portal, settings):  # noqa: F811
    """A registered buyer's IGST sale of 10,000 (tax 1,800) and a purchase with 300 CGST and 300 SGST; the GSTR-1 is filed."""
    settings.GST_3B_FILING_ENABLED = True
    reg = register(api, client_record, GSTIN)
    buyer = make_party(api, client_record, "Mehta Stores", role="CUSTOMER", gstin=valid_gstin("24AAACS1234A1Z"))
    sales = make_ledger(api, client_record, "Sales", "SALES")
    vendor, purchases = make_party(api, client_record), make_ledger(api, client_record)
    assert post_bill(api, client_record, sale(buyer, sales, "B-1", 10_000_00, igst=1_800_00)).status_code == 201
    bought = voucher(vendor, purchases, reference="P-1", cgst_paise=300_00, sgst_paise=300_00, heads=[{"ledger": purchases["id"], "amount_paise": 5_000_00}], bill_date="2025-10-06")
    assert post_bill(api, client_record, bought).status_code == 201
    connect(api, client_record, reg)
    portal.filed[OCT] = {"arn": "AA1", "ret_prd": OCT, "dof": "11-11-2025", "rtntype": "GSTR1", "status": "Filed", "valid": "Y"}
    return reg, buyer, sales, vendor, purchases


def do(api, client, reg, step="", body=None, *, form="gstr3b", period="2025-10", expect=200, put=False):
    at = f"{base(client)}/gst/registrations/{reg['id']}/returns/{form}/{period}/{step + '/' if step else ''}"
    done = api.put(at, body, format="json") if put else api.post(at, body or {}, format="json") if step else api.get(at)
    assert done.status_code == expect, done.content
    return done.json() if done.content else None


def rows(state):
    return {r["key"]: r["values"] for r in state["rows"]}


def test_the_whole_3b_is_saved_compared_paid_as_approved_and_filed(api, client_record, books, portal):  # noqa: F811
    reg = books[0]
    start = do(api, client_record, reg)
    assert start["problems"] == [] and start["status"] == "" and start["enabled"] and not start["nil_possible"]
    assert rows(start)["3.1a"] == {"txval": 10_000_00, "iamt": 1_800_00, "camt": 0, "samt": 0, "csamt": 0} and rows(start)["net"]["camt"] == 300_00
    portal.waits = 1
    assert do(api, client_record, reg, "save")["status"] == "SAVED"
    assert do(api, client_record, reg, "check")["portal_state"] == "pending"
    portal.credit["igst"], portal.cash["igst"]["tx"] = 200.75, 999
    seen = do(api, client_record, reg, "check")
    plan = seen["to_pay"]
    assert seen["differences"] == [] and seen["warnings"] == []
    # 200 of IGST credit (a part rupee is not used), then this return's own 300 CGST and 300 SGST; 1,000 is left for cash, and only 999 is there.
    assert {(c["head"], c["from"]): c["paise"] for c in plan["credit"]} == {("igst", "igst"): 200_00, ("igst", "cgst"): 300_00, ("igst", "sgst"): 300_00}
    assert plan["cash"] == [{"reverse_charge": False, "head": "igst", "kind": "tax", "paise": 1_000_00}]
    assert plan["short"] == [{"head": "igst", "kind": "tax", "short_paise": 1_00}] and plan["rule_86b_may_apply"] is False
    assert "Deposit a challan" in do(api, client_record, reg, "pay", {"approve": plan["approve"]}, expect=409)["detail"]
    assert "Pay the tax" in do(api, client_record, reg, "evc", {"pan": PAN}, expect=409)["detail"]

    portal.cash["igst"]["tx"] = 1_500
    assert "approve the new split" in do(api, client_record, reg, "pay", {"approve": "0" * 64}, expect=409)["detail"]
    paid = do(api, client_record, reg, "pay", {"approve": plan["approve"]})
    assert paid["status"] == "PAID" and paid["payment"]["cash"][0]["paise"] == 1_000_00 and portal.cash["igst"]["tx"] == 500
    assert "already paid" in do(api, client_record, reg, "pay", {"approve": plan["approve"]}, expect=409)["detail"]
    assert "lets nothing" in do(api, client_record, reg, "save", expect=409)["detail"]

    do(api, client_record, reg, "evc", {"pan": PAN}, expect=204)
    assert "Type it again" in do(api, client_record, reg, "file", {**FILE, "gstin": "27AAACS1234A1Z5"}, expect=409)["detail"]
    filed = do(api, client_record, reg, "file", FILE)
    assert filed["status"] == "FILED" and filed["ack_num"].startswith("AB27")
    assert "already filed" in do(api, client_record, reg, "file", FILE, expect=409)["detail"]
    assert [c[0] for c in portal.calls].count("offset") == 1


def test_a_payment_whose_answer_is_lost_is_found_paid_and_never_sent_again(api, client_record, books, portal):  # noqa: F811
    reg = books[0]
    portal.cash["igst"]["tx"] = 5_000
    do(api, client_record, reg, "save")
    approve = do(api, client_record, reg, "check")["to_pay"]["approve"]
    portal.fail["offset"] = "lost"
    assert do(api, client_record, reg, "pay", {"approve": approve})["status"] == "PAID"
    portal.fail["file_3b"] = "lost"
    assert do(api, client_record, reg, "file", FILE)["status"] == "FILED"
    assert [c[0] for c in portal.calls].count("offset") == 1 and [c[0] for c in portal.calls].count("file_3b") == 1


def test_a_changed_book_or_portal_stops_the_payment(api, client_record, books, portal):  # noqa: F811
    reg, buyer, sales, *_ = books
    portal.cash["igst"]["tx"] = 5_000
    do(api, client_record, reg, "save")
    approve = do(api, client_record, reg, "check")["to_pay"]["approve"]
    portal.saved_3b[OCT]["itc_elg"]["itc_avl"][4]["camt"] = 100
    seen = do(api, client_record, reg, "check")
    assert seen["differences"] == ["4(A)(5), CGST: 100.00 on the portal, 300.00 here."] and seen["to_pay"] is None
    assert "same figures" in do(api, client_record, reg, "pay", {"approve": approve}, expect=409)["detail"]
    assert post_bill(api, client_record, sale(buyer, sales, "B-2", 1_000_00, igst=180_00)).status_code == 201
    assert "Save again" in do(api, client_record, reg, "pay", {"approve": approve}, expect=409)["detail"]
    assert do(api, client_record, reg)["books_changed"] is True


def test_reverse_charge_and_interest_are_paid_in_cash_and_rule_86b_keeps_a_hundredth_for_cash(api, client_record, books, portal):  # noqa: F811
    reg, _, _, vendor, purchases = books
    rcm = voucher(vendor, purchases, reference="P-2", cgst_paise=90_00, sgst_paise=90_00, rcm=True, heads=[{"ledger": purchases["id"], "amount_paise": 1_000_00}], bill_date="2025-10-07")
    assert post_bill(api, client_record, rcm).status_code == 201
    entered = api.put(f"{base(client_record)}/reports/gstr3b/?month=2025-10", {"interest_igst_paise": 25_00}, format="json")
    assert entered.status_code == 200, entered.content
    portal.credit["igst"] = 9_000
    portal.cash = {h: {"tx": 500, "intr": 100, "fee": 0, "pen": 0, "oth": 0} for h in portal.cash}
    do(api, client_record, reg, "save")
    plan = do(api, client_record, reg, "check")["to_pay"]
    cash = {(c["reverse_charge"], c["head"], c["kind"]): c["paise"] for c in plan["cash"]}
    assert cash == {(False, "igst", "interest"): 25_00, (True, "cgst", "tax"): 90_00, (True, "sgst", "tax"): 90_00} and plan["short"] == []
    strict = do(api, client_record, reg, "check", {"rule_86b": True})["to_pay"]
    assert {(c["reverse_charge"], c["head"], c["kind"]): c["paise"] for c in strict["cash"]} == {**cash, (False, "igst", "tax"): 18_00}
    assert "approve the new split" in do(api, client_record, reg, "pay", {"approve": strict["approve"]}, expect=409)["detail"]
    assert do(api, client_record, reg, "pay", {"approve": strict["approve"], "rule_86b": True})["status"] == "PAID"


def test_what_a_person_types_divides_the_figures_and_never_changes_their_total(api, client_record, books, portal):  # noqa: F811
    reg = books[0]
    typed = {"isd": {"camt": 50_00}, "comp:24": {"txval": 1_000_00, "iamt": 180_00}, "ineligible": {"iamt": 7_00}, "nongst": {"intra": 400_00}}
    state = do(api, client_record, reg, body={"rows": typed}, put=True)
    assert rows(state)["oth"]["camt"] == 250_00 and rows(state)["net"]["camt"] == 300_00 and state["problems"] == []
    do(api, client_record, reg, "save")
    sent = portal.saved_3b[OCT]
    assert sent["inter_sup"]["comp_details"] == [{"pos": "24", "txval": 1000.0, "iamt": 180.0}] and sent["itc_elg"]["itc_avl"][3]["camt"] == 50.0
    assert sent["itc_elg"]["itc_inelg"][1]["iamt"] == 7.0 and sent["inward_sup"]["isup_details"][1]["intra"] == 400.0
    assert do(api, client_record, reg, "check")["differences"] == []

    wrong = do(api, client_record, reg, body={"rows": {"isd": {"camt": 301_00}}}, put=True)
    assert "more than all other credit" in wrong["problems"][0]
    assert "distributor" in do(api, client_record, reg, "save", expect=409)["detail"]
    for bad in ({"3.1a": {"txval": 1}}, {"comp:98": {"txval": 1}}, {"isd": {"txval": 1}}):
        do(api, client_record, reg, body={"rows": bad}, put=True, expect=409)
    do(api, client_record, reg, body={"rows": {"isd": {"camt": -1}}}, put=True, expect=400)


def test_no_3b_before_the_gstr1_and_the_portals_own_view_is_told(api, client_record, books, portal):  # noqa: F811
    reg = books[0]
    del portal.filed[OCT]
    assert "File the GSTR-1" in do(api, client_record, reg, "save", expect=409)["detail"]
    portal.filed[OCT] = {"arn": "AA1", "ret_prd": OCT, "rtntype": "GSTR1", "status": "Filed", "valid": "Y"}
    do(api, client_record, reg, "save")
    portal.not_valid = {"error_message": "Significantly different.", "elgitc": {"itc4a5": {"error_fields": ["camt"]}}}
    assert do(api, client_record, reg, "check")["warnings"] == ["Significantly different. 4(A)(5)"]


def test_a_nil_3b_is_filed_without_saving_or_paying(api, client_record, books, portal):  # noqa: F811
    reg = books[0]
    assert "not a nil return" in do(api, client_record, reg, "nil", expect=409)["detail"]
    portal.filed["112025"] = {"arn": "AA2", "ret_prd": "112025", "rtntype": "GSTR1", "status": "Filed", "valid": "Y"}
    assert do(api, client_record, reg, period="2025-11")["nil_possible"] is True
    assert do(api, client_record, reg, "nil", period="2025-11")["is_nil"] is True
    do(api, client_record, reg, "evc", {"pan": PAN}, period="2025-11", expect=204)
    assert do(api, client_record, reg, "file", FILE, period="2025-11")["status"] == "FILED"
    assert portal.calls[-1][0] == "file_3b" and portal.calls[-1][3] == {"gstin": GSTIN, "ret_period": "112025", "isnil": "Y"}
    assert not {"save_3b", "offset"} & {c[0] for c in portal.calls}


def test_a_3b_filed_on_the_portal_is_found_and_not_saved_again(api, client_record, books, portal):  # noqa: F811
    portal.three_b[OCT] = {}
    assert do(api, client_record, books[0], "save")["status"] == "FILED"
    assert "save_3b" not in {c[0] for c in portal.calls}


def test_a_quarterly_filers_3b_adds_up_the_three_months(api, client_record, books, portal):  # noqa: F811
    reg, buyer, sales, *_ = books
    assert api.patch(f"{base(client_record)}/gst/registrations/{reg['id']}/", {"filing_frequency": "quarterly"}, format="json").status_code == 200
    portal.preference = "Q"
    assert post_bill(api, client_record, {**sale(buyer, sales, "B-9", 2_000_00, igst=360_00), "bill_date": "2025-12-05"}).status_code == 201
    assert rows(do(api, client_record, reg, period="2025-12"))["3.1a"]["iamt"] == 2_160_00
    assert "December 2025" in do(api, client_record, reg, "save", expect=409)["detail"]


def test_paying_and_filing_are_the_seniors_and_each_form_has_its_own_switch(api, client_record, books, firm, settings, portal):  # noqa: F811
    reg = books[0]
    do(api, client_record, reg, "save")
    junior = sign_in(member(firm, Role.STAFF).user)
    for step, body in (("pay", {"approve": "0" * 64}), ("evc", {"pan": PAN}), ("file", FILE)):
        assert do(junior, client_record, reg, step, body, expect=403)
    settings.GST_3B_FILING_ENABLED = False
    assert settings.GST_FILING_ENABLED and "not switched on" in do(api, client_record, reg, "save", expect=409)["detail"]
    do(api, client_record, reg, "save", form="gstr9", period="2024-25", expect=409)
    do(api, client_record, reg, form="gstr7", expect=404)
    do(api, client_record, reg, "proceed", expect=404)


# -- a month below nothing, and which periods the tax belongs to


def _filed_gstr1(portal, at):  # noqa: F811
    portal.filed[at] = {"arn": "AA2", "ret_prd": at, "dof": "11-11-2025", "rtntype": "GSTR1", "status": "Filed", "valid": "Y"}


def _returned(api, client_record, books, portal, month="2025-11", taxable=4_000_00, igst=720_00):  # noqa: F811
    """A month with nothing but goods returned."""
    _, buyer, sales, *_ = books
    note = {**sale(buyer, sales, f"CN-{month}", taxable, igst=igst, kind="CREDIT_NOTE"), "bill_date": f"{month}-05"}
    assert post_bill(api, client_record, note).status_code == 201
    _filed_gstr1(portal, f"{month[5:]}{month[:4]}")


def test_a_month_below_nothing_is_carried_and_then_met_the_same_tax_next_month(api, client_record, books, portal):  # noqa: F811
    reg, buyer, sales, *_ = books
    _returned(api, client_record, books, portal)
    nov = {"period": "2025-11"}
    do(api, client_record, reg, "save", **nov)
    assert portal.saved_3b["112025"]["sup_details"]["osup_det"]["iamt"] == -720.0
    seen = do(api, client_record, reg, "check", **nov)
    plan = seen["to_pay"]
    assert plan["carried"] == [{"reverse_charge": False, "head": "igst", "kind": "tax", "paise": 720_00}]
    assert plan["cash"] == plan["credit"] == plan["due"] == plan["short"] == [] and not seen["nothing_to_pay"]
    assert do(api, client_record, reg, "pay", {"approve": plan["approve"]}, **nov)["status"] == "PAID" and portal.below["igst"] == 720
    do(api, client_record, reg, "evc", {"pan": PAN}, expect=204, **nov)
    assert do(api, client_record, reg, "file", FILE, **nov)["status"] == "FILED"

    # December's IGST of 900 is met 720 from November's balance; the 180 left is cash.
    assert post_bill(api, client_record, {**sale(buyer, sales, "B-12", 5_000_00, igst=900_00), "bill_date": "2025-12-05"}).status_code == 201
    _filed_gstr1(portal, "122025")
    portal.cash["igst"]["tx"] = 180
    dec = {"period": "2025-12"}
    do(api, client_record, reg, "save", **dec)
    plan = do(api, client_record, reg, "check", **dec)["to_pay"]
    assert plan["from_earlier"] == [{"reverse_charge": False, "head": "igst", "kind": "tax", "paise": 720_00}] and plan["cash"][0]["paise"] == 180_00
    assert do(api, client_record, reg, "pay", {"approve": plan["approve"]}, **dec)["status"] == "PAID"
    assert portal.below["igst"] == 0 and portal.cash["igst"]["tx"] == 0


def test_earlier_balance_told_before_it_is_taken_off_is_taken_off_and_a_table_that_does_not_add_up_is_not_paid(api, client_record, books, portal):  # noqa: F811
    from gst.return_3b import NORMAL, _due
    from gst.services import GstError

    def held(payable, off, net):
        return {"tx_pmt": {name: [{"trans_typ": NORMAL, "igst": {"tx": v}}] for name, v in (("tx_py", payable), ("adjnegliab", off), ("net_tax_pay", net))}}

    for net in (1000, 700):
        due, earlier = _due(held(1000, 300, net))
        assert due[NORMAL]["igst"]["tx"] == 700_00 and earlier[NORMAL]["igst"] == 300_00
    with pytest.raises(GstError, match="does not add up"):
        _due(held(1000, 300, 900))


def test_the_books_carry_a_month_below_nothing_head_by_head(api, client_record, books, portal):  # noqa: F811
    _, buyer, sales, *_ = books
    _returned(api, client_record, books, portal)

    def month(m):
        return api.get(f"{base(client_record)}/reports/gstr3b/", {"month": m}).json()

    assert month("2025-11")["negative_carried"]["igst_paise"] == 720_00 and month("2025-11")["liability"]["igst_paise"] == 0
    assert post_bill(api, client_record, {**sale(buyer, sales, "B-12", 5_000_00, igst=900_00), "bill_date": "2025-12-05"}).status_code == 201
    dec = month("2025-12")
    assert dec["liability"]["igst_paise"] == 180_00 and dec["negative_used"]["igst_paise"] == 720_00 and dec["negative_carried"]["igst_paise"] == 0


def test_from_february_2026_the_tax_is_broken_up_by_period_before_filing(api, client_record, books, portal):  # noqa: F811
    reg, buyer, sales, *_ = books
    assert post_bill(api, client_record, {**sale(buyer, sales, "F-1", 1_000_00, igst=180_00), "bill_date": "2026-02-05"}).status_code == 201
    _filed_gstr1(portal, "022026")
    portal.cash["igst"]["tx"] = 5_000
    feb = {"period": "2026-02"}
    do(api, client_record, reg, "save", **feb)
    assert "after the tax is paid" in do(api, client_record, reg, "breakup", {"rows": [{"month": "2026-02", "igst": 180_00}]}, expect=409, **feb)["detail"]
    approve = do(api, client_record, reg, "check", **feb)["to_pay"]["approve"]
    assert do(api, client_record, reg, "pay", {"approve": approve}, **feb)["breakup_needed"] is True
    assert "which periods" in do(api, client_record, reg, "evc", {"pan": PAN}, expect=409, **feb)["detail"]
    shown = do(api, client_record, reg, "check", **feb)["breakup"]
    assert shown == {"confirmed_at": None, "from_portal": False, "rows": [{"month": "2026-02", "igst": 180_00, "cgst": 0, "sgst": 0, "cess": 0}]}
    for wrong, said in (([{"month": "2026-02", "igst": 100_00}], "the periods come to 100.00"), ([{"month": "2026-03", "igst": 180_00}], "none after")):
        assert said in do(api, client_record, reg, "breakup", {"rows": wrong}, expect=409, **feb)["detail"]
    split = [{"month": "2026-01", "igst": 80_00}, {"month": "2026-02", "igst": 100_00}]
    done = do(api, client_record, reg, "breakup", {"rows": split}, **feb)
    assert done["breakup_needed"] is False and done["breakup"]["confirmed_at"]
    assert portal.breakups["022026"][0] == {"ret_period": "012026", "liability": {"iamt": 80.0, "camt": 0, "samt": 0, "csamt": 0}}
    assert do(api, client_record, reg, "file", FILE, **feb)["status"] == "FILED"


# -- GSTR-9


AUTO = {
    "table4": {"chksum": "x", "b2b": {"txval": 10000, "iamt": 1800, "camt": 0, "samt": 0, "csamt": 0}},
    "table6": {"itc_3b": {"iamt": 0, "camt": 390, "samt": 390, "csamt": 0}},
    "table8": {"itc_2b": {"iamt": 0, "camt": 400, "samt": 400, "csamt": 0}},
    "table9": {"iamt": {"txpyble": 1800, "txpaid_cash": 1000, "tax_paid_itc_iamt": 200}},
}


@pytest.fixture
def year(api, client_record, books, portal, settings):  # noqa: F811
    """2024-25: a purchase and one under reverse charge in May 2024; all twelve months filed."""
    settings.GST_9_FILING_ENABLED = True
    reg, _, _, vendor, purchases = books
    for number, rcm, tax, value in (("Q-1", False, 300_00, 5_000_00), ("Q-2", True, 90_00, 1_000_00)):
        body = voucher(vendor, purchases, reference=number, cgst_paise=tax, sgst_paise=tax, rcm=rcm, heads=[{"ledger": purchases["id"], "amount_paise": value}], bill_date="2024-05-06")
        assert post_bill(api, client_record, body).status_code == 201
    for n in range(12):
        period = f"{(n + 3) % 12 + 1:02d}{2024 + (n > 8)}"
        portal.filed[period], portal.three_b[period] = {"arn": "AA", "ret_prd": period, "rtntype": "GSTR1", "status": "Filed", "valid": "Y"}, {}
    sold = {"hsn_sc": "5208", "rt": 18, "uqc": "MTR", "qty": 5, "txval": 5000, "iamt": 900, "csamt": 0}
    portal.nine["2024-25"] = {"auto": AUTO, "hsn": [sold, sold]}
    return reg


def nine(api, client, reg, step="", body=None, **kw):
    return do(api, client, reg, step, body, form="gstr9", period="2024-25", **kw)


def test_the_annual_return_is_made_from_the_portal_and_the_books_completed_and_filed(api, client_record, year, portal):  # noqa: F811
    reg = year
    assert "Bring the portal's figures" in nine(api, client_record, reg, "save", expect=409)["detail"]
    got = nine(api, client_record, reg, "fetch")
    r = rows(got)
    assert got["problems"] == [] and r["table4.b2b"]["iamt"] == 1_800_00
    assert r["table6.supp_non_rchrg.ip"]["camt"] == 300_00 and r["table6.supp_rchrg_reg.ip"]["camt"] + r["table6.supp_rchrg_unreg.ip"]["camt"] == 90_00
    assert r["17:5208:18.0:MTR"]["txval"] == 10_000_00 and r["8A:itc_2b"]["camt"] == 400_00
    assert any("Table 9, IGST: 600.00 payable was not paid" in m for m in got["remarks"])

    short = nine(api, client_record, reg, body={"rows": {"table6.supp_non_rchrg.ip": {"camt": 100_00}}}, put=True)
    assert "6B to 6H come to 200.00 less" in short["problems"][0]
    moved = {"table6.supp_non_rchrg.ip": {"camt": 100_00}, "table6.supp_non_rchrg.cg": {"camt": 200_00}, "table15.tax_dmnd": {"iamt": 5_00, "pen": 1_00}}
    assert nine(api, client_record, reg, body={"rows": moved}, put=True)["problems"] == []
    nine(api, client_record, reg, "save")
    sent = portal.nine["2024-25"]["saved"]
    assert [(x["itc_typ"], x["camt"]) for x in sent["table6"]["supp_non_rchrg"]] == [("ip", 100.0), ("cg", 200.0)]
    assert sent["table17"]["items"][0]["txval"] == 10000.0 and sent["table15"]["tax_dmnd"]["pen"] == 1.0 and sent["fp"] == "032025"
    assert nine(api, client_record, reg, "check")["differences"] == []
    assert "Make the return ready" in nine(api, client_record, reg, "file", FILE, expect=409)["detail"]
    assert nine(api, client_record, reg, "proceed")["status"] == "PROCEEDED"
    nine(api, client_record, reg, "evc", {"pan": PAN}, expect=204)
    filed = nine(api, client_record, reg, "file", FILE)
    assert filed["status"] == "FILED" and filed["ack_num"] == "AC27032025000003Z"
    assert "already filed" in nine(api, client_record, reg, body={"rows": {}}, put=True, expect=409)["detail"]


def _empty_year(portal):  # noqa: F811
    """A year before the books began: every return filed, and nothing in any of them."""
    for n in range(12):
        period = f"{(n + 3) % 12 + 1:02d}{2023 + (n > 8)}"
        _filed_gstr1(portal, period)
        portal.three_b[period] = {}
    portal.nine["2023-24"] = {"auto": {"table4": {"chksum": "x", "b2b": {"txval": 0, "iamt": 0}}}, "hsn": []}
    return {"form": "gstr9", "period": "2023-24"}


def test_a_nil_annual_return_is_made_ready_and_filed(api, client_record, year, portal):  # noqa: F811
    reg, at = year, _empty_year(portal)
    assert "Bring the portal's figures" in do(api, client_record, reg, "nil", expect=409, **at)["detail"]
    got = do(api, client_record, reg, "fetch", **at)
    assert got["nil_possible"] is True and got["problems"] == []
    nine(api, client_record, reg, "fetch")
    assert "not a nil return" in nine(api, client_record, reg, "nil", expect=409)["detail"]
    ready = do(api, client_record, reg, "nil", **at)
    assert ready["is_nil"] and ready["status"] == "SAVED" and "save_9" not in {c[0] for c in portal.calls}
    assert do(api, client_record, reg, "proceed", **at)["status"] == "PROCEEDED"
    do(api, client_record, reg, "evc", {"pan": PAN}, expect=204, **at)
    assert do(api, client_record, reg, "file", FILE, **at)["status"] == "FILED"
    sent = next(c for c in reversed(portal.calls) if c[0] == "file_9")[3]
    assert sent["isnil"] == "Y" and "offset" not in sent


def test_a_nil_annual_return_with_a_late_fee_is_filed_as_an_ordinary_one(api, client_record, year, portal):  # noqa: F811
    reg, at = year, _empty_year(portal)
    portal.nine["2023-24"]["fee"] = 500
    do(api, client_record, reg, "fetch", **at)
    do(api, client_record, reg, "nil", **at)
    do(api, client_record, reg, "proceed", **at)
    assert "late fee, so it cannot be filed as a nil return" in do(api, client_record, reg, "evc", {"pan": PAN}, expect=409, **at)["detail"]
    assert do(api, client_record, reg, "save", **at)["is_nil"] is False
    do(api, client_record, reg, "proceed", **at)
    portal.cash["cgst"]["fee"] = portal.cash["sgst"]["fee"] = 500
    plan = do(api, client_record, reg, "check", **at)["to_pay"]
    assert do(api, client_record, reg, "file", {**FILE, "approve": plan["approve"]}, **at)["status"] == "FILED"


def test_the_late_fee_is_shown_approved_and_paid_from_cash_as_the_return_is_filed(api, client_record, year, portal):  # noqa: F811
    reg = year
    portal.nine["2024-25"]["fee"] = 4_400
    nine(api, client_record, reg, "fetch")
    nine(api, client_record, reg, "save")
    nine(api, client_record, reg, "proceed")
    portal.cash["cgst"]["fee"] = 4_400
    seen = nine(api, client_record, reg, "check")
    plan = seen["to_pay"]
    assert [(c["head"], c["kind"], c["paise"]) for c in plan["cash"]] == [("cgst", "late fee", 4_400_00), ("sgst", "late fee", 4_400_00)]
    assert plan["short"] == [{"head": "sgst", "kind": "late fee", "short_paise": 4_400_00}]
    assert "Deposit a challan" in nine(api, client_record, reg, "evc", {"pan": PAN}, expect=409)["detail"]
    portal.cash["sgst"]["fee"] = 5_000
    nine(api, client_record, reg, "evc", {"pan": PAN}, expect=204)
    assert "approve the late fee" in nine(api, client_record, reg, "file", FILE, expect=409)["detail"]
    assert "approve the late fee" in nine(api, client_record, reg, "file", {**FILE, "approve": "0" * 64}, expect=409)["detail"]
    filed = nine(api, client_record, reg, "file", {**FILE, "approve": plan["approve"]})
    assert filed["status"] == "FILED" and filed["payment"]["cash"][0]["paise"] == 4_400_00 and filed["paid_at"]
    assert portal.cash["cgst"]["fee"] == 0 and portal.cash["sgst"]["fee"] == 600


def test_no_annual_return_until_every_return_of_the_year_is_filed(api, client_record, year, portal):  # noqa: F811
    del portal.filed["072024"], portal.three_b["032025"]
    said = nine(api, client_record, year, "fetch")["problems"][0]
    assert "GSTR-1 for 2024-07" in said and "GSTR-3B for 2025-03" in said
    nine(api, client_record, year, "save", expect=409)
    for period in ("2024-26", "2024", "2026-27"):
        do(api, client_record, year, "fetch", form="gstr9", period=period, expect=409)


def test_typed_figures_are_kept_encrypted(api, client_record, books):
    do(api, client_record, books[0], body={"rows": {"isd": {"camt": 50_00}}}, put=True)
    from core.db.session import firm_context

    with firm_context(client_record.firm_id):
        assert b"isd" not in bytes(GstPortalReturn.objects.get().figures_enc)


def _ends_in(reg, minutes):
    GstRegistration.objects.filter(pk=reg["id"]).update(portal_session_expires=timezone.now() + datetime.timedelta(minutes=minutes))


def test_a_session_near_its_end_is_extended_before_the_return_is_saved(api, client_record, books):
    reg, *_ = books
    _ends_in(reg, 5)
    assert do(api, client_record, reg, "save")["saved_at"]
    assert GstRegistration.objects.get(pk=reg["id"]).portal_session_expires > timezone.now() + datetime.timedelta(hours=1)


def test_a_session_the_portal_will_not_extend_asks_for_a_new_otp_and_is_forgotten(api, client_record, books, portal):  # noqa: F811
    reg, *_ = books
    _ends_in(reg, 5)
    portal.fail["refresh"] = {"code": 200, "data": {"status_cd": "0", "error": {"error_cd": "AUTH4033", "message": "Invalid Session"}}}
    assert "Sign in again with a new OTP" in do(api, client_record, reg, "save", expect=409)["detail"]
    assert "signs in once with an OTP" in do(api, client_record, reg, "save", expect=409)["detail"]
    assert not GstRegistration.objects.get(pk=reg["id"]).portal_session_enc
