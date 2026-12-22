"""The support desk: who reaches what, what each side is shown, and what becomes of a ticket."""

import base64
import datetime
import io
import json
import re
import zipfile
from urllib.parse import parse_qs, urlsplit

import pytest
from django.contrib.sessions.models import Session
from django.core.files.uploadedfile import SimpleUploadedFile
from django.db import DatabaseError, transaction
from django.test import Client
from django.urls import URLPattern
from django.utils import timezone
from django_otp.oath import totp
from django_otp.plugins.otp_totp.models import TOTPDevice

from core.db.session import _apply, _apply_user, firm_context, no_firm_context, user_context
from core.models import AuditLog, FirmMembership, Job, Role, User
from core.provisioning import create_firm
from integrations.registry import get_storage
from platform_admin import files, meter, urls
from platform_admin.models import (
    AccountControl,
    SupportAgent,
    Ticket,
    TicketEntry,
    TicketFile,
    TicketPresence,
    UsageDay,
)
from platform_admin.tests.conftest import PASSWORD, member, sign_in

pytestmark = pytest.mark.django_db
DESK = "platform_admin.urls"


def forget():
    """A test is one transaction, so the last request's firm and person would linger and let the next one read what it should not."""
    _apply("", "default")
    _apply_user("", "default")


@pytest.fixture
def agent(db):
    user = User.objects.create_user(email="agent@example.test", password=PASSWORD, full_name="Example Agent")
    SupportAgent.objects.create(user=user)
    return user


@pytest.fixture
def in_firm(settings):
    """Calls the firm app, then puts the admin's settings back."""
    def call(who, method, path, shape="json", **data):
        settings.ROOT_URLCONF, before = "config.urls", settings.FIRMLESS_ACCESS
        settings.FIRMLESS_ACCESS = "superadmin.firmless.allow_firmless"
        try:
            return getattr(sign_in(who.user), method)(f"/api/v1/support/{path}", data or None, format=shape)
        finally:
            settings.ROOT_URLCONF, settings.FIRMLESS_ACCESS = DESK, before
            forget()
    return call


@pytest.fixture
def number(in_firm, staff):
    made = in_firm(staff, "post", "tickets/", subject="Cannot upload", topic="problem", text="It stops at the last page.")
    assert made.status_code == 201, made.content
    return made.json()["number"]


def act(who, path, **data):
    got = sign_in(who).post(f"/admin-api/support/tickets/{path}", data, format="json")
    forget()
    assert got.status_code == 200, got.content
    return got


def read(who, number):
    got = sign_in(who).get(f"/admin-api/support/tickets/{number}").json()
    forget()
    return got


# --- who gets in


def test_an_agent_reaches_the_support_pages_and_nothing_else(agent, firm, number):
    http, some = sign_in(agent), "11111111-1111-4111-8111-111111111111"
    fill = {"firm_id": firm.pk, "file_id": some, "number": number, "step": "enable"}
    allowed, refused = [], 0
    for p in urls.urlpatterns:
        assert isinstance(p, URLPattern)
        route = str(p.pattern).removeprefix("^").removesuffix("$")
        if not route.startswith("admin-api/"):
            continue
        for name in p.pattern.converters if hasattr(p.pattern, "converters") else ():
            conv = type(p.pattern.converters[name]).__name__
            route = route.replace(f"<{'int' if conv == 'IntConverter' else 'uuid'}:{name}>", str(fill.get(name, some)))
        if "(?P" in route:
            route = re.sub(r"\(\?P<step>([a-z-]+)[^)]*\)", r"\1", route)
            route = re.sub(r"\(\?P<(\w+)>[^)]*\)", lambda m: str(fill.get(m[1], some)), route)
        for method in ("get", "post"):
            status = getattr(http, method)(f"/{route}", **({"data": {}, "format": "json"} if method == "post" else {})).status_code
            if status == 403:
                refused += 1
            else:
                allowed.append(route)
    assert {r.split("/")[1] for r in allowed} == {"me", "support"} and refused > 90
    assert http.get("/admin-api/me").json()["role"] == "support"


