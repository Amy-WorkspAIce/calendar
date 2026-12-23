"""Each person's Tasks on their calendar, read live from Tasks (AMY-215)."""

import datetime as dt

import httpx
import pytest
from fastapi.testclient import TestClient

from app.config import Settings
from app.main import create_app
from app.tasks_link import TasksLink
from tests.conftest import SECRET, access, person

TODAY = dt.date.today()
TOMORROW = TODAY + dt.timedelta(days=1)


class FakeTasks:
    """Tasks' /api/me/calendar-items, answering per X-Amy-As."""

    def __init__(self):
        self.calls: list[dict] = []
        self.down = False
        self.done = False

    def handler(self, request: httpx.Request) -> httpx.Response:
        if self.down:
            raise httpx.ConnectError("down")
        assert request.headers["authorization"] == "Bearer tasks-key"
        who = request.headers.get("x-amy-as", "")
        self.calls.append({"as": who, **dict(request.url.params)})
        if who == "sam":
            items = [self.item("t1", "WEB-1", "Fix login", str(TODAY), str(TOMORROW),
                               progress={"done": 1, "total": 3})]  # fmt: skip
            blocks = [{"id": "b1", "day": str(TOMORROW), "start": "09:00", "end": "10:30",
                       "minutes": 90, "title": "Fix login", "task": "WEB-1", "done": False,
                       "project": "Website", "path": "/?task=WEB-1"}]  # fmt: skip
        else:
            items = [self.item("t2", "ME-4", "Alex's bill", str(TOMORROW), str(TOMORROW))]
            blocks = []
        return httpx.Response(200, json={"items": items, "blocks": blocks})

    def item(self, tid, key, title, start, end, progress=None) -> dict:
        return {
            "id": tid, "key": key, "title": title, "type": "task", "project": "Website",
            "project_key": key.split("-")[0], "list": False, "start": start, "end": end,
            "starts_only": False, "status": "done" if self.done else "in_progress",
            "done": self.done, "overdue": False, "blocked": False, "assignee": None,
            "progress": progress, "milestone": False, "why": "assigned", "path": f"/?task={key}",
        }  # fmt: skip


@pytest.fixture
def tasks():
    return FakeTasks()


@pytest.fixture
def client(tmp_path, tasks):
    settings = Settings(data_dir=tmp_path, api_key="test-key", hub_secret=SECRET,
                        static_dir=tmp_path / "no-static", reminders=False,
                        tasks_url="http://tasks:8530", tasks_key="tasks-key")  # fmt: skip
    app = create_app(settings)
    fake = httpx.AsyncClient(transport=httpx.MockTransport(tasks.handler))
    app.state.calendars.tasks = TasksLink("http://tasks:8530", "tasks-key", lambda: fake)
    with TestClient(app) as c:
        yield c


def week(c, headers) -> list[dict]:
    start, end = TODAY - dt.timedelta(days=1), TODAY + dt.timedelta(days=6)
    r = c.get(f"/api/events?from={start}&to={end}", headers=headers)
    assert r.status_code == 200, r.text
    return r.json()


def test_everyone_gets_their_own_tasks_calendar(client, tasks):
    alex, sam = person(client, "alex", "admin"), person(client, "sam")
    client.get("/api/system", headers=alex)
    client.get("/api/system", headers=sam)
    cals = client.get("/api/calendars", headers=sam).json()
    layer = [c for c in cals if c["kind"] == "tasks"]
    assert len(layer) == 1 and layer[0]["tasks"] and layer[0]["name"] == "Tasks"

    got = [o for o in week(client, sam) if o["source"] == "tasks"]
    titles = {o["title"]: o for o in got}
    assert set(titles) == {"Fix login"} and len(got) == 2
    task = next(o for o in got if o["all_day"])
    assert task["task"]["progress"] == {"done": 1, "total": 3}
    assert task["start"] == str(TODAY) and task["end"] == str(TOMORROW + dt.timedelta(days=1))
    assert not task["can_edit"] and task["task"]["path"] == "/?task=WEB-1"
    block = next(o for o in got if not o["all_day"])
    assert block["busy"] and block["task"]["kind"] == "block"
    assert {c["as"] for c in tasks.calls} == {"sam"}

    mine = [o["title"] for o in week(client, alex) if o["source"] == "tasks"]
    assert mine == ["Alex's bill"]
    assert tasks.calls[-1]["as"] == "alex"


