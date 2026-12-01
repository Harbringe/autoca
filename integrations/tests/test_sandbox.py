"""The Sandbox adapters against recorded-shape answers (no network, no database): what the provider's published reference says it returns."""

from __future__ import annotations

import json

import pytest

from integrations.gstportal.base import PortalError, PortalNotReady, PortalSessionExpired
from integrations.gstportal.sandbox import SandboxGstPortal
from integrations.gstverify.base import GstinLookupError, GstinNotFound
from integrations.gstverify.sandbox import SandboxGstinVerifier
from integrations.sandbox_client import SandboxClient, SandboxError

GSTIN = "27AAAPL1234C1ZE"


class Fake:
    """Stands in for ``SandboxClient.call``: returns queued answers (or raises them), remembers the calls."""

    def __init__(self, *answers):
        self.answers = list(answers)
        self.calls = []

    def __call__(self, method, path, **kwargs):
        self.calls.append((method, path, kwargs))
        answer = self.answers.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return answer


def verifier(*answers):
    v = SandboxGstinVerifier("key_test_x", "secret_test_x")
    v.client.call = Fake(*answers)
    return v


def portal(*answers):
    p = SandboxGstPortal("key_test_x", "secret_test_x")
    p.client.call = Fake(*answers)
    return p


def test_search_gstin_reads_the_portals_fields():
    reply = {"code": 200, "data": {"status_cd": "1", "data": {
        "lgnm": "RAVI TRADERS PRIVATE LIMITED", "tradeNam": "RAVI TRADERS", "sts": "Active", "dty": "Regular", "rgdt": "01/07/2017",
        "pradr": {"addr": {"bno": "12", "bnm": "Heera Plaza", "st": "MG Road", "loc": "Camp", "dst": "Pune", "stcd": "Maharashtra", "pncd": "411001"}},
    }}}
    v = verifier(reply)
    details = v.lookup(GSTIN)
    assert (details.legal_name, details.trade_name, details.status) == ("RAVI TRADERS PRIVATE LIMITED", "RAVI TRADERS", "Active")
    assert details.address == "12, Heera Plaza, MG Road, Camp, Pune" and details.pincode == "411001"
    assert v.client.call.calls[0][1] == "/gst/compliance/public/gstin/search"
    assert v.client.call.calls[0][2]["body"] == {"gstin": GSTIN}


def test_search_gstin_no_record_and_invalid_and_failure():
    with pytest.raises(GstinNotFound):
        verifier({"code": 200, "data": {"status_cd": "0", "error": {"error_cd": "FO8000", "message": "No records found"}}}).lookup(GSTIN)
    with pytest.raises(GstinNotFound):
        verifier(SandboxError("Invalid GSTIN pattern", status=422)).lookup(GSTIN)
    with pytest.raises(GstinLookupError):
        verifier(SandboxError("Could not reach Sandbox (URLError).")).lookup(GSTIN)
    with pytest.raises(GstinLookupError):
        verifier({"code": 200, "data": {"status_cd": "0", "error": {"error_cd": "X", "message": "boom"}}}).lookup(GSTIN)


def test_a_flat_error_from_the_live_service_is_read_not_lost():
    # Seen live 2026-11-30: data.error_cd and data.message sit directly in data, with no status_cd and no nested error.
    with pytest.raises(GstinLookupError, match=r"boom \[X1\]"):
        verifier({"code": 200, "data": {"error_cd": "X1", "message": "boom"}}).lookup(GSTIN)
    with pytest.raises(GstinNotFound):
        verifier({"code": 200, "data": {"error_cd": "FO8000", "message": "No records found"}}).lookup(GSTIN)
    with pytest.raises(PortalError, match="OTP server is down"):
        portal({"code": 200, "data": {"error_cd": "TEC4001", "message": "OTP server is down"}}).request_otp(GSTIN, "u")
    with pytest.raises(PortalSessionExpired):
        portal({"code": 200, "data": {"error_cd": "AUTH4033", "message": "Invalid Session"}}).refresh("T")


def test_otp_and_verify_follow_the_reference():
    p = portal({"code": 200, "data": {"status_cd": "1"}},
               {"code": 200, "data": {"status_cd": "1", "access_token": "TOKEN", "session_expiry": 1712947711000}})
    p.request_otp(GSTIN, "user@example.com")
    session = p.verify_otp(GSTIN, "user@example.com", "575757")
    otp_call, verify_call = p.client.call.calls
    assert otp_call[:2] == ("POST", "/gst/compliance/tax-payer/otp") and otp_call[2]["body"] == {"username": "user@example.com", "gstin": GSTIN}
    assert verify_call[1] == "/gst/compliance/tax-payer/otp/verify" and verify_call[2]["params"] == {"otp": "575757"}
    assert session.token == "TOKEN" and session.expires_at.year == 2024


