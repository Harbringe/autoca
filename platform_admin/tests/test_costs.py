"""Costs: whatever is divided, the parts add up to the bill, and what nobody caused is said rather than spread."""

import datetime
from decimal import Decimal

import pytest
from django.db import DatabaseError, transaction
from django.utils import timezone

from core.provisioning import create_client, create_firm
from platform_admin import billing, costs, meter
from platform_admin.meter import NO_CLIENT
from platform_admin.models import AdminAction, CostLine, CostRunning, Invoice, UsageDay
from usage.models import UsageEvent

pytestmark = pytest.mark.django_db
TODAY = datetime.date(2026, 12, 22)
NOV = datetime.date(2026, 11, 1)


@pytest.fixture(autouse=True)
def on_a_fixed_day(monkeypatch):
    monkeypatch.setattr(billing.timezone, "localdate", lambda *a: TODAY)


@pytest.fixture
def post(admin):
    return lambda path, **body: admin.post(f"/admin-api/{path}", body, format="json")


@pytest.fixture
def other(db):
    return create_firm("Second Example Firm")


@pytest.fixture
def clients(firm, other):
    return [create_client(f, f"Example Client {n}", datetime.date(2026, 4, 1)) for f, n in ((firm, "A"), (firm, "B"), (other, "C"))]


def used(client, measure, value, day=NOV):
    UsageDay.objects.create(target_firm=client.firm_id, target_client=client.pk, day=day, measure=measure, value=value)


def called(client, micro, day=NOV, **what):
    row = UsageEvent.objects.create(**{"purpose": "CLASSIFY", "model": "example-model", "firm_id": client.firm_id, "client_id": client.pk,
                                       "input_tokens": 10, "output_tokens": 2, "cost_micro_usd": micro, **what})
    UsageEvent.objects.filter(pk=row.pk).update(at=timezone.make_aware(datetime.datetime.combine(day, datetime.time(12))))


def bill(post, **what):
    return post("costs/bills", **{"vendor": "Example Host", "category": "server", "start": "2026-11-01", "end": "2026-11-30", "gross": "100", "ai_models": "all", "paid_on": "2026-12-05", **what})


def reconciles(page):
    """The firms and what was not divided are the bill, for every category, in price and in credit."""
    for key in ("gross_paise", "credit_paise", "net_paise"):
        assert sum(f[key] for f in page["firms"]) + page["unsplit"][key] == page["total"][key] == sum(x[key] for x in page["lines"])
    for category, amount in page["total"]["by"].items():
        assert sum(f["by"][category] for f in page["firms"]) + page["unsplit"]["by"][category] == amount


@pytest.mark.parametrize("total", [1, 2, 100, 99_999, -100, -7, 0])
@pytest.mark.parametrize("weights", [{"a": 1, "b": 1, "c": 1}, {"a": 1, "b": 10**12}, {"a": 7, "b": 0, "c": 3}])
def test_the_parts_add_up_to_the_whole(total, weights):
    parts = costs.allocate(total, weights)
    assert sum(parts.values()) == total
    assert all(abs(p - total * weights[k] / sum(weights.values())) < 1 for k, p in parts.items())


def test_nothing_measured_means_nothing_divided():
    assert costs.allocate(500, {}) == {} and costs.allocate(500, {"a": 0}) == {}


def test_a_bill_across_months_adds_up_over_them():
    start, end = datetime.date(2026, 10, 15), datetime.date(2027, 1, 10)
    months = [datetime.date(2026, 10, 1), NOV, datetime.date(2026, 12, 1), datetime.date(2027, 1, 1), datetime.date(2027, 2, 1)]
    parts = [costs.portion(10_001, start, end, a, b) for a, b in zip(months, months[1:], strict=False)]
    assert sum(parts) == 10_001 and all(parts)


def test_a_bill_is_divided_by_what_was_used_and_adds_up(post, admin, firm, other, clients):
    a, b, c = clients
    used(a, "cpu_ms", 1), used(b, "db_ms", 1), used(c, "job_cpu_ms", 1)
    assert bill(post, gross="100", credit="33.34").status_code == 201
    assert bill(post, vendor="Example Domain", category="overhead", gross="12.01").status_code == 201
    assert bill(post, vendor="Example Post", category="gst", gross="9").status_code == 201  # nobody looked anything up
    page = admin.get("/admin-api/costs?month=2026-11").json()
    reconciles(page)
    assert page["total"]["gross_paise"] == 12_101 and page["unsplit"]["gross_paise"] == 2_101
    shares = {f["firm_id"]: f["gross_paise"] for f in page["firms"]}
    assert sorted(shares.values()) in ([3_333, 6_667], [3_334, 6_666])
    assert next(x for x in page["lines"] if x["category"] == "gst")["why"] == "Nothing was measured to divide it by."
    mine = admin.get(f"/admin-api/firms/{firm.pk}/costs?month=2026-11").json()
    assert sum(r["gross_paise"] for r in mine["clients"]) == mine["total"]["gross_paise"] == shares[str(firm.pk)]
    assert sum(r["share_paise"] for r in mine["lines"]) == mine["total"]["gross_paise"]
    assert mine["trend"][-1]["gross_paise"] == mine["total"]["gross_paise"]
    assert page["trend"][-1]["gross_paise"] == 12_101 and len(page["trend"]) == 12