def test_time_blocks_count_as_busy_and_tasks_do_not(client):
    sam = person(client, "sam")
    alex = person(client, "alex", "admin")
    client.get("/api/system", headers=sam)
    end = TODAY + dt.timedelta(days=3)
    r = client.get(f"/api/freebusy?users=sam&from={TODAY}&to={end}", headers=alex)
    assert r.status_code == 200, r.text
    busy = r.json()["sam"]
    assert len(busy) == 1


def test_turning_it_off_and_choosing_what_shows(client, tasks):
    sam = person(client, "sam")
    client.get("/api/system", headers=sam)
    r = client.put("/api/me/settings", json={"tasks_show": ["assigned", "watching"]}, headers=sam)
    assert r.status_code == 200 and r.json()["tasks_show"] == ["assigned", "watching"]
    week(client, sam)
    assert tasks.calls[-1]["show"] == "assigned,watching"
    assert client.put("/api/me/settings", json={"tasks_show": ["nope"]},
                      headers=sam).status_code == 400  # fmt: skip

    layer = next(c for c in client.get("/api/calendars", headers=sam).json()
                 if c["kind"] == "tasks")  # fmt: skip
    assert client.delete(f"/api/calendars/{layer['id']}", headers=sam).status_code == 204
    assert not [c for c in client.get("/api/calendars", headers=sam).json() if c["kind"] == "tasks"]
    client.get("/api/system", headers=sam)
    assert not [o for o in week(client, sam) if o["source"] == "tasks"]
    client.put("/api/me/settings", json={"tasks_layer": True}, headers=sam)
    assert [o for o in week(client, sam) if o["source"] == "tasks"]


def test_progress_is_live_and_tasks_being_down_is_said_not_fatal(client, tasks):
    sam = person(client, "sam")
    client.get("/api/system", headers=sam)
    assert not week(client, sam)[0]["task"]["done"]
    tasks.done = True
    client.put("/api/me/settings", json={"tasks_show": ["assigned"]}, headers=sam)
    assert all(o["task"]["done"] for o in week(client, sam) if o["task"]["kind"] == "task")

    tasks.down = True
    client.put("/api/me/settings", json={"tasks_show": ["assigned"]}, headers=sam)
    assert [o for o in week(client, sam) if o["source"] == "tasks"] == []
    layer = next(c for c in client.get("/api/calendars", headers=sam).json()
                 if c["kind"] == "tasks")  # fmt: skip
    assert "Couldn't reach Tasks" in layer["error"]


def test_a_pasted_tasks_feed_is_replaced(tmp_path, tasks):
    settings = Settings(data_dir=tmp_path, api_key="test-key", hub_secret=SECRET,
                        static_dir=tmp_path / "no-static", reminders=False,
                        tasks_url="http://tasks:8530")  # fmt: skip
    old = create_app(settings)
    with TestClient(old) as c:
        sam = person(c, "sam")
        c.get("/api/system", headers=sam)
        old.state.calendars.db.insert("calendars", {
            "id": "pasted", "owner": "sam", "name": "Tasks", "color": "cyan",
            "kind": "subscription", "url": "http://tasks:8530/api/public/calendar/AbCdEfGh123.ics",
            "free_busy": 0, "position": 2, "created_at": 1, "updated_at": 1,
        })  # fmt: skip
        assert not [x for x in c.get("/api/calendars", headers=sam).json() if x["kind"] == "tasks"]

    settings.tasks_key = "tasks-key"
    app = create_app(settings)
    fake = httpx.AsyncClient(transport=httpx.MockTransport(tasks.handler))
    app.state.calendars.tasks = TasksLink("http://tasks:8530", "tasks-key", lambda: fake)
    with TestClient(app) as c:
        sam = person(c, "sam")
        c.get("/api/system", headers=sam)
        cals = c.get("/api/calendars", headers=sam).json()
        assert [x["kind"] for x in cals if x["tasks"]] == ["tasks"]
        acts = c.get("/api/activity", headers=sam).json()
        assert any("in place of the Tasks feed link" in a["summary"] for a in acts)


def test_amy_sees_the_tasks_read_only(client, tasks):
    client.get("/api/system", headers=person(client, "sam"))
    r = client.post("/mcp", json={"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {
        "name": "list_events", "arguments": {"start": str(TODAY), "end": str(TOMORROW)}}},
        headers=access("sam"))  # fmt: skip
    text = r.json()["result"]["content"][0]["text"]
    assert "Fix login" in text and "from Tasks" in text and "read-only" in text
