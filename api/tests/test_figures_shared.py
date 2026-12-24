"""The overview and alerts are shared for a few seconds between requests, and a person's own change is seen at once."""

from __future__ import annotations

import datetime

import pytest
from django.db import connection
from django.test.utils import CaptureQueriesContext

from api.tests.conftest import member, sign_in
from core.db.session import firm_context
from core.models import Role
from core.provisioning import create_client, create_firm
from ledger.overview import firm_overview

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures("fixture_adapters")]

V1 = "/api/v1"


@pytest.fixture(autouse=True)
def sharing_on(settings):
    settings.FRESHNESS_TTL = 60
    settings.FRESHNESS_DETAIL_TTL = 120
    # The usage meter writes once a minute, inside whichever request comes next: one query more, by the clock, in a test that counts them.
    settings.METER_FLUSH_SECONDS = 10**9


def test_the_second_ask_for_the_overview_costs_no_queries(senior, client_record, django_assert_num_queries):
    with firm_context(senior.firm_id):
        first = firm_overview(senior)
        with django_assert_num_queries(0):
            second = firm_overview(senior)
    assert first == second and first["totals"]["clients"] == 1


def test_a_second_request_for_the_alerts_does_less_work_and_says_the_same(api, client_record, statement):
    with CaptureQueriesContext(connection) as first:
        one = api.get(f"{V1}/firm/alerts/").json()
    with CaptureQueriesContext(connection) as second:
        two = api.get(f"{V1}/firm/alerts/").json()
    assert one == two and one["alerts"]  # there is something to say, and it is the same
    assert len(second) < len(first)
    # Another module filter of the same feed shares the same work.
    with CaptureQueriesContext(connection) as filtered:
        bank = api.get(f"{V1}/firm/alerts/", {"module": "bank"}).json()
    assert len(filtered) <= len(second) and all(a["module"] == "bank" for a in bank["alerts"])


def test_a_persons_own_change_is_seen_at_once_whatever_is_remembered(firm, client_record, django_capture_on_commit_callbacks):
    admin = sign_in(member(firm, Role.FIRM_ADMIN, "fresh-admin@example.test").user)
    before = admin.get(f"{V1}/firm/overview/").json()
    assert before["totals"]["clients"] == 1
    assert admin.get(f"{V1}/firm/overview/").json() == before  # remembered

    # The forgetting is scheduled for after the change commits; a test's own transaction never commits, so its callbacks are run here.
    with django_capture_on_commit_callbacks(execute=True):
        created = admin.post(f"{V1}/clients/", {"name": "Second Client", "fy_start": "2026-04-01"}, format="json")
    assert created.status_code == 201, created.content

    after = admin.get(f"{V1}/firm/overview/").json()
    assert after["totals"]["clients"] == 2  # not the remembered 1: the change made it forget


def test_one_firm_never_reads_what_was_remembered_for_another(firm, client_record):
    other = create_client(create_firm("Another Firm"), "Their Only Client", datetime.date(2025, 4, 1))
    mine = sign_in(member(firm, Role.FIRM_ADMIN, "mine-admin@example.test").user)
    theirs = sign_in(member(other.firm, Role.FIRM_ADMIN, "theirs-admin@example.test").user)
    assert [c["name"] for c in mine.get(f"{V1}/firm/overview/").json()["clients"]] == ["Acme Traders"]
    assert [c["name"] for c in theirs.get(f"{V1}/firm/overview/").json()["clients"]] == ["Their Only Client"]
    assert [c["name"] for c in mine.get(f"{V1}/firm/overview/").json()["clients"]] == ["Acme Traders"]


def test_a_changed_client_alert_is_seen_at_once_too(firm, client_record, statement, django_capture_on_commit_callbacks):
    admin = sign_in(member(firm, Role.FIRM_ADMIN, "alerts-admin@example.test").user)
    mine = f"{V1}/clients/{client_record.pk}/alerts/"
    before = admin.get(mine).json()
    assert before["alerts"]
    assert admin.get(mine).json() == before
    with django_capture_on_commit_callbacks(execute=True):
        paused = admin.post(f"{V1}/clients/{client_record.pk}/assistant/pause/")  # any successful change through the API
    assert paused.status_code == 200
    with CaptureQueriesContext(connection) as worked_out_again:
        admin.get(mine)
    with CaptureQueriesContext(connection) as remembered:
        admin.get(mine)
    assert len(worked_out_again) > len(remembered)


def test_a_second_person_reuses_the_work_already_done_for_the_first(firm, client_record, statement):
    """The costly part is per client, not per person: ten people opening the app must not cost ten computations."""
    first = sign_in(member(firm, Role.FIRM_ADMIN, "first-share@example.test").user)
    second = sign_in(member(firm, Role.SENIOR_CA, "second-share@example.test").user)
    with CaptureQueriesContext(connection) as one:
        mine = first.get(f"{V1}/firm/alerts/").json()
    with CaptureQueriesContext(connection) as two:
        theirs = second.get(f"{V1}/firm/alerts/").json()
    assert mine["alerts"] and mine == theirs  # the same client's alerts, for each of them
    assert len(two) < len(one)


def test_splitting_a_clients_alerts_into_a_fresh_part_and_a_kept_part_changes_nothing(senior, client_record, statement):
    from ledger import alerts as alerts_mod

    today = datetime.date.today()
    with firm_context(senior.firm_id):
        base = firm_overview(senior)["clients"][0]
        whole = alerts_mod.client_alerts(client_record, base=base, today=today, include_money=True)
        shared = alerts_mod.client_alerts_shared(client_record, base=base, today=today, include_money=True)
        again = alerts_mod.client_alerts_shared(client_record, base=base, today=today, include_money=True)
    assert whole and shared == whole and again == whole


def test_a_change_under_one_client_costs_only_that_clients_checks_again(firm, client_record, statement, django_capture_on_commit_callbacks):
    # A second client, made before any request (a second tenant context cannot be opened once a request has set one).
    other = create_client(firm, "Second Client", datetime.date(2025, 4, 1))
    assert other.pk != client_record.pk
    admin = sign_in(member(firm, Role.FIRM_ADMIN, "per-client-admin@example.test").user)
    feed = f"{V1}/firm/alerts/"
    def count_get():
        with CaptureQueriesContext(connection) as queries:
            admin.get(feed)
        return len(queries)

    def change_under(client):
        with django_capture_on_commit_callbacks(execute=True):
            assert admin.post(f"{V1}/clients/{client.pk}/assistant/pause/").status_code == 200

    cold = count_get()
    repeat = count_get()
    change_under(other)  # the second client has no statement, so little of its own to check
    after_other = count_get()
    change_under(client_record)
    after_record = count_get()
    # A repeat costs the least. A change under a client costs the overview and that client's checks, so it is never cheaper to change the client with the books
    # than the empty one, and neither costs as much as the first time (which checks both clients).
    counts = {"cold": cold, "repeat": repeat, "after_other": after_other, "after_record": after_record}
    assert repeat < after_other <= after_record < cold, counts