def test_ai_is_an_estimate_until_its_bill_comes_and_never_counted_twice(post, admin, firm, clients):
    called(clients[0], 700_000), called(clients[2], 300_000)
    before = admin.get("/admin-api/costs?month=2026-11").json()
    assert before["total"]["by"]["ai"] == 9_000 and before["lines"][0]["kind"] == "estimated"  # one dollar at 90
    reconciles(before)
    assert bill(post, vendor="Example AI", category="ai", currency="USD", gross="1.10", charged="101.50").status_code == 201
    after = admin.get("/admin-api/costs?month=2026-11").json()
    reconciles(after)
    assert after["total"]["by"]["ai"] == 10_150 and [x["kind"] for x in after["lines"]] == ["billed"]
    assert next(f for f in after["firms"] if f["firm_id"] == str(firm.pk))["gross_paise"] == 7_105
    assert (after["ai"]["billed_paise"], after["ai"]["recorded_paise"]) == (10_150, 9_000)


def test_an_ai_bill_for_part_of_the_month_leaves_the_rest_an_estimate(post, admin, clients):
    called(clients[0], 1_000_000, NOV), called(clients[0], 1_000_000, datetime.date(2026, 11, 20))
    bill(post, category="ai", end="2026-11-10", gross="50")
    page = admin.get("/admin-api/costs?month=2026-11").json()
    assert sorted((x["kind"], x["gross_paise"]) for x in page["lines"]) == [("billed", 5_000), ("estimated", 9_000)]
    reconciles(page)


def test_a_bill_for_one_model_leaves_the_others_estimated(post, admin, aws, clients):
    called(clients[0], 1_000_000), called(clients[1], 2_000_000, model="other-model"), called(clients[2], 3_000_000, model="in.anthropic.example")
    bill(post, category="ai", ai_models="example-model", gross="50")
    page = admin.get("/admin-api/costs?month=2026-11").json()
    assert sorted((x["kind"], x["gross_paise"]) for x in page["lines"]) == [("billed", 5_000), ("estimated", 18_000), ("estimated", 27_000)]
    assert page["ai"]["recorded_paise"] == 9_000
    aws["answer"] = ({"Amazon Bedrock": (Decimal("0.01"), Decimal(0))}, False)
    post("costs/aws", month="2026-11")
    page = admin.get("/admin-api/costs?month=2026-11").json()
    assert sorted((x["kind"], x["gross_paise"]) for x in page["lines"]) == [("billed", 90), ("billed", 5_000), ("estimated", 18_000)]
    assert page["unsplit"]["gross_paise"] == 0
    reconciles(page)


def test_a_yearly_bill_is_in_the_ledger_on_the_day_it_was_paid(post, admin):
    bill(post, start="2026-08-01", end="2027-07-31", paid_on="2026-08-02", gross="1199")
    assert [(r["on"], r["out_paise"]) for r in admin.get("/admin-api/ledger?year=2026-27").json()["rows"]] == [("2026-08-02", 119_900)]


def test_a_guessed_dollar_rate_is_said_and_can_be_corrected_for_good(post, admin, aws):
    aws["answer"] = ({"Example Service": (Decimal("10"), Decimal("4"))}, False)
    post("costs/aws", month="2026-11")
    assert admin.get("/admin-api/costs?month=2026-11").json()["lines"][0]["rate"] == "90"
    assert post("costs/aws", month="2026-11", rate="95").json()["added"] == 1
    assert post("costs/aws", month="2026-11").json() == {"open": False, "added": 0, "rate": "95", "assumed": False}
    total = admin.get("/admin-api/costs?month=2026-11").json()["total"]
    assert (total["gross_paise"], total["credit_paise"]) == (95_000, 38_000)
    bill(post, currency="USD", gross="1")
    bill(post, currency="USD", gross="1", rate="92")
    assert sorted(CostLine.objects.filter(source="manual").values_list("rate_assumed", "gross_paise")) == [(False, 9_200), (True, 9_000)]


