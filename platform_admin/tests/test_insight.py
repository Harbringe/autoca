import csv
import datetime
import io
import zipfile

import pytest
from django.utils import timezone

from core.db.session import firm_context
from core.models import Firm
from core.provisioning import create_client, create_firm
from documents.models import Document
from integrations.registry import get_storage
from platform_admin.models import AdminAction, FirmLog, Plan, Subscription, UsageDay
from usage.models import UsageEvent

pytestmark = pytest.mark.django_db


@pytest.fixture
def post(admin):
    return lambda path, **body: admin.post(f"/admin-api/{path}", body, format="json")


def worked(firm, days_ago, value):
    UsageDay.objects.create(target_firm=firm.pk, target_client=firm.pk, day=timezone.localdate() - datetime.timedelta(days=days_ago), measure="act.edit", value=value)


def test_a_new_firm_shows_the_steps_it_has_not_done(admin, firm):
    row = admin.get("/admin-api/health").json()["firms"][str(firm.pk)]
    assert [s["done"] for s in row["steps"]] == [False] * 4 and row["state"] == "watch" and "Has never been used" in row["reasons"]
    assert row["changes_before"] is None


def test_falling_use_is_said_only_when_there_is_a_past_to_compare(admin, firm):
    worked(firm, 57, 1)
    worked(firm, 40, 100)
    worked(firm, 2, 10)
    row = admin.get("/admin-api/health").json()["firms"][str(firm.pk)]
    assert (row["changes"], row["changes_before"]) == (10, 100) and any("90% less" in r for r in row["reasons"])
    assert row["state"] == "risk"


def test_income_counts_firms_on_a_plan_and_not_those_on_trial(admin, firm):
    plan = Plan.objects.create(name="Example", version=1, per_client_paise=100, minimum_paise=5_000)
    trying = create_firm("Example On Trial")
    with firm_context(trying.pk):
        Firm.objects.filter(pk=trying.pk).update(trial_ends_at=timezone.now() + datetime.timedelta(days=5))
    for f in (firm, trying):
        Subscription.objects.create(target_firm=f.pk, plan=plan)
    row = admin.get("/admin-api/income").json()
    assert (row["paying"], row["trials"], row["lost"], len(row["months"])) == (1, 1, 0, 12)


def test_an_alert_is_put_away_with_a_reason_and_only_that_one(admin, post, firm):
    UsageEvent.objects.create(purpose="CLASSIFY", model="unknown", priced=False, outcome="OK")
    with firm_context(firm.pk):
        Firm.objects.filter(pk=firm.pk).update(trial_ends_at=timezone.now() + datetime.timedelta(days=3))
    rows = admin.get("/admin-api/alerts").json()["alerts"]
    keys = [a["key"] for a in rows]
    unpriced = next(k for k in keys if k.startswith("unpriced:"))
    assert any(k.startswith("trial:") for k in keys)
    assert post("alerts", key=unpriced).status_code == 400
    assert post("alerts", key=unpriced, reason="new model, price asked for").status_code == 200
    assert [a["key"] for a in admin.get("/admin-api/alerts").json()["alerts"]] == [k for k in keys if k != unpriced]
    assert post("alerts", key="nothing", reason="x").status_code == 404
    assert AdminAction.objects.get(action="alert.dismiss").reason


def test_the_firm_log_keeps_problems_open_until_settled(admin, post, firm):
    assert post(f"firms/{firm.pk}/log", kind="shout", text="x").status_code == 400
    assert post(f"firms/{firm.pk}/log", kind="problem", text="").status_code == 400
    made = post(f"firms/{firm.pk}/log", kind="problem", text="Statement will not read").json()["id"]
    assert "1 open problem" in admin.get("/admin-api/health").json()["firms"][str(firm.pk)]["reasons"]
    assert post(f"firms/{firm.pk}/log/{made}/settle").status_code == 200
    assert post(f"firms/{firm.pk}/log/{made}/settle").status_code == 404
    assert admin.get(f"/admin-api/firms/{firm.pk}/log").json()["log"][0]["settled_at"] and FirmLog.objects.count() == 1


def test_an_export_holds_that_firms_data_and_no_one_elses(admin, post, firm, owner):
    other = create_firm("Second Example Firm")
    mine, theirs = create_client(firm, "=Mine", datetime.date(2026, 4, 1)), create_client(other, "Theirs", datetime.date(2026, 4, 1))
    key = get_storage().tenant_key(firm.pk, "example.txt")
    get_storage().put(key, b"example bytes")
    for f, c, k, sha in ((firm, mine, key, "1"), (firm, mine, get_storage().tenant_key(firm.pk, "gone"), "2"), (firm, mine, get_storage().tenant_key(other.pk, "x"), "3"),
                         (other, theirs, get_storage().tenant_key(other.pk, "x"), "4")):
        with firm_context(f.pk):
            Document.objects.create(firm=f, client=c, storage_key=k, sha256=sha * 64, original_filename="../a b.txt", byte_size=1)
    assert post(f"firms/{firm.pk}/export").status_code == 400
    answer = post(f"firms/{firm.pk}/export", reason="they asked")
    assert answer.status_code == 200 and "example-test-firm-" in answer["Content-Disposition"]
    archive = zipfile.ZipFile(io.BytesIO(b"".join(answer.streaming_content)))
    names = archive.namelist()
    everything = b"".join(archive.read(n) for n in names)
    assert b"Theirs" not in everything and str(theirs.pk).encode() not in everything and b"owner@example.test" in everything
    files = [n for n in names if n.startswith("files/")]
    assert len(files) == 1 and ".." not in files[0].split("/") and archive.read(files[0]) == b"example bytes"
    clients = list(csv.DictReader(io.StringIO(archive.read("tables/core_client.csv").decode("utf-8-sig"))))
    assert [c["name"] for c in clients] == ["'=Mine"]
    assert "could not be read" in archive.read("contents.txt").decode()
    heads = [archive.read(n).decode("utf-8-sig").splitlines()[0] for n in names if n.startswith("tables/")]
    assert not [h for h in heads if "token" in h or "password" in h or "_enc" in h]
    assert AdminAction.objects.get(action="firm.export").after == {"rows": AdminAction.objects.get(action="firm.export").after["rows"], "files": 1, "missing": 2}


def test_only_the_platform_owner_gets_in(owner, firm):
    from platform_admin.tests.conftest import sign_in

    http = sign_in(owner.user)
    for path in ("costs", "costs/bills", "income", "health", "alerts", f"firms/{firm.pk}/costs", f"firms/{firm.pk}/log"):
        assert http.get(f"/admin-api/{path}").status_code in (401, 403, 404)
    assert http.post(f"/admin-api/firms/{firm.pk}/export", {"reason": "x"}, format="json").status_code in (401, 403, 404)
