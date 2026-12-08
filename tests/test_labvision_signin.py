"""v9.6: the hub keeps each person's own LabVision sign-in for their hub
session (web_auth + labvision_session), in process on test_web_auth's bare
Flask app (never ``import app``). LabCore/LabVision is tests/labcore_stub.py.

* a password or card sign-in keeps LabVision's token, server-side only;
* the break-glass has none;
* sign-out, revoke (one, by name, by method), a new sign-in in the same
  browser, expiry (found by the gate or by the refresher's sweep) drop it,
  and sign-out ends it at LabVision too;
* ``POST /api/labvision/sign-in`` (password or card) refreshes it without
  touching the hub session, behind the same throttle and https rule;
* the token never reaches a response, a cookie the hub sets, or a log line.
"""
from __future__ import annotations

import logging
import sys
import time
from pathlib import Path

import pytest

TESTS = Path(__file__).resolve().parent
for _p in (TESTS.parent, TESTS):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

pytest.importorskip("flask")

import labvision_session as lvs  # noqa: E402
import store  # noqa: E402
import web_auth  # noqa: E402
from test_web_auth import (ADMIN_PW, LAN, LOCAL, env, get, login, post, set_admin,  # noqa: E402,F401
                           tunnel)


@pytest.fixture(autouse=True)
def _clean():
    lvs.clear()
    yield
    lvs.clear()


def _sid(env, name="Ryan C"):
    rows = [r for r in store.web_sessions.list_active(db=env["db"]) if r["name"] == name]
    assert len(rows) == 1, rows
    return rows[0]["id"]


def _eventually(fn, timeout=3.0):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if fn():
            return True
        time.sleep(0.02)
    return fn()


def _all_text(resp) -> str:
    return resp.get_data(as_text=True) + " ".join(f"{k}: {v}" for k, v in resp.headers.items())


# ── kept at sign-in ─────────────────────────────────────────────────────────

def test_a_password_sign_in_keeps_the_labvision_session(env):
    r = login(env["client"])
    assert r.status_code == 200
    cred = lvs.get(_sid(env))
    assert cred is not None and cred.name == "Ryan C" and cred.origin == env["stub"].url
    assert env["stub"].sessions[cred.token] == "Ryan C"
    assert cred.token not in _all_text(r)                 # never to the browser


def test_a_card_sign_in_keeps_it_too(env):
    r = post(env["client"], "/api/login/card", {"code": "CARD-0042"})
    assert r.status_code == 200
    cred = lvs.get(_sid(env))
    assert cred is not None and env["stub"].sessions[cred.token] == "Ryan C"
    assert cred.token not in _all_text(r)


def test_the_break_glass_has_none(env):
    set_admin(env)
    assert post(env["client"], "/api/login/admin", {"password": ADMIN_PW}).status_code == 200
    assert lvs.held_count() == 0


def test_an_older_labcore_with_no_session_still_signs_in(env):
    env["stub"].mode = "no-token"
    assert login(env["client"]).status_code == 200
    assert lvs.held_count() == 0


def test_the_session_answer_never_carries_it(env):
    c = env["client"]
    login(c)
    tok = lvs.get(_sid(env)).token
    r = get(c, "/api/session")
    assert r.status_code == 200 and tok not in _all_text(r)


# ── dropped with the hub session ────────────────────────────────────────────

def test_sign_out_drops_it_and_ends_it_at_labvision(env):
    c = env["client"]
    login(c)
    sid = _sid(env)
    tok = lvs.get(sid).token
    assert post(c, "/api/logout").status_code == 200
    assert lvs.get(sid) is None
    assert _eventually(lambda: tok not in env["stub"].sessions)


def test_revoke_drops_it(env):
    login(env["client"])
    sid = _sid(env)
    assert web_auth.revoke(sid)
    assert lvs.get(sid) is None


def test_revoke_by_name_drops_every_one(env):
    a, b = env["app"].test_client(), env["app"].test_client()
    login(a)
    login(b, environ={"REMOTE_ADDR": "10.0.0.26"})
    assert lvs.held_count() == 2
    web_auth.revoke_name("ryan c")
    assert lvs.held_count() == 0


def test_revoke_by_method_drops_them(env):
    login(env["client"])
    web_auth.revoke_method("password")
    assert lvs.held_count() == 0


def test_a_new_sign_in_in_the_same_browser_drops_the_old_one(env):
    c = env["client"]
    login(c)
    first = _sid(env)
    login(c, "jane doe", "labpass-2")
    assert lvs.get(first) is None
    assert lvs.get(_sid(env, "Jane Doe")).name == "Jane Doe"