def test_a_reversed_bill_costs_nothing_and_gives_the_estimate_back(post, admin, clients):
    called(clients[0], 1_000_000)
    made = bill(post, category="ai", gross="50").json()["id"]
    assert post(f"costs/bills/{made}/reverse", reason="typed twice").status_code == 201
    assert post(f"costs/bills/{made}/reverse", reason="again").status_code == 400 and CostLine.objects.count() == 2
    assert admin.get("/admin-api/costs?month=2026-11").json()["total"]["gross_paise"] == 9_000
    assert AdminAction.objects.filter(action="cost.reverse").count() == 1


def test_a_bill_line_cannot_be_changed_or_removed(post):
    bill(post)
    for change in (lambda: CostLine.objects.update(gross_paise=1), lambda: CostLine.objects.all().delete()):
        with pytest.raises(DatabaseError), transaction.atomic():
            change()


def test_what_the_bank_took_is_what_it_cost(post):
    bill(post, currency="USD", gross="10", credit="4", charged="541.27")
    row = CostLine.objects.get()
    assert row.gross_paise - row.credit_paise == 54_127


@pytest.mark.parametrize("what", [
    {"category": "x"}, {"gross": "0"}, {"gross": "abc"}, {"credit": "101"}, {"end": "2026-10-01"}, {"currency": "EUR"}, {"split": "x"},
    {"split": "firm"}, {"vendor": ""}, {"currency": "USD", "rate": "NaN"}, {"currency": "USD", "credit": "100", "charged": "5"},
    {"category": "ai", "ai_models": ""}, {"category": "ai", "ai_models": "never-called"}, {"paid_on": ""},
])
def test_a_bill_that_does_not_make_sense_is_refused(post, what):
    assert bill(post, **what).status_code == 400
    assert not CostLine.objects.exists()


def test_a_bill_for_one_firm_is_that_firms_alone(post, admin, firm):
    assert bill(post, split="firm", firm_id=str(firm.pk)).status_code == 201
    page = admin.get("/admin-api/costs?month=2026-11").json()
    assert page["unsplit"]["gross_paise"] == 0 and admin.get(f"/admin-api/firms/{firm.pk}/costs?month=2026-11").json()["total"]["gross_paise"] == 10_000


@pytest.fixture
def aws(monkeypatch):
    said = {"answer": ({"Amazon Elastic Compute Cloud - Compute": (Decimal("1.111111"), Decimal("1.111111")),
                        "Amazon Simple Storage Service": (Decimal("0.0051234"), Decimal(0))}, False)}
    monkeypatch.setattr(costs, "fetch_aws", lambda month: said["answer"])
    return said


def test_a_closed_aws_month_is_kept_once_and_later_changes_are_added(post, aws):
    assert post("costs/aws", month="2026-11").json() == {"open": False, "added": 2, "rate": "90", "assumed": True}
    assert post("costs/aws", month="2026-11").json()["added"] == 0
    whole = Decimal("1.1162344") * 90 * 100
    assert sum(r.gross_paise for r in CostLine.objects.all()) == round(whole)
    aws["answer"] = ({"Amazon Elastic Compute Cloud - Compute": (Decimal("2"), Decimal("0"))}, False)
    post("costs/aws", month="2026-11")
    assert sum(r.gross_paise for r in CostLine.objects.all()) == 18_000 and sum(r.credit for r in CostLine.objects.all()) == 0
    assert post(f"costs/bills/{CostLine.objects.first().pk}/reverse", reason="no").status_code >= 400


def test_an_open_aws_month_is_replaced_not_kept(post, admin, aws):
    aws["answer"] = (aws["answer"][0], True)
    for _ in range(2):
        assert post("costs/aws", month="2026-12").json()["open"] is True
    assert not CostLine.objects.exists() and CostRunning.objects.count() == 1
    page = admin.get("/admin-api/costs?month=2026-12").json()
    assert page["aws"] == "running" and {x["kind"] for x in page["lines"]} == {"running"} and page["total"]["gross_paise"] == 10_046
    reconciles(page)


def test_aws_refusing_is_said_plainly(post, monkeypatch):
    import boto3
    from botocore.exceptions import NoCredentialsError

    def refuse(**_):
        raise NoCredentialsError

    monkeypatch.setattr(boto3, "Session", refuse)
    said = post("costs/aws", month="2026-11")
    assert said.status_code == 400 and "AWS did not give the bill" in said.json()["detail"]