def test_an_agent_needs_the_second_step_and_is_shut_out_the_moment_access_ends(agent, firm):
    assert sign_in(agent, second_step=False).get("/admin-api/support/tickets").status_code == 403
    http = sign_in(agent)
    assert http.get("/admin-api/support/tickets").status_code == 200
    SupportAgent.objects.filter(user=agent).update(is_active=False)
    assert http.get("/admin-api/support/tickets").status_code == 403
    SupportAgent.objects.filter(user=agent).update(is_active=True)
    with firm_context(firm.pk):
        FirmMembership.objects.create(firm=firm, user=agent, role=Role.STAFF)
    assert http.get("/admin-api/support/tickets").status_code == 403


def test_a_firms_own_account_is_not_let_into_the_desk(owner):
    assert sign_in(owner.user).get("/admin-api/support/tickets").status_code == 403
    assert Client().get("/admin-api/support/tickets").status_code == 401


def test_adding_an_agent_gives_a_link_they_choose_a_password_with(admin, operator):
    made = admin.post("/admin-api/agents", {"name": "New Agent", "email": "New@example.test"}, format="json").json()
    login = lambda pw: Client().post("/auth/login/", {"email": "new@example.test", "password": pw}, content_type="application/json").status_code  # noqa: E731
    assert login("") == 401
    # Opened in the owner's own browser too, where a session is already open.
    assert admin.post("/auth/reset/", {"token": made["token"], "password": PASSWORD}, format="json").status_code == 200
    assert login(PASSWORD) == 200
    assert Client().post("/auth/reset/", {"token": made["token"], "password": PASSWORD}, content_type="application/json").status_code == 400
    row = admin.get("/admin-api/agents").json()["agents"][0]
    assert row["joined"] and row["is_active"] and not row["two_step"]


def test_an_address_that_has_an_account_cannot_become_an_agent(admin, staff):
    got = admin.post("/admin-api/agents", {"name": "X", "email": "STAFF@example.test"}, format="json")
    assert got.status_code == 400 and not SupportAgent.objects.exists()


def test_turning_an_agent_off_signs_them_out_and_frees_their_tickets(admin, operator, agent, number):
    http = sign_in(agent)
    act(agent, f"{number}/change", assigned_to=str(agent.pk))
    assert admin.post(f"/admin-api/agents/{agent.pk}/disable", {}, format="json").status_code == 400  # no reason given
    assert admin.post(f"/admin-api/agents/{agent.pk}/disable", {"reason": "Left"}, format="json").status_code == 200
    assert http.get("/admin-api/me").status_code == 401
    seen = read(operator, number)
    assert seen["ticket"]["assigned_to"] is None and str(agent.pk) not in [p["id"] for p in seen["people"]]


# --- keeping firms apart


def test_a_firm_never_reads_or_answers_another_firms_ticket(in_firm, number):
    other = member(create_firm("Example Other Firm"), Role.FIRM_ADMIN, "other@example.test", owner=True)
    assert in_firm(other, "get", "tickets/").json()["tickets"] == []
    for method, path in (("get", ""), ("post", "reply/"), ("post", "resolve/")):
        assert in_firm(other, method, f"tickets/{number}/{path}", text="hello").status_code == 404


def test_the_database_itself_keeps_tickets_and_notes_apart(firm, agent, staff, number):
    other = create_firm("Example Other Firm")
    act(agent, f"{number}/reply", text="Private thought", note=True)
    with firm_context(other.pk):
        assert not Ticket.objects.exists() and not TicketEntry.objects.exists()
        with pytest.raises(DatabaseError), transaction.atomic():
            TicketEntry.objects.create(ticket_id=number, target_firm=firm.pk, kind="reply", from_firm=True, author=staff.user_id, author_name="x", text="x")
    with firm_context(firm.pk):
        assert [e.kind for e in TicketEntry.objects.all()] == ["reply"]
        with pytest.raises(DatabaseError), transaction.atomic():  # nor speak as support
            TicketEntry.objects.create(ticket_id=number, target_firm=firm.pk, kind="reply", author=staff.user_id, author_name="x", text="x")
    with no_firm_context():
        with user_context(agent.pk):
            assert TicketEntry.objects.count() == 2
        with user_context(staff.user_id):
            assert not Ticket.objects.exists()


def test_a_person_sees_their_own_tickets_and_an_administrator_the_firms(in_firm, firm, owner, number):
    colleague = member(firm, Role.READ_ONLY, "colleague@example.test")
    assert in_firm(colleague, "get", "tickets/").json()["tickets"] == []
    assert in_firm(colleague, "get", f"tickets/{number}/").status_code == 404
    assert [t["number"] for t in in_firm(owner, "get", "tickets/").json()["tickets"]] == [number]
    assert in_firm(colleague, "post", "tickets/", subject="Mine", topic="question", text="Hello").status_code == 201