def test_expiry_found_by_the_gate_drops_it(env, monkeypatch):
    c = env["client"]
    login(c)
    sid = _sid(env)
    base = web_auth._clock()
    web_auth.clear_cache()
    monkeypatch.setattr(web_auth, "_clock", lambda: base + 12 * 3600 + 5)
    assert get(c, "/api/session").status_code == 401
    assert lvs.get(sid) is None


def test_the_sweep_drops_a_session_that_ended_while_nobody_looked(env, monkeypatch):
    login(env["client"])
    other = env["app"].test_client()
    login(other, "jane doe", "labpass-2", environ={"REMOTE_ADDR": "10.0.0.27"})
    ryan, jane = _sid(env), _sid(env, "Jane Doe")
    store.web_sessions.revoke(ryan, db=env["db"])         # behind web_auth's back
    assert web_auth.sweep_labvision() == 1
    assert lvs.get(ryan) is None and lvs.get(jane) is not None
    base = web_auth._clock()
    monkeypatch.setattr(web_auth, "_clock", lambda: base + 14 * 86400 + 1)
    assert web_auth.sweep_labvision() == 1
    assert lvs.held_count() == 0


def test_the_refresher_runs_the_sweep(env, monkeypatch):
    calls = []
    monkeypatch.setattr(web_auth, "sweep_labvision", lambda: calls.append(1) or 0)
    monkeypatch.setattr(web_auth, "TOUCH_SECONDS", 0.01)
    monkeypatch.setattr(web_auth, "_refresher", None)
    web_auth._ensure_refresher()
    assert _eventually(lambda: len(calls) >= 1)


# ── the inline sign-in ──────────────────────────────────────────────────────

def test_inline_sign_in_needs_a_hub_session(env):
    r = post(env["client"], "/api/labvision/sign-in", {"username": "ryan c", "password": "labpass-1"})
    assert r.status_code == 401 and r.get_json()["login_required"] is True


def test_inline_sign_in_refreshes_it_without_touching_the_hub_session(env):
    c = env["client"]
    login(c)
    sid = _sid(env)
    old = lvs.get(sid).token
    env["stub"].expire()                                   # LabVision ended it
    r = post(c, "/api/labvision/sign-in", {"username": "ryan c", "password": "labpass-1"})
    assert r.status_code == 200, r.get_json()
    assert r.get_json() == {"ok": True, "name": "Ryan C"}
    cred = lvs.get(sid)
    assert cred.token != old and env["stub"].sessions[cred.token] == "Ryan C"
    assert cred.token not in _all_text(r)
    assert not any(h.startswith(("gc_session", "__Host-gc_session"))
                   for h in r.headers.getlist("Set-Cookie"))     # the hub session is the same one
    assert _sid(env) == sid and get(c, "/api/session").status_code == 200


def test_inline_sign_in_for_the_break_glass(env):
    set_admin(env)
    c = env["client"]
    assert post(c, "/api/login/admin", {"password": ADMIN_PW}).status_code == 200
    sid = _sid(env, web_auth.ADMIN_NAME)
    r = post(c, "/api/labvision/sign-in", {"code": "CARD-0042"})
    assert r.status_code == 200 and r.get_json()["name"] == "Ryan C"
    assert lvs.get(sid).name == "Ryan C"
    assert get(c, "/api/session").get_json()["name"] == web_auth.ADMIN_NAME


@pytest.mark.parametrize("body,status,words", [
    ({"username": "ryan c", "password": "nope"}, 401, "Wrong username or password."),
    ({"code": "CARD-9999"}, 401, "Card not recognised."),
    ({"username": "ryan c"}, 400, "Enter your LabLink username and password, or tap your card."),
    ({}, 400, "Enter your LabLink username and password, or tap your card."),
])
def test_inline_sign_in_refusals(env, body, status, words):
    c = env["client"]
    login(c)
    held = lvs.get(_sid(env))
    r = post(c, "/api/labvision/sign-in", body)
    assert r.status_code == status and r.get_json()["error"] == words
    assert lvs.get(_sid(env)) is held                      # a failure keeps what was there


def test_inline_sign_in_when_labvision_is_down(env):
    c = env["client"]
    login(c)
    env["stub"].mode = "500"
    r = post(c, "/api/labvision/sign-in", {"username": "ryan c", "password": "labpass-1"})
    assert r.status_code == 503
    assert r.get_json()["error"] == "LabVision can't be reached. Try again in a minute."


def test_inline_sign_in_is_throttled_like_the_sign_in_page(env):
    c = env["client"]
    login(c)
    codes = [post(c, "/api/labvision/sign-in", {"username": "ryan c", "password": "x"}).status_code
             for _ in range(6)]
    assert codes[:5] == [401] * 5 and codes[5] == 429


