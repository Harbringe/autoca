"""A signed-in platform owner, a firm, and a client that speaks to the admin's own URLs.

The firm app's tests run on ``config.urls``; these switch to the admin's URLconf and its extra settings, which is exactly what
``config.settings.admin`` does when the admin is served.
"""

from __future__ import annotations

import pytest
from django_otp.plugins.otp_totp.models import TOTPDevice
from rest_framework.test import APIClient

from core.db.session import firm_context
from core.models import FirmMembership, Role, User
from core.provisioning import create_firm
from platform_admin import meter
from platform_admin.conf import overlay
from platform_admin.models import UsageDay

PASSWORD = "correct-horse-battery-staple"


@pytest.fixture(autouse=True)
def admin_urls(settings):
    for name, value in overlay(settings.API_PATH_PREFIXES).items():
        setattr(settings, name, value)


@pytest.fixture(autouse=True)
def no_counts_left_over(db):
    """The meter keeps counts in memory between requests, and background work saves them from its own connection, so another
    test's counts can be waiting or already saved when this one begins."""
    meter.reset()
    UsageDay.objects.all().delete()
    yield
    meter.reset()


def sign_in(user, *, second_step: bool = True) -> APIClient:
    http = APIClient()
    http.force_login(user)
    if second_step:
        device, _ = TOTPDevice.objects.get_or_create(user=user, name="test", confirmed=True)
        session = http.session
        session["otp_device_id"] = device.persistent_id
        session.save()
    return http


def member(firm, role=Role.STAFF, email=None, owner=False) -> FirmMembership:
    user = User.objects.create_user(email=email or f"{role.lower()}@example.test", password=PASSWORD)
    with firm_context(firm.pk):
        return FirmMembership.objects.create(
            firm=firm, user=user, role=role, is_owner=owner, scope_all_clients=role == Role.FIRM_ADMIN
        )


@pytest.fixture
def operator(db):
    return User.objects.create_user(email="operator@example.test", password=PASSWORD, is_superuser=True, is_staff=True)


@pytest.fixture
def admin(operator):
    return sign_in(operator)


@pytest.fixture
def firm(db):
    return create_firm("Example Test Firm")


@pytest.fixture
def owner(firm):
    return member(firm, Role.FIRM_ADMIN, "owner@example.test", owner=True)


@pytest.fixture
def staff(firm, owner):
    return member(firm, Role.STAFF, "staff@example.test")
