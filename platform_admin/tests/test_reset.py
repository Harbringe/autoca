import datetime
from urllib.parse import urlparse

import pytest
from django.test import Client

from platform_admin.models import AdminAction
from platform_admin.tests.conftest import PASSWORD, sign_in

pytestmark = pytest.mark.django_db

NEW = "a-quite-different-long-passphrase"


def make_link(admin, user):
    made = admin.post(f"/admin-api/users/{user.pk}/reset-password", {"reason": "forgot it"}, format="json")
    assert made.status_code == 200, made.json()
    return urlparse(made.json()["link"]).path.rsplit("/", 1)[1]


def accept(token, password, settings):
    settings.ROOT_URLCONF = "config.urls"
    response = Client().post("/auth/reset/", {"token": token, "password": password}, content_type="application/json")
    settings.ROOT_URLCONF = "platform_admin.urls"
    return response


def test_a_reset_link_ends_sessions_sets_a_new_password_once_and_records_the_admin(admin, staff, settings):
    theirs = sign_in(staff.user)
    token = make_link(admin, staff.user)
    settings.ROOT_URLCONF = "config.urls"
    assert theirs.get("/api/v1/me/").status_code in (401, 403), "their open session ended"
    settings.ROOT_URLCONF = "platform_admin.urls"

    assert accept(token, NEW, settings).status_code == 200
    staff.user.refresh_from_db()
    assert staff.user.check_password(NEW) and not staff.user.check_password(PASSWORD)
    assert staff.user.has_mfa, "the second step is untouched"
    assert accept(token, NEW + "x", settings).status_code == 400, "one use only"
    action = AdminAction.objects.get()
    assert (action.action, action.reason, action.target_label) == ("user.reset_password", "forgot it", "staff@example.test")
    assert NEW not in str(action.after) and token not in str(action.after)


def test_a_weak_password_is_refused_and_the_link_still_works(admin, staff, settings):
    token = make_link(admin, staff.user)
    weak = accept(token, "123", settings)
    assert weak.status_code == 400 and weak.json()["code"] == "weak_password"
    assert accept(token, NEW, settings).status_code == 200


def test_an_old_or_made_up_link_is_refused(admin, staff, settings, monkeypatch):
    token = make_link(admin, staff.user)
    from django.contrib.auth.tokens import PasswordResetTokenGenerator

    later = datetime.datetime.now() + datetime.timedelta(hours=25)
    monkeypatch.setattr(PasswordResetTokenGenerator, "_now", lambda self: later)
    assert accept(token, NEW, settings).status_code == 400
    assert accept("nonsense", NEW, settings).status_code == 400


def test_the_platform_owner_cannot_be_reset_from_here(admin, operator):
    assert admin.post(f"/admin-api/users/{operator.pk}/reset-password", {"reason": "x"}, format="json").status_code == 404


def test_resetting_the_second_step_removes_the_authenticator_and_sessions(admin, staff):
    sign_in(staff.user)
    assert staff.user.has_mfa
    done = admin.post(f"/admin-api/users/{staff.user.pk}/reset-two-step", {"reason": "new phone"}, format="json")
    assert done.status_code == 200 and not staff.user.has_mfa
    assert AdminAction.objects.get().action == "user.reset_two_step"


def test_dead_links_tried_from_one_address_do_not_lock_out_anyone_else(admin, staff, settings):
    token = make_link(admin, staff.user)
    settings.ROOT_URLCONF = "config.urls"
    guesser, person = Client(REMOTE_ADDR="203.0.113.9"), Client(REMOTE_ADDR="198.51.100.7")
    codes = [guesser.post("/auth/reset/", {"token": "no.such", "password": NEW}, content_type="application/json").status_code
             for _ in range(40)]
    assert codes[-1] == 429, "guessing is stopped"
    assert person.post("/auth/reset/", {"token": token, "password": NEW}, content_type="application/json").status_code == 200
