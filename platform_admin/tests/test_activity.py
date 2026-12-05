import pytest

from core.provisioning import create_firm

pytestmark = pytest.mark.django_db


def test_activity_lists_admin_actions_and_can_be_narrowed_to_a_firm_or_words(admin, firm, owner, staff):
    other = create_firm("Other Example Firm")
    admin.post(f"/admin-api/firms/{firm.pk}/disable", {"reason": "unpaid invoice", "message": "m"}, format="json")
    admin.post(f"/admin-api/firms/{other.pk}/disable", {"reason": "trial over", "message": "m"}, format="json")
    everything = admin.get("/admin-api/activity").json()
    assert len(everything["actions"]) == 2 and "requests" in everything
    mine = admin.get(f"/admin-api/activity?firm={firm.pk}").json()["actions"]
    assert [a["reason"] for a in mine] == ["unpaid invoice"]
    assert [a["reason"] for a in admin.get("/admin-api/activity?q=trial").json()["actions"]] == ["trial over"]
    assert admin.get("/admin-api/activity?firm=not-an-id").status_code == 400
