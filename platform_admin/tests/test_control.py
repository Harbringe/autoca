"""What the owner sets is what the firm app does: checked by calling the firm app itself, not only the admin."""

import datetime
from contextlib import contextmanager

import pytest
from django.db import DatabaseError, transaction
from django.utils import timezone

from core.db.session import firm_context
from core.jobqueue import ranked_firms
from core.models import Job
from core.provisioning import create_firm
from platform_admin import control
from platform_admin.models import AccountControl, AdminAction
from platform_admin.tests.conftest import sign_in

pytestmark = pytest.mark.django_db


@pytest.fixture
def firm_app(settings):
    @contextmanager
    def switch():
        was = settings.ROOT_URLCONF
        settings.ROOT_URLCONF = "config.urls"
        yield
        settings.ROOT_URLCONF = was
    return switch


def limit(admin, firm, **body):
    return admin.post(f"/admin-api/firms/{firm.pk}/access", {"state": "read_only", "reason": "unpaid", **body}, format="json")


NEW = {"name": "Example Client", "fy_start": "2026-04-01"}


def test_a_read_only_firm_can_look_but_not_change_and_is_told_why(admin, firm, owner, firm_app):
    http = sign_in(owner.user)
    assert limit(admin, firm, message="Please settle the invoice").status_code == 200
    with firm_app():
        assert http.get("/api/v1/clients/").status_code == 200
        refused = http.post("/api/v1/clients/", NEW, format="json")
        assert (refused.status_code, refused.json()["code"], refused.json()["detail"]) == (403, "firm_read_only", "Please settle the invoice")
        assert http.get("/api/v1/me/").json()["notices"] == ["Please settle the invoice"]
        assert http.post("/auth/logout/").status_code == 200
    assert AdminAction.objects.get().action == "firm.access"
    assert admin.get("/admin-api/firms").json()["firms"][0]["read_only"] is True


def test_lifting_it_lets_the_firm_work_again(admin, firm, owner, firm_app):
    limit(admin, firm)
    assert limit(admin, firm, state="active").status_code == 200
    with firm_app():
        http = sign_in(owner.user)
        assert http.post("/api/v1/clients/", NEW, format="json").status_code == 201
        assert http.get("/api/v1/me/").json()["notices"] == []


def test_it_ends_by_itself_after_its_last_day(firm):
    today = timezone.localdate()
    AccountControl.objects.create(target_firm=firm.pk, state="read_only", until=today)
    assert control.restriction(firm.pk)
    AccountControl.objects.create(target_firm=firm.pk, state="read_only", until=today - datetime.timedelta(days=1))
    assert control.restriction(firm.pk) is None and control.paused_firms() == set()


def test_one_firms_restriction_does_not_touch_another(admin, firm, owner):
    other = create_firm("Another Test Firm")
    limit(admin, firm)
    assert control.restriction(other.pk) is None
    assert control.paused_firms() == {str(firm.pk)}


def test_a_read_only_firms_queued_work_waits_and_then_runs(admin, firm, owner):
    with firm_context(firm.pk):
        Job.objects.create(firm=firm, kind="statement", staged_at=timezone.now())
    assert ranked_firms(["statement"]) == [firm.pk]
    limit(admin, firm)
    assert ranked_firms(["statement"]) == []
    limit(admin, firm, state="active")
    assert ranked_firms(["statement"]) == [firm.pk]


@pytest.mark.parametrize("body", [{"reason": ""}, {"state": "blocked"}, {"until": "2020-01-01"}, {"until": "soon"}])
def test_access_is_refused_without_a_reason_or_with_nonsense(admin, firm, body):
    assert limit(admin, firm, **body).status_code == 400
    assert not AccountControl.objects.exists() and not AdminAction.objects.exists()


def test_the_history_of_access_cannot_be_edited(firm):
    row = AccountControl.objects.create(target_firm=firm.pk, state="read_only")
    with pytest.raises(DatabaseError), transaction.atomic():
        AccountControl.objects.filter(pk=row.pk).update(state="active")