def test_a_firm_made_read_only_can_still_ask_for_help(in_firm, firm, staff):
    AccountControl.objects.create(target_firm=firm.pk, state="read_only")
    assert in_firm(staff, "post", "tickets/", subject="Why?", topic="billing", text="We paid.").status_code == 201


# --- what becomes of a ticket


def test_a_ticket_goes_back_and_forth(in_firm, agent, staff, number):
    row = read(agent, number)["ticket"]
    assert (row["state"], row["priority"], row["firm_name"], row["from_email"]) == ("open", "normal", "Example Test Firm", "staff@example.test")
    act(agent, f"{number}/reply", text="Which bank?")
    row = read(agent, number)["ticket"]
    assert row["state"] == "waiting" and row["waiting_since"] is None and row["first_reply_at"]
    assert row["assigned_to"] == str(agent.pk)  # whoever answers first has it

    assert in_firm(staff, "get", "tickets/").json()["tickets"][0]["unread"] is True
    seen = in_firm(staff, "get", f"tickets/{number}/").json()
    assert [(e["who"], e["from_firm"]) for e in seen["entries"]] == [("staff@example.test", True), ("Example Agent", False)]
    assert in_firm(staff, "get", "tickets/").json()["tickets"][0]["unread"] is False

    in_firm(staff, "post", f"tickets/{number}/reply/", text="The usual one")
    waiting = read(agent, number)["ticket"]["waiting_since"]
    in_firm(staff, "post", f"tickets/{number}/reply/", text="Any news?")
    assert read(agent, number)["ticket"]["waiting_since"] == waiting  # chasing does not put them to the back

    act(agent, f"{number}/reply", text="Fixed", then="resolved")
    assert read(agent, number)["ticket"]["state"] == "resolved"
    in_firm(staff, "post", f"tickets/{number}/reply/", text="It is back")
    got = read(agent, number)
    assert got["ticket"]["state"] == "open" and got["ticket"]["resolved_at"] is None
    assert [e["text"] for e in got["entries"] if e["kind"] == "state"] == ["Resolved", "Reopened"]
    in_firm(staff, "post", f"tickets/{number}/resolve/")
    assert read(agent, number)["ticket"]["state"] == "resolved"


def test_notes_and_who_has_it_are_never_shown_to_the_firm(in_firm, agent, operator, staff, number):
    before = in_firm(staff, "get", f"tickets/{number}/").json()
    act(agent, f"{number}/reply", text="SECRET-NOTE", note=True)
    act(operator, f"{number}/change", assigned_to=str(agent.pk), priority="high", state="waiting")
    after = in_firm(staff, "get", f"tickets/{number}/")
    assert {k: v for k, v in after.json().items() if k != "state"} == {k: v for k, v in before.items() if k != "state"}
    assert "SECRET-NOTE" not in after.content.decode() and "agent@" not in after.content.decode()
    assert [e["text"] for e in read(agent, number)["entries"]][1:] == ["SECRET-NOTE", "Assigned it to Example Agent", "Priority: normal to high", "Marked as waiting for the firm"]


def test_the_story_of_a_ticket_cannot_be_rewritten(agent, number):
    with user_context(agent.pk):
        for change in (lambda q: q.update(text="edited"), lambda q: q.delete()):
            with pytest.raises(DatabaseError), transaction.atomic():
                change(TicketEntry.objects.filter(ticket_id=number))


def test_a_ticket_can_only_be_given_to_someone_on_the_desk(agent, staff, number):
    http = sign_in(agent)
    for data in ({"assigned_to": str(staff.user_id)}, {"priority": "whenever"}, {"state": "gone"}):
        assert http.post(f"/admin-api/support/tickets/{number}/change", data, format="json").status_code == 400
    assert http.get("/admin-api/support/tickets/1").status_code == 404


def test_the_list_counts_answers_and_can_be_kept_to_one_firm(agent, firm, number):
    act(agent, f"{number}/reply", text="Done", then="resolved")
    http = sign_in(agent)
    got = http.get(f"/admin-api/support/tickets?firm={firm.pk}").json()
    assert got["resolved_30d"] == {str(agent.pk): 1} and got["first_reply_seconds"] is not None and len(got["tickets"]) == 1
    assert http.get("/admin-api/support/tickets?firm=11111111-1111-4111-8111-111111111111").json()["tickets"] == []