def test_an_otp_keeps_its_leading_zero():
    p = portal({"code": 200, "data": {"status_cd": "1", "access_token": "TOKEN"}})
    p.verify_otp(GSTIN, "u", " 038747 ")
    assert p.client.call.calls[0][2]["params"] == {"otp": "038747"}


def test_every_portal_call_says_its_source():
    # The live service answers HTTP 400 "Missing required request parameters: [x-source]" without it.
    ok = {"code": 200, "data": {"status_cd": "1", "access_token": "T", "data": {}}}
    p = portal(ok, ok, ok, ok)
    p.request_otp(GSTIN, "u")
    p.verify_otp(GSTIN, "u", "123456")
    p.refresh("T")
    p.fetch_gstr2b("T", 2026, 9)
    assert [c[2]["headers"] for c in p.client.call.calls] == [{"x-source": "primary"}] * 4


def test_the_client_sends_extra_headers_beside_its_own(monkeypatch):
    client = SandboxClient("key_test_x", "secret_test_x")
    seen = {}
    monkeypatch.setattr(client, "_send", lambda method, path, *, headers, body=None, params=None: seen.update(headers) or {})
    client.call("POST", "/gst/compliance/tax-payer/otp", token="TAXPAYER", headers={"x-source": "primary", "authorization": "spoof"})
    assert seen == {"x-source": "primary", "authorization": "TAXPAYER", "x-api-key": "key_test_x"}


class SharedCache:
    """Stands in for Redis: one store for every 'process'."""

    def __init__(self):
        self.store = {}

    def get(self, key):
        return self.store.get(key)

    def add(self, key, value, timeout=None):
        return self.store.setdefault(key, value) == value


def test_every_process_uses_the_same_application_token(monkeypatch):
    # Sandbox ties an OTP to the application token that asked for it; a second process signing in on its own made the
    # verification fail with "Invalid Session" (three gunicorn workers on the server).
    shared = SharedCache()
    monkeypatch.setattr("integrations.sandbox_client._shared_cache", lambda: shared)
    issued = iter(["TOKEN-A", "TOKEN-B"])
    signins = []

    def fake_send(self, method, path, *, headers, body=None, params=None):
        signins.append(path)
        return {"data": {"access_token": next(issued)}}

    monkeypatch.setattr(SandboxClient, "_send", fake_send)
    first, second = SandboxClient("key_live_x", "secret_live_x", "https://api.sandbox.co.in"), SandboxClient("key_live_x", "secret_live_x", "https://api.sandbox.co.in")
    assert first.app_token() == second.app_token() == "TOKEN-A"
    assert signins == ["/authenticate"]
    # A different key or environment does not borrow the token.
    other = SandboxClient("key_test_x", "secret_test_x", "https://test-api.sandbox.co.in")
    assert other.app_token() == "TOKEN-B"


def test_two_processes_signing_in_at_once_settle_on_one_token(monkeypatch):
    shared = SharedCache()
    monkeypatch.setattr("integrations.sandbox_client._shared_cache", lambda: shared)
    client = SandboxClient("key_live_x", "secret_live_x")
    shared.store[client._cache_key()] = "WINNER"  # the other process stored its token while this one was signing in
    real_get = shared.get
    calls = {"n": 0}

    def get_after_first_miss(key):
        calls["n"] += 1
        return None if calls["n"] == 1 else real_get(key)

    shared.get = get_after_first_miss
    monkeypatch.setattr(SandboxClient, "_send", lambda self, *a, **k: {"data": {"access_token": "LOSER"}})
    assert client.app_token() == "WINNER"


def test_without_a_cache_the_token_is_kept_in_the_process(monkeypatch):
    monkeypatch.setattr("integrations.sandbox_client._shared_cache", lambda: None)
    signins = []
    monkeypatch.setattr(SandboxClient, "_send", lambda self, *a, **k: signins.append(1) or {"data": {"access_token": "T"}})
    client = SandboxClient("key_live_x", "secret_live_x")
    assert client.app_token() == client.app_token() == "T" and len(signins) == 1


def test_a_refused_otp_and_a_dead_session_are_told_apart():
    with pytest.raises(PortalError):
        portal({"code": 200, "data": {"status_cd": "0", "error": {"error_cd": "TEC4001", "message": "OTP server is down"}}}).request_otp(GSTIN, "u")
    with pytest.raises(PortalSessionExpired):
        portal({"code": 200, "data": {"status_cd": "0", "error": {"error_cd": "AUTH4033", "message": "Invalid Session"}}}).refresh("T")
    with pytest.raises(PortalError):
        portal().verify_otp(GSTIN, "u", "12ab")


