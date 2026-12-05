import pytest

from core.db.session import firm_context
from core.models import FirmMembership, Role
from core.provisioning import create_firm
from platform_admin.models import AdminAction
from platform_admin.tests.conftest import member
from teams.models import Invite

pytestmark = pytest.mark.django_db


def post(admin, firm, path, body=None):
    return admin.post(f"/admin-api/firms/{firm.pk}/{path}", body or {}, format="json")


def membership(firm, pk):
    with firm_context(firm.pk):
        return FirmMembership.objects.filter(pk=pk).first()


def test_inviting_gives_a_link_once_and_it_can_be_reissued_or_revoked(admin, firm, owner):
    made = post(admin, firm, "invites", {"email": "new@example.test", "full_name": "New Person", "role": Role.STAFF})
    assert made.status_code == 201 and f"/invite/{firm.pk}." in made.json()["link"]
    with firm_context(firm.pk):
        invite = Invite.objects.get()
    again = post(admin, firm, f"invites/{invite.pk}/reissue")
    assert again.status_code == 200 and again.json()["link"] != made.json()["link"]
    with firm_context(firm.pk):
        live = Invite.objects.get(revoked_at__isnull=True)
    assert post(admin, firm, f"invites/{live.pk}/revoke").status_code == 200
    with firm_context(firm.pk):
        assert not Invite.objects.filter(revoked_at__isnull=True).exists()


def test_role_disable_enable_and_remove(admin, firm, owner, staff):
    assert post(admin, firm, f"members/{staff.pk}/role", {"role": Role.READ_ONLY, "reason": "reviewing only"}).status_code == 200
    assert membership(firm, staff.pk).role == Role.READ_ONLY
    assert post(admin, firm, f"members/{staff.pk}/disable", {"reason": "left"}).status_code == 200
    assert membership(firm, staff.pk).is_active is False
    assert post(admin, firm, f"members/{staff.pk}/enable", {"reason": "back"}).status_code == 200
    assert membership(firm, staff.pk).is_active is True
    assert post(admin, firm, f"members/{staff.pk}/remove", {"reason": "duplicate"}).status_code == 200
    assert membership(firm, staff.pk) is None
    assert [a.action for a in AdminAction.objects.order_by("at")] == ["member.role", "member.disable", "member.enable", "member.remove"]


@pytest.mark.parametrize("step, body", [("remove", {"reason": "x"}), ("disable", {"reason": "x"}), ("role", {"role": Role.STAFF, "reason": "x"})])
def test_the_firms_owner_is_protected_and_a_refusal_records_nothing(admin, firm, owner, step, body):
    refused = post(admin, firm, f"members/{owner.pk}/{step}", body)
    assert refused.status_code == 400 and "owner" in refused.json()["detail"].lower()
    assert membership(firm, owner.pk).is_active and membership(firm, owner.pk).role == Role.FIRM_ADMIN
    assert not AdminAction.objects.exists()


def test_a_person_named_under_the_wrong_firm_is_not_found(admin, firm, staff):
    other = create_firm("Other Example Firm")
    member(other, Role.FIRM_ADMIN, "other@example.test", owner=True)
    assert post(admin, other, f"members/{staff.pk}/remove", {"reason": "x"}).status_code == 404
    assert membership(firm, staff.pk) is not None


def test_the_people_list_covers_every_firm(admin, firm, owner, staff):
    other = create_firm("Other Example Firm")
    member(other, Role.FIRM_ADMIN, "other@example.test", owner=True)
    people = admin.get("/admin-api/people").json()["people"]
    assert {(p["email"], p["firm_name"]) for p in people} >= {
        ("staff@example.test", "Example Test Firm"), ("other@example.test", "Other Example Firm")}


def test_nobody_else_can_be_invited_before_the_firm_has_an_owner_and_the_refusal_says_why(admin, firm):
    refused = post(admin, firm, "invites", {"email": "early@example.test", "role": Role.STAFF})
    assert refused.status_code == 400 and "owner" in refused.json()["detail"].lower()
    assert "accept" in refused.json()["detail"].lower()
    assert not AdminAction.objects.exists()


def test_a_firm_whose_owner_invitation_was_cancelled_can_have_its_owner_invited_again(admin):
    firm_id = admin.post("/admin-api/firms", {"name": "Stranded Example Co", "owner_email": "first@example.test"}, format="json").json()["id"]
    with firm_context(firm_id):
        pending = Invite.objects.get()
    assert admin.post(f"/admin-api/firms/{firm_id}/invites/{pending.pk}/revoke", {}, format="json").status_code == 200
    again = admin.post(f"/admin-api/firms/{firm_id}/invites", {"email": "second@example.test", "role": "OWNER"}, format="json")
    assert again.status_code == 201 and f"/invite/{firm_id}." in again.json()["link"]
    with firm_context(firm_id):
        assert Invite.objects.get(revoked_at__isnull=True).make_owner is True


def test_a_role_change_needs_a_reason(admin, firm, owner, staff):
    refused = post(admin, firm, f"members/{staff.pk}/role", {"role": Role.READ_ONLY})
    assert refused.status_code == 400 and membership(firm, staff.pk).role == Role.STAFF