def test_home_says_when_a_ticket_is_left_waiting(admin, operator, agent, in_firm, staff, number):
    found = lambda: [a["title"] for a in admin.get("/admin-api/alerts").json()["alerts"] if a["key"].startswith("ticket:")]  # noqa: E731
    assert found() == []
    in_firm(staff, "post", "tickets/", subject="Stuck", topic="problem", text="Cannot work", stuck=True)
    assert found() == ["Urgent ticket, nobody on it"]
    with user_context(operator.pk):
        Ticket.objects.filter(pk=number).update(waiting_since=timezone.now() - datetime.timedelta(hours=30))
    assert sorted(found()) == ["Ticket waiting over a day", "Urgent ticket, nobody on it"]
    act(agent, f"{number}/reply", text="Looking now")
    assert found() == ["Urgent ticket, nobody on it"]


def test_a_firms_export_holds_its_tickets_without_our_notes_or_anyone_elses(admin, agent, firm, staff, in_firm, number):
    other = member(create_firm("Example Other Firm"), Role.FIRM_ADMIN, "other@example.test", owner=True)
    in_firm(other, "post", "tickets/", subject="THEIRS", topic="question", text="THEIRS")
    act(agent, f"{number}/reply", text="SECRET-NOTE", note=True)
    act(agent, f"{number}/reply", text="Which bank?")
    in_firm(staff, "post", f"tickets/{number}/reply/", "multipart", files=[sent("shot.png", PNG)])
    answer = admin.post(f"/admin-api/firms/{firm.pk}/export", {"reason": "they asked"}, format="json")
    held = zipfile.ZipFile(io.BytesIO(b"".join(answer.streaming_content)))
    words = held.read("tables/platform_ticket.csv").decode() + held.read("tables/platform_ticket_entry.csv").decode()
    assert [n for n in held.namelist() if n.startswith("files/support/") and n.endswith("-shot.png")]
    assert "Cannot upload" in words and "Which bank?" in words
    assert "SECRET-NOTE" not in words and "THEIRS" not in words and str(agent.pk) not in held.read("tables/platform_ticket.csv").decode()


def test_a_password_alone_cannot_put_a_new_authenticator_in_place_of_the_old_one(agent):
    TOTPDevice.objects.create(user=agent, name="theirs", confirmed=True)
    http = Client()
    assert http.post("/auth/login/", {"email": agent.email, "password": PASSWORD}, content_type="application/json").json()["mfa"] == "verify"
    made = http.post("/auth/mfa/setup/", {}, content_type="application/json", HTTP_ACCEPT="application/json").json()
    key = base64.b32decode(parse_qs(urlsplit(made["provisioningUri"]).query)["secret"][0])
    answer = http.post("/auth/mfa/verify/", {"token": f"{totp(key):06d}"}, content_type="application/json", HTTP_ACCEPT="application/json")
    assert answer.status_code == 401 and http.get("/admin-api/me").status_code == 403


# --- live, files and details


PNG = b"\x89PNG\r\n\x1a\n" + b"0" * 40
WEBM = b"\x1aE\xdf\xa3\x01\x00\x00\x00\x00\x00\x00\x1fB\x86\x81\x01B\x82\x84webm" + bytes(range(256)) * 20


def sent(name, data):
    return SimpleUploadedFile(name, data, content_type="text/html")  # whatever the sender claims


def live(in_firm, who, number, doing=""):
    return in_firm(who, "get", f"tickets/{number}/live/?doing={doing}").json()


def test_each_side_sees_the_other_arrive_write_and_answer(in_firm, agent, staff, number):
    http = sign_in(agent)
    def desk(doing=""):
        got = http.get(f"/admin-api/support/tickets/{number}/live?doing={doing}").json()
        forget()
        return got
    first = live(in_firm, staff, number, "here")
    assert first["here"] is None and desk("typing")["here"] == "staff@example.test"
    now = live(in_firm, staff, number, "typing")
    assert (now["here"], now["typing"], now["stamp"]) == ("Example Agent", True, first["stamp"])
    before = desk()
    assert before["typing"] is True
    in_firm(staff, "post", f"tickets/{number}/reply/", text="Hello?")
    after = desk()
    assert after["stamp"] != before["stamp"] and after["typing"] is False  # sent, so no longer writing
    act(agent, f"{number}/reply", text="SECRET-NOTE", note=True)
    assert live(in_firm, staff, number)["stamp"].split(":")[0] == after["stamp"].split(":")[0]  # a note is not news to the firm
    act(agent, f"{number}/reply", text="Here")
    assert live(in_firm, staff, number)["stamp"].split(":")[1] == "waiting"
    unread = desk()["stamp"]
    in_firm(staff, "get", f"tickets/{number}/")
    assert desk()["stamp"] != unread  # they have read it


