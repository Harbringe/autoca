"""What the old Django admin did that this one has to do before it can be switched off."""

import datetime

import pytest
from django_otp.plugins.otp_totp.models import TOTPDevice

from core.provisioning import create_client
from platform_admin.models import AdminAction
from teams import service

pytestmark = pytest.mark.django_db


def save_limits(admin, firm, **body):
    return admin.post(f"/admin-api/firms/{firm.pk}/limits", body, format="json")


def test_limits_and_the_trial_date_are_saved_with_a_reason(admin, firm, owner):
    done = save_limits(admin, firm, max_members=5, max_clients=20, trial_ends_on="2026-12-31", reason="agreed on the phone")
    assert done.status_code == 200, done.json()
    limits = service.platform_firm_limits(firm.pk)
    assert (limits["max_members"], limits["max_clients"]) == (5, 20)
    assert limits["trial_ends_at"].astimezone(datetime.UTC).date() == datetime.date(2026, 12, 31)
    shown = admin.get(f"/admin-api/firms/{firm.pk}").json()["limits"]
    assert shown == {"max_members": 5, "max_clients": 20, "trial_ends_on": "2026-12-31"}
    action = AdminAction.objects.get()
    assert (action.action, action.reason) == ("firm.limits", "agreed on the phone")


def test_empty_limits_mean_no_limit_and_the_message_to_a_disabled_firm_is_kept(admin, firm, owner):
    admin.post(f"/admin-api/firms/{firm.pk}/disable", {"reason": "x", "message": "Call us"}, format="json")
    assert save_limits(admin, firm, max_members=None, max_clients="", trial_ends_on="", reason="r").status_code == 200
    page = admin.get(f"/admin-api/firms/{firm.pk}").json()
    assert page["limits"] == {"max_members": None, "max_clients": None, "trial_ends_on": None}
    assert page["firm"]["suspended_message"] == "Call us"


@pytest.mark.parametrize("body", [{"max_members": 0}, {"max_clients": -1}, {"max_members": "many"}, {"trial_ends_on": "31/12/2026"}])
def test_a_limit_that_makes_no_sense_is_refused_and_nothing_is_recorded(admin, firm, owner, body):
    assert save_limits(admin, firm, reason="r", **body).status_code == 400
    assert not AdminAction.objects.exists()


def test_the_firm_page_lists_its_clients_and_who_has_the_second_step(admin, firm, owner, staff):
    create_client(firm, "Example Client One", datetime.date(2026, 4, 1))
    TOTPDevice.objects.create(user=owner.user, name="d", confirmed=True)
    page = admin.get(f"/admin-api/firms/{firm.pk}").json()
    assert [c["name"] for c in page["clients"]] == ["Example Client One"]
    assert {p["email"]: p["two_step"] for p in page["people"]} == {"owner@example.test": True, "staff@example.test": False}
    everyone = admin.get("/admin-api/people").json()["people"]
    assert {p["email"]: p["two_step"] for p in everyone}["owner@example.test"] is True


def test_the_jobs_list_answers(admin, firm):
    assert admin.get("/admin-api/jobs").json() == {"jobs": []}
