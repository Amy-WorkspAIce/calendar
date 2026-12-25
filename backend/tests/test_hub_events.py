"""Invites suggest people as you type, and role changes reach open sessions (AMY-159,
AMY-199)."""

import time
import uuid

from amy_common.identity import sign_token

from tests.conftest import SECRET, person


def event(name: str, **claims) -> dict:
    body = {"kind": "account-changed", "name": name, "aud": "calendar", "sub": name,
            "jti": uuid.uuid4().hex, "exp": time.time() + 60, **claims}  # fmt: skip
    return {"token": sign_token(SECRET, body)}


def test_invites_suggest_people(client):
    alex = person(client, "alex", "admin")
    person(client, "alma")
    person(client, "sam")
    r = client.get("/api/people/suggest?q=al", headers=alex)
    assert r.status_code == 200
    assert [p["username"] for p in r.json()["people"]] == ["alex", "alma"]
    assert client.get("/api/people/suggest?q=al").status_code == 401


def test_a_password_reset_ends_open_sessions(client):
    sam = person(client, "sam")
    assert client.get("/api/people/suggest?q=s", headers=sam).status_code == 200
    r = client.post("/api/auth/hub/account-changed", json=event("sam", sign_out=True))
    assert r.status_code == 200
    assert client.get("/api/people/suggest?q=s", headers=sam).status_code == 401