def test_a_page_asking_by_itself_does_not_keep_a_session_alive(agent, number, settings):
    settings.SESSION_SAVE_EVERY_REQUEST, settings.SESSION_COOKIE_AGE = True, 1800
    http = sign_in(agent)
    key = http.session.session_key
    early = timezone.now() + datetime.timedelta(minutes=5)
    ends = lambda: Session.objects.get(pk=key).expire_date  # noqa: E731
    Session.objects.filter(pk=key).update(expire_date=early)
    for path in ("pulse", f"tickets/{number}/live", f"tickets/{number}", "tickets"):
        assert http.get(f"/admin-api/support/{path}?quiet=1").status_code == 200
    assert ends() == early
    http.get("/admin-api/support/pulse")
    assert ends() > early


def test_files_go_both_ways_and_a_notes_files_stay_with_us(in_firm, firm, agent, staff, owner, number):
    colleague = member(firm, Role.STAFF, "colleague@example.test")
    stranger = member(create_firm("Example Other Firm"), Role.FIRM_ADMIN, "other@example.test", owner=True)
    assert in_firm(staff, "post", f"tickets/{number}/reply/", "multipart", files=[sent("shot.png", PNG), sent("screen.webm", WEBM)]).status_code == 200
    http = sign_in(agent)
    assert http.post(f"/admin-api/support/tickets/{number}/reply", {"text": "note", "note": "true", "files": [sent("SECRET.png", PNG)]}, format="multipart").status_code == 200
    assert http.post(f"/admin-api/support/tickets/{number}/reply", {"text": "x", "note": "yes"}, format="multipart").status_code == 400
    forget()
    seen = in_firm(staff, "get", f"tickets/{number}/")
    assert "SECRET" not in seen.content.decode()
    picture, video = seen.json()["entries"][1]["files"]
    assert (picture["name"], picture["kind"], video["kind"]) == ("shot.png", "image", "video")
    hidden = next(f for e in read(agent, number)["entries"] for f in e["files"] if e["kind"] == "note")["id"]
    for who, file, status in ((staff, picture, 200), (owner, picture, 200), (colleague, picture, 404), (stranger, picture, 404), (staff, {"id": hidden}, 404)):
        got = in_firm(who, "get", f"tickets/{number}/files/{file['id']}/")
        assert got.status_code == status, (who.user.email, status)
    got = http.get(f"/admin-api/support/tickets/{number}/files/{video['id']}", HTTP_RANGE="bytes=10-19")
    assert (got.status_code, got.content, got["Content-Range"]) == (206, WEBM[10:20], f"bytes 10-19/{len(WEBM)}")
    assert got["Content-Type"] == "video/webm" and "sandbox" in got["Content-Security-Policy"]
    assert http.get(f"/admin-api/support/tickets/{number}/files/{video['id']}", HTTP_RANGE="bytes=999999-").status_code == 416
    forget()
    with firm_context(firm.pk):
        assert not TicketFile.objects.filter(pk=hidden).exists() and TicketFile.objects.count() == 2
        with pytest.raises(DatabaseError), transaction.atomic():
            TicketFile.objects.all().update(name="edited")
    with firm_context(stranger.firm_id):
        assert not TicketFile.objects.exists() and not TicketPresence.objects.exists()


@pytest.mark.parametrize(("name", "data", "said"), [
    ("page.png", b"<html><script>alert(1)</script>", "cannot be sent"), ("a.svg", b"<svg onload='x'/>", "cannot be sent"),
    ("a.exe", b"MZ\x90\x00" + b"\x00" * 50, "cannot be sent"), ("photo.heic", b"\x00\x00\x00\x18ftypheic" + b"0" * 40, "JPG or PNG"),
    ("big.png", PNG + b"0" * (10 * 1024 * 1024), "too large"), ("none.png", b"", "empty")], ids=["html", "svg", "exe", "heic", "big", "empty"])
