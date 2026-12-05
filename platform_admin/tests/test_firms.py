import pytest

from core.db.session import firm_context
from core.models import Firm
from platform_admin.models import AdminAction
from platform_admin.tests.conftest import sign_in
from teams.models import Invite

pytestmark = pytest.mark.django_db


def test_creating_a_firm_invites_its_owner_and_gives_the_link_once(admin):
    made = admin.post("/admin-api/firms", {"name": "Added Co", "owner_email": "olive@added.test", "owner_name": "Olive"}, format="json")
    assert made.status_code == 201, made.json()
    firm_id = made.json()["id"]
    assert made.json()["link"].startswith("http") and f"/invite/{firm_id}." in made.json()["link"]
    with firm_context(firm_id):
        assert Invite.objects.get().make_owner is True
    action = AdminAction.objects.get()
    assert (action.action, action.target_label, str(action.target_firm)) == ("firm.create", "Added Co", firm_id)


def test_a_firm_needs_a_name_and_a_real_email_and_nothing_is_left_behind_when_refused(admin):
    for body in ({"name": " x ", "owner_email": "a@b.test"}, {"name": "Fine Name", "owner_email": "not-an-email"}):
        refused = admin.post("/admin-api/firms", body, format="json")
        assert refused.status_code == 400 and refused.json()["detail"]
    assert not AdminAction.objects.exists()
    assert "Fine Name" not in [f["name"] for f in admin.get("/admin-api/firms").json()["firms"]]


def test_the_list_and_the_firm_page_show_directory_facts(admin, firm, staff):
    listed = admin.get("/admin-api/firms").json()["firms"]
    row = next(f for f in listed if f["id"] == str(firm.pk))
    assert (row["name"], row["is_active"], row["people"]) == ("Example Test Firm", True, 2)
    page = admin.get(f"/admin-api/firms/{firm.pk}").json()
    assert {p["email"] for p in page["people"]} == {"owner@example.test", "staff@example.test"}
    assert page["firm"]["name"] == "Example Test Firm" and "onboarding" in page and page["invites"] == []
    assert admin.get("/admin-api/firms/00000000-0000-0000-0000-000000000000").status_code == 404


def test_disabling_needs_a_reason_stops_the_firms_people_with_the_message_and_enabling_lets_them_back(admin, firm, staff, settings):
    assert admin.post(f"/admin-api/firms/{firm.pk}/disable", {"message": "x"}, format="json").status_code == 400
    done = admin.post(f"/admin-api/firms/{firm.pk}/disable", {"reason": "unpaid", "message": "Please contact us."}, format="json")
    assert done.status_code == 200, done.json()

    settings.ROOT_URLCONF = "config.urls"
    theirs = sign_in(staff.user).get("/api/v1/me/")
    assert theirs.status_code == 403 and theirs.json() == {"code": "firm_inactive", "detail": "Please contact us."}

    settings.ROOT_URLCONF = "platform_admin.urls"
    assert admin.post(f"/admin-api/firms/{firm.pk}/enable", {"reason": "paid"}, format="json").status_code == 200
    with firm_context(firm.pk):
        assert Firm.objects.get(pk=firm.pk).is_active
    settings.ROOT_URLCONF = "config.urls"
    assert sign_in(staff.user).get("/api/v1/me/").status_code == 200
    assert [a.action for a in AdminAction.objects.order_by("at")] == ["firm.disable", "firm.enable"]
    assert AdminAction.objects.order_by("at").first().reason == "unpaid"
