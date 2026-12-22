import datetime

import pytest
from django.db import DatabaseError, transaction

from core.db.session import firm_context
from core.identifiers import gstin_check_character
from core.provisioning import create_client
from platform_admin import billing
from platform_admin.models import AdminAction, Invoice, Payment, Plan, UsageDay
from teams import service

pytestmark = pytest.mark.django_db
TODAY = datetime.date(2026, 12, 22)


def tax_number(state: str) -> str:
    stem = f"{state}AAAPA0000A1Z"
    return stem + gstin_check_character(stem)


@pytest.fixture(autouse=True)
def on_a_fixed_day(monkeypatch):
    monkeypatch.setattr(billing.timezone, "localdate", lambda *a: TODAY)


@pytest.fixture
def post(admin):
    return lambda path, **body: admin.post(f"/admin-api/{path}", body, format="json")


@pytest.fixture
def ready(post, firm, owner):
    """A firm on a ₹300-a-client plan with a ₹500 minimum, and three clients: two worked on in November, one only looked at."""
    post("business", legal_name="Example Platform", due_days=15)
    post("plans", name="Standard", per_client="300", minimum="500")
    plan = Plan.objects.get()
    assert post(f"firms/{firm.pk}/subscription", plan_id=str(plan.pk), reason="agreed").status_code == 200
    clients = [create_client(firm, f"Example Client {n}", datetime.date(2026, 4, 1)) for n in "ABC"]
    for client, measure in zip(clients, ("act.upload", "act.edit", "requests"), strict=True):
        UsageDay.objects.create(target_firm=firm.pk, target_client=client.pk, day=datetime.date(2026, 11, 1), measure=measure, value=2)
    return plan


def issue(post, firm, **what):
    what = {"month": "2026-11", **what}
    total = post(f"firms/{firm.pk}/invoice-preview", **what).json()["total_paise"]
    return post(f"firms/{firm.pk}/invoices", **what, total_paise=total)


def test_a_month_charges_the_clients_that_were_worked_on_and_names_them(post, admin, firm, ready):
    made = issue(post, firm)
    assert made.status_code == 201 and made.json()["number"] == "AC/2026-27/0001"
    shown = admin.get(f"/admin-api/invoices/{made.json()['id']}").json()
    assert shown["total_paise"] == 60_000 and shown["clients"] == ["Example Client A", "Example Client B"]
    assert shown["tax_paise"] == 0 and shown["due_on"] == "2027-01-06" and shown["state"] == "due"


def test_the_minimum_discount_and_included_clients(post, firm, ready):
    post("plans", name="Standard", per_client="300", minimum="500", included_clients=1)
    newer = Plan.objects.get(version=2)
    post(f"firms/{firm.pk}/subscription", plan_id=str(newer.pk), discount_percent=10, discount_until="2026-11-30", reason="r")
    lines = post(f"firms/{firm.pk}/invoice-preview", month="2026-11").json()
    assert [line["amount_paise"] for line in lines["lines"]] == [30_000, 20_000, -5_000]
    assert lines["total_paise"] == 45_000


def test_a_new_price_leaves_a_firm_on_the_version_it_had(post, firm, ready):
    post("plans", name="standard", per_client="999")
    assert sorted(Plan.objects.values_list("name", "version")) == [("Standard", 1), ("Standard", 2)]
    assert post(f"firms/{firm.pk}/invoice-preview", month="2026-11").json()["total_paise"] == 60_000


@pytest.mark.parametrize(("state", "split"), [("27", (5_400, 5_400, 0)), ("29", (0, 0, 10_800))])
def test_gst_is_charged_only_once_there_is_a_gstin_and_split_by_state(post, admin, firm, ready, state, split):
    assert post("business", legal_name="Example Platform", gstin=tax_number("27")).status_code == 200
    post(f"firms/{firm.pk}/subscription", plan_id=str(ready.pk), gstin=tax_number(state), reason="r")
    shown = admin.get(f"/admin-api/invoices/{issue(post, firm).json()['id']}").json()
    assert (shown["cgst_paise"], shown["sgst_paise"], shown["igst_paise"]) == split and shown["total_paise"] == 70_800


def test_a_month_is_charged_once_until_it_is_credited_in_full(post, firm, ready):
    first = issue(post, firm).json()["id"]
    assert issue(post, firm).status_code == 400
    assert post(f"invoices/{first}/credit", amount="100", reason="goodwill").status_code == 201
    assert issue(post, firm).status_code == 400
    assert post(f"invoices/{first}/credit", amount="500.01", reason="too much").status_code == 400
    assert post(f"invoices/{first}/credit", amount="500", reason="wrong plan").json()["number"] == "CN/2026-27/0002"
    assert issue(post, firm).json()["number"] == "AC/2026-27/0002"