def test_a_file_that_is_not_what_it_says_is_refused_and_nothing_is_kept(in_firm, staff, agent, number, name, data, said):
    got = in_firm(staff, "post", f"tickets/{number}/reply/", "multipart", text="see this", files=[sent("ok.png", PNG), sent(name, data)])
    assert got.status_code == 400 and said in got.json()["detail"]
    assert len(read(agent, number)["entries"]) == 1


def test_a_page_sent_as_text_is_only_ever_downloaded(in_firm, staff, number):
    in_firm(staff, "post", f"tickets/{number}/reply/", "multipart", files=[sent("a.txt", b"<script>alert(1)</script>")])
    file = in_firm(staff, "get", f"tickets/{number}/").json()["entries"][-1]["files"][0]
    got = in_firm(staff, "get", f"tickets/{number}/files/{file['id']}/")
    assert got["Content-Disposition"].startswith("attachment") and got["Content-Type"] == "text/plain" and got["X-Content-Type-Options"] == "nosniff"


def test_stored_files_are_taken_out_again_when_the_message_fails(in_firm, staff, number, monkeypatch):
    gone = []
    monkeypatch.setattr(type(get_storage()), "delete", lambda self, key: gone.append(key))
    monkeypatch.setattr("platform_admin.tickets.firm_reply", lambda *a, **k: (_ for _ in ()).throw(ValueError("no")))
    assert in_firm(staff, "post", f"tickets/{number}/reply/", "multipart", files=[sent("ok.png", PNG)]).status_code == 500
    assert len(gone) == 1 and gone[0].startswith(f"firms/{staff.firm_id}/support/")


def test_a_ticket_carries_what_support_needs_and_nothing_about_colleagues(in_firm, firm, staff, owner, agent):
    with firm_context(firm.pk):
        for who, path in ((staff, "/api/v1/clients/1/upload/?name=PRIVATE"), (owner, "/api/v1/COLLEAGUE/")):
            AuditLog.objects.create(firm=firm, user=who.user, method="POST", path=path, status_code=422, request_id="req-1")
            Job.objects.create(firm=firm, created_by=who.user, kind="statement.ingest" if who is staff else "COLLEAGUE", status="FAILED", error_code="balance_chain_broken",
                               message="Reading PRIVATE name.pdf", error="PRIVATE ACCOUNT 12345: could not read page 14. Balance PRIVATE at Row 30.")
    said = {"steps": "Pressed upload", "often": "Every time", "page": "/clients/1/bank?name=PRIVATE", "browser": "B" * 900, "unknown": "PRIVATE",
            "failures": [{"at": "now", "method": "POST", "path": "/api/x?q=PRIVATE", "status": 422, "code": "nope", "id": "req-2", "detail": "PRIVATE"}, "bad"], "trail": ["/a", 7]}
    before = UsageDay.objects.filter(measure__startswith="act.").count()
    for data in (said, json.dumps(said)):
        shape = "json" if isinstance(data, dict) else "multipart"
        made = in_firm(staff, "post", "tickets/", shape, subject="Upload", topic="problem", text="Fails", details=data)
        assert made.status_code == 201, made.content
        got = read(agent, made.json()["number"])["details"]
        assert got["page"] == "/clients/1/bank" and got["often"] == "Every time" and len(got["browser"]) == 400 and got["trail"] == ["/a"]
        assert got["failures"] == [{"at": "now", "method": "POST", "path": "/api/x", "status": "422", "code": "nope", "id": "req-2"}]
        assert got["found"]["role"] and [r["path"] for r in got["found"]["refused"]] == ["/api/v1/clients/1/upload/"]
        assert [(j["code"], j["place"], j["file"]) for j in got["found"]["jobs"]] == [("balance_chain_broken", "page 14, row 30", "pdf")]
        assert "12345" not in str(got)
        assert "PRIVATE" not in str(got) and "COLLEAGUE" not in str(got)
    meter.flush(force=True)
    assert UsageDay.objects.filter(measure__startswith="act.").count() == before  # asking for help is never billed


def test_the_files_of_one_message_are_limited_together_before_any_is_read(monkeypatch, firm):
    monkeypatch.setattr(files, "MESSAGE_BYTES", 100)
    monkeypatch.setattr(files, "_checked", lambda upload: pytest.fail("read"))
    with pytest.raises(files.Unfit, match="too large together"), files.stored(firm.pk, [sent("a.png", PNG), sent("b.png", PNG), sent("c.png", PNG)]):
        pass