def test_inline_sign_in_through_the_tunnel_needs_https(env):
    c = env["client"]
    r = login(c, environ=LOCAL, headers=tunnel(Origin="https://gc.asaplabs.net"))
    tok = r.headers.getlist("Set-Cookie")[0].split(";")[0].split("=", 1)[1]
    hdrs = dict(tunnel(proto="http"), Cookie=f"__Host-gc_session={tok}")
    r = post(c, "/api/labvision/sign-in", {"username": "ryan c", "password": "labpass-1"},
             environ=LOCAL, headers=hdrs)
    assert r.status_code in (308, 403)


def test_inline_sign_in_is_json_only(env):
    c = env["client"]
    login(c)
    r = c.post("/api/labvision/sign-in", data="username=ryan", environ_base=LAN,
               headers={"Content-Type": "application/x-www-form-urlencoded"})
    assert r.status_code in (400, 415)


# ── logs ────────────────────────────────────────────────────────────────────

def test_no_token_password_or_card_in_any_log_line(env, caplog):
    caplog.set_level(logging.DEBUG)
    c = env["client"]
    login(c)
    post(c, "/api/labvision/sign-in", {"code": "CARD-0042"})
    post(c, "/api/labvision/sign-in", {"username": "ryan c", "password": "labpass-1"})
    post(c, "/api/labvision/sign-in", {"username": "ryan c", "password": "wrong-pw-xyz"})
    tokens = set(env["stub"].sessions)
    post(c, "/api/logout")
    web_auth.sweep_labvision()
    text = "\n".join(r.getMessage() for r in caplog.records)
    assert "LabVision sign-in" in text                     # it is logged, by name
    for secret in tokens | {"labpass-1", "wrong-pw-xyz", "CARD-0042"}:
        assert secret not in text



# ── review fixes: the LabVision sign-in is the person's own; never a device's ──

def test_inline_sign_in_must_be_the_hub_sessions_person(env):
    c = env["client"]
    login(c, "jane doe", "labpass-2")
    sid = _sid(env, "Jane Doe")
    before = set(env["stub"].sessions)
    r = post(c, "/api/labvision/sign-in", {"username": "ryan c", "password": "labpass-1"})
    assert r.status_code == 403
    assert r.get_json()["error"] == "Sign in to LabVision as Jane Doe, or sign out of the hub first."
    assert lvs.get(sid).name == "Jane Doe"                 # her own is kept
    minted = set(env["stub"].sessions) - before
    assert _eventually(lambda: not (set(env["stub"].sessions) & minted))   # Ryan's new one ended
    r = post(c, "/api/labvision/sign-in", {"code": "CARD-0042"})          # Ryan's card, too
    assert r.status_code == 403
    # her own account, any letter case, is fine
    assert post(c, "/api/labvision/sign-in", {"username": "JANE DOE", "password": "labpass-2"}).status_code == 200


@pytest.mark.parametrize("path,body", [
    ("/api/login", {"username": "DEVKEY-wallboard-0001", "password": "anything"}),
    ("/api/login", {"username": "someone", "password": "DEVKEY-wallboard-0001"}),
    ("/api/login/card", {"code": "DEVKEY-wallboard-0001"}),
])
def test_a_device_key_never_signs_in_to_the_hub(env, path, body):
    r = post(env["client"], path, body)
    assert r.status_code == 403
    assert r.get_json()["error"] == "That is a device key. Sign in with your own LabLink account."
    assert store.web_sessions.list_active(db=env["db"]) == []
    assert lvs.held_count() == 0
    assert _eventually(lambda: not any(u.startswith("Device:") for u in env["stub"].sessions.values()))


def test_a_device_key_never_becomes_a_labvision_sign_in(env):
    set_admin(env)
    c = env["client"]
    assert post(c, "/api/login/admin", {"password": ADMIN_PW}).status_code == 200
    r = post(c, "/api/labvision/sign-in", {"code": "DEVKEY-wallboard-0001"})
    assert r.status_code == 403
    assert r.get_json()["error"] == "That is a device key. Sign in with your own LabLink account."
    assert lvs.held_count() == 0



def test_labcores_device_flag_alone_is_refused(env):
    """v10.1: LabCore's own `device: true` is refused even under a name that doesn't say so."""
    env["stub"].device_prefix = ""
    r = post(env["client"], "/api/login", {"username": "DEVKEY-wallboard-0001", "password": "x"})
    assert r.status_code == 403 and r.get_json()["error"] == web_auth.DEVICE_KEY
    assert store.web_sessions.list_active(db=env["db"]) == []