@pytest.mark.parametrize(("month", "why"), [("2026-12", "has not ended"), ("2026-10", "not being counted")])
def test_a_month_that_cannot_be_charged_says_why(post, firm, ready, month, why):
    assert why in post(f"firms/{firm.pk}/invoice-preview", month=month).json()["problem"]
    assert issue(post, firm, month=month).status_code == 400
    assert not Invoice.objects.exists()


def test_a_month_that_ends_inside_the_trial_is_free(post, firm, ready):
    when = datetime.datetime(2026, 11, 30, 18, 0, tzinfo=datetime.UTC)
    service.platform_set_limits(firm.pk, trial_ends_at=when)
    shown = post(f"firms/{firm.pk}/invoice-preview", month="2026-11").json()
    assert shown["total_paise"] == 0 and shown["problem"] == "There is nothing to charge."


def test_an_invoice_that_changed_since_the_preview_is_not_issued_and_uses_no_number(post, firm, ready):
    assert post(f"firms/{firm.pk}/invoices", month="2026-11", total_paise=1).status_code == 400
    assert not Invoice.objects.exists()
    assert issue(post, firm).json()["number"].endswith("0001")


def test_payments_settle_an_invoice_with_tds_and_never_overpay_it(post, admin, firm, ready):
    invoice = issue(post, firm).json()["id"]
    pay = lambda **b: post(f"invoices/{invoice}/payments", **{"received_on": "2026-12-20", "mode": "upi", **b})  # noqa: E731
    assert pay(amount="600.01").status_code == 400
    assert pay(amount="0").status_code == 400
    assert pay(amount="100", received_on="2026-12-23").status_code == 400
    assert pay(amount="588", tds="12", reference="UTR1").status_code == 201
    row = admin.get("/admin-api/billing?month=2026-11").json()
    assert row["invoices"][0]["state"] == "paid" and row["firms"][0]["left_paise"] == 0
    paid = Payment.objects.get()
    assert post(f"payments/{paid.pk}/reverse", reason="cheque bounced").status_code == 201
    assert post(f"payments/{paid.pk}/reverse", reason="again").status_code == 400
    assert admin.get(f"/admin-api/invoices/{invoice}").json()["left_paise"] == 60_000


def test_the_ledger_holds_every_event_and_adds_up(post, admin, firm, ready):
    invoice = issue(post, firm).json()["id"]
    post(f"invoices/{invoice}/payments", amount="500", received_on="2026-12-21", mode="bank")
    post(f"invoices/{invoice}/credit", amount="100", reason="r")
    rows = admin.get("/admin-api/ledger?year=2026-27").json()["rows"]
    assert sorted(r["entry"] for r in rows) == ["credit", "invoice", "payment"]
    assert sum(r["billed_paise"] - r["in_paise"] - r["tds_paise"] for r in rows) == 0
    assert admin.get("/admin-api/ledger?year=2025-26").json()["rows"] == []
    assert admin.get("/admin-api/ledger?year=x").status_code == 400


def test_money_rows_cannot_be_edited_or_removed(post, firm, ready):
    issue(post, firm)
    for change in (lambda: Invoice.objects.update(total_paise=1), lambda: Plan.objects.update(per_client_paise=1), lambda: Invoice.objects.all().delete()):
        with pytest.raises(DatabaseError), transaction.atomic():
            change()


def test_an_invoice_outlives_the_client_it_charged_for(post, admin, firm, ready):
    invoice = issue(post, firm).json()["id"]
    from core.models import Client
    with firm_context(firm.pk):
        Client.objects.filter(name="Example Client C").delete()
    assert len(admin.get(f"/admin-api/invoices/{invoice}").json()["clients"]) == 2


@pytest.mark.parametrize("value", ["-5", "1.005", "abc", "NaN", "1e99"])
def test_an_amount_that_is_not_one_is_refused(post, value):
    assert post("plans", name="P", per_client=value).status_code == 400


def test_a_wrong_gstin_is_refused_and_every_change_is_on_record(post, firm, ready):
    assert post("business", legal_name="X", gstin="27AAAPA0000A1Z0" if tax_number("27")[-1] != "0" else "27AAAPA0000A1Z1").status_code == 400
    assert set(AdminAction.objects.values_list("action", flat=True)) == {"billing.settings", "plan.save", "subscription.set"}