def test_an_announcement_reaches_the_chosen_firm_until_it_is_ended(admin, firm, owner, firm_app):
    other = create_firm("Another Test Firm")
    day = timezone.localdate().isoformat()
    mine = admin.post("/admin-api/notices", {"message": "For you", "firm_id": str(firm.pk), "until": day}, format="json").json()["id"]
    admin.post("/admin-api/notices", {"message": "For them", "firm_id": str(other.pk), "until": day}, format="json")
    admin.post("/admin-api/notices", {"message": "For everyone", "until": day}, format="json")
    http = sign_in(owner.user)
    with firm_app():
        assert http.get("/api/v1/me/").json()["notices"] == ["For you", "For everyone"]
    assert admin.post(f"/admin-api/notices/{mine}/end").status_code == 200
    with firm_app():
        assert http.get("/api/v1/me/").json()["notices"] == ["For everyone"]
    assert admin.post("/admin-api/notices", {"message": "x", "until": "2020-01-01"}, format="json").status_code == 400


def test_ending_a_firms_sessions_signs_its_people_out(admin, firm, owner, firm_app):
    http = sign_in(owner.user)
    assert admin.post(f"/admin-api/firms/{firm.pk}/end-sessions", {"reason": "lost laptop"}, format="json").json() == {"ended": 1}
    with firm_app():
        assert http.get("/api/v1/me/").status_code in (401, 403)
    assert admin.get("/admin-api/me").status_code == 200


def test_the_private_note_never_reaches_the_firm(admin, firm, owner, firm_app):
    assert admin.post(f"/admin-api/firms/{firm.pk}/note", {"text": "Pays late"}, format="json").status_code == 200
    assert admin.get(f"/admin-api/firms/{firm.pk}").json()["note"] == "Pays late"
    assert "Pays late" not in str(AdminAction.objects.values_list("after", flat=True))
    with firm_app():
        assert "Pays late" not in sign_in(owner.user).get("/api/v1/me/").content.decode()


def test_security_and_system_answer_with_counts_only(admin, firm, owner):
    sign_in(owner.user)
    page = admin.get("/admin-api/security").json()
    assert page["people"][0]["role"] == "OWNER" and page["people"][0]["sessions"] == 1 and page["operators"][0]["two_step"] is True
    state = admin.get("/admin-api/system").json()
    assert state["database_bytes"] > 0 and state["jobs"]["waiting"] == 0


def test_the_new_endpoints_are_the_owners_alone(owner):
    http = sign_in(owner.user)
    for path in ("billing", "ledger", "business", "notices", "security", "system"):
        assert http.get(f"/admin-api/{path}").status_code == 403


def test_a_request_is_described_in_words():
    from platform_admin.phrases import phrase
    client = "11111111-1111-1111-1111-111111111111"
    assert phrase("POST", f"/api/v1/clients/{client}/statements/upload/") == "Statement upload"
    assert phrase("POST", f"/api/v1/clients/{client}/parties/") == "Added to party"
    assert phrase("DELETE", f"/api/v1/clients/{client}/gst/runs/{client}/") == "Removed from GST run"
    assert phrase("POST", "/no/such/") == ""


def test_the_assistant_skips_a_read_only_firm_and_no_other(firm, monkeypatch):
    from types import SimpleNamespace

    from classify.management.commands import run_assistant

    other = create_firm("Another Firm")
    AccountControl.objects.create(target_firm=firm.pk, state="read_only", message="")
    read = []
    monkeypatch.setattr(run_assistant, "firm_ids", lambda: [firm.pk, other.pk])
    monkeypatch.setattr(run_assistant, "clients_waiting", lambda firm_id: [SimpleNamespace(firm_id=firm_id)])

    def one_batch(client):
        read.append(client.firm_id)
        return SimpleNamespace(processed=1, state="done", reason="")

    monkeypatch.setattr(run_assistant, "process_next_batch", one_batch)

    assert run_assistant.tick() == 1
    assert read == [other.pk]
