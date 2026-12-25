"""AMY-212: Home's one search box finds events through the shared search API: each event once,
coming ones first, only what the person asking can see."""

import datetime as dt
import json
from pathlib import Path

from tests.conftest import person
from tests.test_my_day import add


def days(n: int, hour: str = "09:00") -> str:
    return f"{(dt.datetime.now(dt.UTC) + dt.timedelta(days=n)).date().isoformat()}T{hour}"


def search(client, who, q: str) -> list[dict]:
    r = client.get("/api/search", params={"q": q}, headers=who)
    assert r.status_code == 200, r.text
    return r.json()["items"]


def test_the_manifest_declares_search():
    manifest = json.loads((Path(__file__).parents[2] / "amy-app.json").read_text("utf-8"))
    assert manifest["search"] == "/api/search"


def test_events_are_found_once_coming_first_and_only_by_who_can_see_them(client):
    kim, jo = person(client, "kim"), person(client, "jo")
    old = add(client, kim, title="Budget review", start=days(-5), end=days(-5, "10:00"))
    soon = add(client, kim, title="Budget planning", start=days(2), end=days(2, "10:00"),
               location="Room 2")  # fmt: skip
    weekly = add(client, kim, title="Budget standup", start=days(1), end=days(1, "09:15"),
                 rrule="FREQ=WEEKLY")  # fmt: skip
    found = search(client, kim, "budget")
    assert [i["title"] for i in found] == ["Budget standup", "Budget planning", "Budget review"]
    assert found[1]["open"] == f"/e/{soon['id']}" and "Room 2" in found[1]["snippet"]
    assert found[0]["open"] == f"/e/{weekly['id']}" and found[2]["open"] == f"/e/{old['id']}"
    assert all(i["kind"] == "event" for i in found)
    assert search(client, jo, "budget") == []
    assert search(client, kim, "") == []
