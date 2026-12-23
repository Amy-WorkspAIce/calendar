import hashlib
import time

import pytest
from amy_common.identity import sign_token
from fastapi.testclient import TestClient

from app.config import Settings
from app.main import create_app

AUTH = {"Authorization": "Bearer test-key"}
SECRET = "hub-secret"


@pytest.fixture
def client(tmp_path):
    settings = Settings(
        data_dir=tmp_path,
        api_key="test-key",
        hub_secret=SECRET,
        static_dir=tmp_path / "no-static",
        reminders=False,
    )
    with TestClient(create_app(settings)) as c:
        yield c


def person(client, name: str, role: str = "member") -> dict:
    """A signed-in session for an account (the first admin becomes the install's owner)."""
    claims = {
        "name": name,
        "role": role,
        "aud": "calendar",
        "jti": f"{name}-{time.time()}",
        "exp": time.time() + 60,
    }
    r = client.post("/api/auth/hub", json={"token": sign_token(SECRET, claims)})
    assert r.status_code == 200, r.text
    return {"Authorization": f"Bearer {r.json()['session']}"}


def access(name: str, role: str = "member") -> dict:
    """A hub access token, as the AI Platform sends when Amy works for someone."""
    now = int(time.time())
    claims = {"kind": "access", "name": name, "role": role, "aud": "calendar", "iat": now,
              "exp": now + 300}  # fmt: skip
    return {"Authorization": f"Bearer {sign_token(SECRET, claims)}"}


def bot(client, name: str, scopes: list[str], sponsor: str | None = None) -> dict:
    """A hub service account with these scopes."""
    key = "amy_" + hashlib.sha256(name.encode()).hexdigest()[:40]
    body = {
        "name": name,
        "key_hash": hashlib.sha256(key.encode()).hexdigest(),
        "grants": {"scopes": scopes},
        "sponsor": sponsor,
    }
    r = client.put(f"/api/service-accounts/hub/{name}", json=body, headers=AUTH)
    assert r.status_code == 200, r.text
    return {"Authorization": f"Bearer {key}"}


class Mcp:
    def __init__(self, client: TestClient, headers: dict):
        self.client = client
        self.headers = headers

    def call(self, tool: str, **arguments) -> tuple[str, bool]:
        body = {"jsonrpc": "2.0", "id": 1, "method": "tools/call",
                "params": {"name": tool, "arguments": arguments}}  # fmt: skip
        resp = self.client.post("/mcp", json=body, headers=self.headers)
        assert resp.status_code == 200, resp.text
        result = resp.json()["result"]
        return result["content"][0]["text"], result["isError"]

    def names(self) -> set[str]:
        body = {"jsonrpc": "2.0", "id": 1, "method": "tools/list", "params": {}}
        resp = self.client.post("/mcp", json=body, headers=self.headers)
        return {t["name"] for t in resp.json()["result"]["tools"]}
