"""What each firm used. Collected by the firm app, read by the admin. History cannot be rebuilt, so what is not counted is lost."""

import datetime

import pytest
from django.utils import timezone

from core.db.session import firm_context
from core.models import Role
from core.provisioning import create_client
from platform_admin import meter
from platform_admin.models import UsageDay
from platform_admin.tests.conftest import member, sign_in

pytestmark = pytest.mark.django_db


@pytest.fixture(autouse=True)
def at_once(settings):
    settings.METER_FLUSH_SECONDS = 0
    meter.reset()


@pytest.fixture
def boss(firm):
    return member(firm, Role.FIRM_ADMIN, "boss@example.test", owner=True)


@pytest.fixture
def client_one(firm):
    return create_client(firm, "Example Client One", datetime.date(2026, 4, 1))


def as_firm(settings):
    settings.ROOT_URLCONF = "config.urls"


def as_admin(settings):
    settings.ROOT_URLCONF = "platform_admin.urls"


def total(measure, **filters):
    return sum(UsageDay.objects.filter(measure=measure, **filters).values_list("value", flat=True))


def test_a_read_counts_as_a_request_and_never_as_billable_activity(settings, firm, boss, client_one):
    as_firm(settings)
    assert sign_in(boss.user).get(f"/api/v1/clients/{client_one.pk}/").status_code == 200
    assert total("requests", target_firm=firm.pk, target_client=client_one.pk) == 1
    assert total("bytes_out") > 0 and total("db_queries") > 0
    assert not UsageDay.objects.filter(measure__startswith="act.").exists()


def test_a_change_marks_that_client_active_and_a_refused_change_does_not(settings, firm, boss, client_one):
    as_firm(settings)
    http = sign_in(boss.user)
    assert http.patch(f"/api/v1/clients/{client_one.pk}/", {"name": "Renamed Example"}, format="json").status_code == 200
    assert total("act.edit", target_client=client_one.pk) == 1
    refused = http.patch(f"/api/v1/clients/{client_one.pk}/", {"name": ""}, format="json")
    assert refused.status_code == 400
    assert total("act.edit", target_client=client_one.pk) == 1
    assert total("requests") == 2


def test_nothing_is_counted_for_someone_with_no_firm_and_a_broken_meter_never_breaks_a_request(settings, firm, boss, monkeypatch):
    as_firm(settings)
    sign_in(boss.user).get("/healthz")
    meter.reset()
    UsageDay.objects.all().delete()
    from django.test import Client

    Client().get("/api/v1/clients/")
    assert not UsageDay.objects.exists()
    monkeypatch.setattr(meter, "_write", lambda rows: (_ for _ in ()).throw(RuntimeError("disk full")))
    assert sign_in(boss.user).get("/api/v1/clients/").status_code == 200


def test_a_background_job_is_timed_against_its_firm(firm):
    with meter.job(firm.pk) as outcome:
        sum(range(200_000))
        outcome("succeeded")
    with meter.job(firm.pk) as outcome:
        outcome("failed")
    assert total("jobs", target_firm=firm.pk) == 2 and total("jobs_failed", target_firm=firm.pk) == 1
    assert total("job_ms", target_firm=firm.pk) >= 0


def test_counts_add_up_over_many_writes(firm):
    for _ in range(3):
        meter.add(firm.pk, None, requests=2)
        meter.flush(force=True)
    assert total("requests", target_firm=firm.pk) == 6
    assert UsageDay.objects.filter(measure="requests").count() == 1


def test_the_admin_sees_each_firm_and_each_client_for_a_month(admin, settings, firm, boss, client_one):
    from documents.models import Document
    from usage.models import UsageEvent

    as_firm(settings)
    sign_in(boss.user).patch(f"/api/v1/clients/{client_one.pk}/", {"name": "Renamed Example"}, format="json")
    with firm_context(firm.pk):
        Document.objects.create(firm=firm, client=client_one, byte_size=5000, storage_key="k", original_filename="f.pdf",
                                sha256="0" * 64)
    UsageEvent.objects.create(purpose="classify", firm_id=firm.pk, client_id=client_one.pk, input_tokens=100, output_tokens=20,
                              cost_micro_usd=1234)
    as_admin(settings)
    month = timezone.localdate().strftime("%Y-%m")
    everything = admin.get(f"/admin-api/usage?month={month}").json()
    row = next(f for f in everything["firms"] if f["firm_id"] == str(firm.pk))
    assert (row["billable_clients"], row["edits"], row["ai_calls"], row["ai_tokens"], row["ai_cost_micro_usd"], row["storage_bytes"]) == (
        1, 1, 1, 120, 1234, 5000)
    assert everything["since"] and everything["days"][-1]["requests"] >= 1
    clients = admin.get(f"/admin-api/firms/{firm.pk}/usage?month={month}").json()["clients"]
    mine = next(c for c in clients if c["client_id"] == str(client_one.pk))
    assert (mine["name"], mine["billable"], mine["storage_bytes"], mine["ai_cost_micro_usd"]) == ("Renamed Example", True, 5000, 1234)


def test_a_month_that_is_not_a_month_is_refused(admin):
    for bad in ("2026-13", "December", "2026-1-1"):
        assert admin.get(f"/admin-api/usage?month={bad}").status_code == 400


def test_the_owner_can_rename_a_firm_and_change_who_owns_it(admin, firm, boss):
    other = member(firm, Role.FIRM_ADMIN, "second@example.test")
    assert admin.post(f"/admin-api/firms/{firm.pk}/rename", {"name": "New Example Name", "reason": "legal name"}, format="json").status_code == 200
    assert admin.post(f"/admin-api/firms/{firm.pk}/members/{other.pk}/make-owner", {"reason": "handover"}, format="json").status_code == 200
    page = admin.get(f"/admin-api/firms/{firm.pk}").json()
    assert page["firm"]["name"] == "New Example Name"
    assert [p["email"] for p in page["people"] if p["is_owner"]] == ["second@example.test"]