def test_aws_groups_price_and_credit_over_pages(monkeypatch):
    import boto3

    def group(service, record, amount):
        return {"Keys": [service, record], "Metrics": {"UnblendedCost": {"Amount": amount, "Unit": "USD"}}}

    pages = [{"NextPageToken": "n", "ResultsByTime": [{"Estimated": False, "Groups": [group("S", "Usage", "2.5"), group("Zero", "Usage", "0")]}]},
             {"ResultsByTime": [{"Estimated": False, "Groups": [group("S", "Credit", "-2.4"), group("Tax", "Tax", "0.1")]}]}]

    class Session:
        def __init__(self, **_): ...
        def client(self, *_a, **_k): return self
        def get_cost_and_usage(self, **_): return pages.pop(0)

    monkeypatch.setattr(boto3, "Session", Session)
    assert costs.fetch_aws("2026-11") == ({"S": (Decimal("2.5"), Decimal("2.4")), "Tax": (Decimal("0.1"), Decimal(0))}, False)


def test_the_ledger_and_billing_use_the_same_costs(post, admin, firm, clients):
    called(clients[0], 1_000_000)
    used(clients[0], "cpu_ms", 5)
    bill(post, gross="100", credit="40")
    row = next(f for f in admin.get("/admin-api/billing?month=2026-11").json()["firms"] if f["firm_id"] == str(firm.pk))
    assert row["cost_paise"] == 19_000
    rows = admin.get("/admin-api/ledger?year=2026-27").json()["rows"]
    assert sorted((r["entry"], r["out_paise"]) for r in rows) == [("ai_cost", 9_000), ("cost", 6_000)]


def test_background_work_and_paid_calls_are_counted_for_the_firm(settings, firm, clients):
    settings.METER_FLUSH_SECONDS = 0
    meter.reset()
    with meter.work(firm.pk, clients[0].pk):
        meter.paid_call()
        meter.paid_call()
        sum(range(3_000_000))
    with meter.job(firm.pk) as report:
        meter.paid_call()
        report("succeeded")
    meter.paid_call()
    meter.flush(force=True)
    got = {(str(r.target_client), r.measure): r.value for r in UsageDay.objects.all()}
    assert got[(str(clients[0].pk), "gst_calls")] == 2 and got[(str(clients[0].pk), "job_cpu_ms")] > 0
    assert (str(clients[0].pk), "jobs") not in got and got[(str(NO_CLIENT), "jobs")] == 1
    assert sorted(UsageDay.objects.filter(measure="gst_calls", target_client=NO_CLIENT).values_list("value", flat=True)) == [1, 1]


def test_stored_files_are_noted_once_a_day_at_their_largest(firm, clients):
    from core.db.session import firm_context
    from documents.models import Document

    def keep(size, n):
        with firm_context(firm.pk):
            Document.objects.create(firm=firm, client=clients[0], byte_size=size, storage_key="k", original_filename="f", sha256=str(n) * 64)
        meter._stored_on = None
        meter.snapshot_storage()

    keep(5000, 1)
    keep(2000, 2)
    assert UsageDay.objects.get(measure="stored_bytes").value == 7000


def test_the_months_income_is_beside_its_cost(post, admin, firm, clients):
    Invoice.objects.create(number="T/1", kind=Invoice.INVOICE, target_firm=firm.pk, firm_name="x", month=NOV, issued_on=TODAY, taxable_paise=500, total_paise=500)
    page = admin.get("/admin-api/costs?month=2026-11").json()
    assert page["invoiced_paise"] == 500 and page["trend"][-1]["invoiced_paise"] == 500


def test_months_read_together_are_the_same_as_read_one_by_one(post, admin, firm, clients, django_assert_max_num_queries):
    for n, day in enumerate((datetime.date(2026, 9, 30), datetime.date(2026, 10, 1), datetime.date(2026, 10, 31), NOV)):
        for k, client in enumerate(clients):
            for measure in ("cpu_ms", "stored_bytes", "bytes_out", "act.edit"):
                used(client, measure, 7 * n + 3 * k + 1, day)
            called(client, 1_000_003 * (n + 1), day)
    for split, category, start, end in (("compute", "server", "2026-09-15", "2026-11-10"), ("clients", "network", "2026-10-01", "2026-10-31"),
                                        ("storage", "storage", "2026-10-05", "2026-10-20"), ("ai", "ai", "2026-10-01", "2026-10-15")):
        CostLine.objects.create(source="hand", vendor="V", service=split, category=category, split=split, start=start, end=end, currency="INR",
                                gross=Decimal("100.01"), credit=0, rate=1, gross_paise=10001, credit_paise=0, ai_models=[])
    months = costs.months_back("2026-11")
    window = costs.Window(months)
    assert any(x.shares for x in costs.divided("2026-10"))
    for m in months:
        assert costs.divided(m, window) == costs.divided(m)
    invoiced = billing.invoiced_by_month(months)
    assert list(invoiced) == months
    # The page asks a fixed number of questions, however many months it draws.
    with django_assert_max_num_queries(60):
        assert admin.get("/admin-api/costs?month=2026-11").status_code == 200


