import pytest
from django.db import DatabaseError, transaction
from django.test import Client
from django.urls import Resolver404, resolve

from platform_admin.models import AdminAction
from platform_admin.tests.conftest import PASSWORD, sign_in

pytestmark = pytest.mark.django_db


def test_nobody_but_the_signed_in_owner_with_the_second_step_gets_in(operator, owner):
    assert Client().get("/admin-api/firms").status_code == 401
    assert sign_in(owner.user).get("/admin-api/firms").status_code == 403
    half = sign_in(operator, second_step=False).get("/admin-api/firms")
    assert half.status_code == 403 and half.json()["code"] in ("mfa_required", "mfa_enrolment_required")
    assert sign_in(operator).get("/admin-api/me").json() == {"email": "operator@example.test"}


def test_the_second_step_is_required_even_with_the_local_switch_that_turns_it_off(operator, settings):
    settings.DEBUG = True
    settings.MFA_DISABLED = True
    assert sign_in(operator, second_step=False).get("/admin-api/firms").status_code == 403


def test_a_firm_account_cannot_sign_in_to_the_admin_and_is_told_no_more_than_a_wrong_password(operator, owner):
    refused = Client().post("/auth/login/", {"email": "owner@example.test", "password": PASSWORD}, content_type="application/json")
    wrong = Client().post("/auth/login/", {"email": "nobody@example.test", "password": "x"}, content_type="application/json")
    assert refused.status_code == wrong.status_code == 401
    assert refused.json() == wrong.json()
    ok = Client().post("/auth/login/", {"email": "operator@example.test", "password": PASSWORD}, content_type="application/json")
    assert ok.status_code == 200 and ok.json()["mfa"] in ("setup", "verify")


def test_the_firm_app_has_no_route_to_the_admin():
    with pytest.raises(Resolver404):
        resolve("/admin-api/firms", urlconf="config.urls")


def test_an_admin_action_cannot_be_changed_or_removed(operator):
    row = AdminAction.objects.create(actor_id=operator.pk, actor_email=operator.email, action="firm.disable", target_label="x")
    for change in (lambda: AdminAction.objects.filter(pk=row.pk).update(reason="edited"),
                   lambda: AdminAction.objects.filter(pk=row.pk).delete()):
        with pytest.raises(DatabaseError), transaction.atomic():
            change()
    assert AdminAction.objects.get(pk=row.pk).reason == ""


def test_the_admin_keeps_its_own_cookie_names_so_it_cannot_overwrite_the_firm_apps(settings):
    assert settings.CSRF_COOKIE_NAME == "autoca_admin_csrftoken"