def test_a_refusal_while_signing_in_is_the_providers_own_words_not_a_dead_session():
    with pytest.raises(PortalError) as refused:
        portal(SandboxError("API access is not enabled for this GSTIN", status=403)).request_otp(GSTIN, "u")
    assert not isinstance(refused.value, PortalSessionExpired) and "API access is not enabled" in str(refused.value)
    with pytest.raises(PortalError) as maxed:
        portal({"code": 200, "data": {"status_cd": "0", "error": {"error_cd": "AUTH403", "message": "Maximum sessions exceeded"}}}).request_otp(GSTIN, "u")
    assert not isinstance(maxed.value, PortalSessionExpired) and "Maximum sessions" in str(maxed.value)
    with pytest.raises(PortalSessionExpired):  # with the taxpayer's own token a 401 does mean the session ended
        portal(SandboxError("Unauthorized", status=401)).refresh("T")


def test_gstr2b_comes_back_in_the_shape_the_upload_reads():
    inner = {"gstin": GSTIN, "rtnprd": "092026", "docdata": {"b2b": [{"ctin": "29ABCPE1234F1ZA", "inv": [{"inum": "INV-1"}]}]}}
    p = portal({"code": 200, "data": {"status_cd": "1", "data": inner}})
    out = json.loads(p.fetch_gstr2b("T", 2026, 9))
    assert out == {"data": inner}
    method, path, kwargs = p.client.call.calls[0]
    assert (method, path, kwargs["token"]) == ("GET", "/gst/compliance/tax-payer/gstrs/gstr-2b/2026/09", "T")


def test_gstr2b_as_the_live_service_sends_it_one_level_deeper():
    # Seen live 2026-12-01: the return sits under data.data.data, beside a chksum, not under data.data as the reference shows.
    inner = {"gstin": GSTIN, "rtnprd": "092026", "docdata": {"b2b": [{"ctin": "29ABCPE1234F1ZA", "inv": [{"inum": "INV-1"}]}]}}
    p = portal({"code": 200, "data": {"status_cd": 1, "data": {"data": inner, "chksum": "abc"}}})
    assert json.loads(p.fetch_gstr2b("T", 2026, 9)) == {"data": inner}


def test_a_split_gstr2b_one_level_deeper_is_joined_too(monkeypatch):
    monkeypatch.setattr("integrations.gstportal.sandbox.time.sleep", lambda s: None)
    first = {"gstin": GSTIN, "rtnprd": "092026", "docdata": {"b2b": []}}
    page = lambda ctin: {"code": 200, "data": {"status_cd": 1, "data": {"data": {"docdata": {"b2b": [{"ctin": ctin, "inv": []}]}}}}}  # noqa: E731
    p = portal({"code": 200, "data": {"status_cd": "3", "data": {"data": {**first, "fc": 2}}}}, page("A"), page("B"))
    out = json.loads(p.fetch_gstr2b("T", 2026, 9))
    assert [s["ctin"] for s in out["data"]["docdata"]["b2b"]] == ["A", "B"]


def test_a_month_with_no_gstr2b_says_why_in_plain_words():
    refusal = {"code": 200, "data": {"status_cd": "0", "error": {"error_cd": "RET2B1018", "message": "GSTR2B form is not applicable for given return period"}}}
    with pytest.raises(PortalNotReady) as caught:
        portal(refusal).fetch_gstr2b("T", 2026, 10)
    text = str(caught.value)
    assert "October 2026" in text and "quarterly" in text


def test_a_split_gstr2b_is_joined_page_by_page(monkeypatch):
    monkeypatch.setattr("integrations.gstportal.sandbox.time.sleep", lambda s: None)
    first = {"gstin": GSTIN, "rtnprd": "092026", "docdata": {"b2b": []}}
    page = lambda ctin: {"code": 200, "data": {"status_cd": "1", "data": {"docdata": {"b2b": [{"ctin": ctin, "inv": []}]}}}}  # noqa: E731
    p = portal({"code": 200, "data": {"status_cd": "3", "fc": 2, "data": first}}, page("A"), page("B"))
    out = json.loads(p.fetch_gstr2b("T", 2026, 9))
    assert [s["ctin"] for s in out["data"]["docdata"]["b2b"]] == ["A", "B"]
    assert [c[2].get("params") for c in p.client.call.calls] == [None, {"file_number": 1}, {"file_number": 2}]


def test_not_generated_yet_is_its_own_error():
    with pytest.raises(PortalNotReady):
        portal({"code": 200, "data": {"status_cd": "0", "error": {"error_cd": "RET2B1023", "message": "GSTR-2B not available"}}}).fetch_gstr2b("T", 2026, 9)


def test_an_unconfigured_client_and_a_non_https_address_do_not_call_out():
    with pytest.raises(SandboxError):
        SandboxClient().call("GET", "/x", token="t")
    with pytest.raises(SandboxError):
        SandboxClient("k", "s", "http://example.test").call("GET", "/x", token="t")


def test_the_label_names_the_environment():
    assert SandboxGstinVerifier("k", "s", "https://api.sandbox.co.in").label == "Sandbox (live)"
    assert SandboxGstinVerifier("k", "s", "https://test-api.sandbox.co.in").label == "Sandbox (test)"
    assert SandboxGstinVerifier("k", "s").label == "Sandbox (test)"