def test_dollars_are_what_the_provider_wrote_whatever_the_rate(post, admin, aws, firm, clients):
    used(clients[0], "cpu_ms", 3)
    used(clients[2], "cpu_ms", 1)
    aws["answer"] = ({"Amazon Elastic Compute Cloud - Compute": (Decimal("40"), Decimal("30"))}, False)
    post("costs/aws", month="2026-11", rate="95")
    assert bill(post, gross="900", split="none").status_code == 201  # rupees, so at the usual 90
    page = admin.get("/admin-api/costs?month=2026-11").json()
    assert (page["total"]["gross_cents"], page["total"]["credit_cents"], page["total"]["net_cents"]) == (5000, 3000, 2000)
    assert sorted(f["gross_cents"] for f in page["firms"]) == [1000, 3000] and page["unsplit"]["gross_cents"] == 1000
    assert page["total"]["by_cents"]["server"] == 5000 and page["trend"][-1]["gross_cents"] == 5000
    assert admin.get(f"/admin-api/firms/{firm.pk}/costs?month=2026-11").json()["total"]["gross_cents"] == 3000


def test_dollar_shares_add_up_to_the_dollar_total(post, admin, aws, clients):
    for c in clients:
        used(c, "cpu_ms", 1)
    aws["answer"] = ({"Amazon Elastic Compute Cloud - Compute": (Decimal("10"), Decimal("10"))}, False)
    post("costs/aws", month="2026-11")
    page = admin.get("/admin-api/costs?month=2026-11").json()
    assert sum(f["gross_cents"] for f in page["firms"]) == pytest.approx(page["total"]["gross_cents"], abs=0.01) == 1000


def test_credits_left_and_how_long_they_last(post, admin, aws, monkeypatch):
    monkeypatch.setattr(costs, "fetch_credits", lambda: Decimal("45.98"))
    aws["answer"] = ({"Example Service": (Decimal("60"), Decimal("60"))}, False)
    post("costs/aws", month="2026-11")
    # Two days into a month say little, so November's $2 a day is the pace.
    CostRunning.objects.create(month=datetime.date(2026, 12, 1), taken_at=timezone.make_aware(datetime.datetime(2026, 12, 2, 12)), services={"Example Service": ["3", "3"]})
    monkeypatch.setattr(billing.timezone, "localdate", lambda value=None, *a: value.date() if value else TODAY)
    said = admin.get("/admin-api/costs/credits").json()
    assert said["left"] == {"cents": 4598, "paise": 413_820} and said["used"]["cents"] == 6300
    assert said["daily"]["cents"] == 200 and said["pace_month"] == "2026-11" and said["until"] == "2027-01-13"
    CostRunning.objects.update(taken_at=timezone.make_aware(datetime.datetime(2026, 12, 20, 12)), services={"Example Service": ["20", "20"]})
    said = admin.get("/admin-api/costs/credits").json()
    assert said["daily"]["cents"] == 100 and said["pace_month"] == "2026-12" and said["until"] == "2027-02-05"


@pytest.mark.parametrize("left", [Decimal("45.98"), None])
def test_aws_is_not_asked_for_the_credits_on_every_visit(post, admin, aws, monkeypatch, left):
    asked = []
    monkeypatch.setattr(costs, "fetch_credits", lambda: asked.append(1) or left)
    first = admin.get("/admin-api/costs/credits").json()
    assert admin.get("/admin-api/costs/credits").json() == first and len(asked) == 1
    aws["answer"] = ({"Example Service": (Decimal("1"), Decimal("1"))}, False)
    post("costs/aws", month="2026-11")  # somebody asking AWS for the latest gets the latest of both
    admin.get("/admin-api/costs/credits")
    assert len(asked) == 2


def test_credits_unknown_are_said_not_guessed(admin, monkeypatch):
    import boto3
    from botocore.exceptions import NoCredentialsError

    def refuse(**_):
        raise NoCredentialsError

    monkeypatch.setattr(boto3, "Session", refuse)
    said = admin.get("/admin-api/costs/credits")
    assert said.status_code == 200 and said.json()["left"] is None and said.json()["until"] is None and said.json()["daily"] is None
