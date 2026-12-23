"""CalDAV sync with phones and desktop apps (AMY-217)."""

import base64
import xml.etree.ElementTree as ET

import httpx
from fastapi.testclient import TestClient

from app.config import Settings
from app.main import create_app
from app.tasks_link import TasksLink
from tests.conftest import AUTH, SECRET, person
from tests.test_tasks_layer import FakeTasks

NS = {"d": "DAV:", "c": "urn:ietf:params:xml:ns:caldav", "cs": "http://calendarserver.org/ns/",
      "ical": "http://apple.com/ns/ical/"}  # fmt: skip

DAVX5_COLLECTIONS = b"""<propfind xmlns="DAV:" xmlns:CAL="urn:ietf:params:xml:ns:caldav"
 xmlns:CS="http://calendarserver.org/ns/" xmlns:ICAL="http://apple.com/ns/ical/"><prop>
<resourcetype/><displayname/><current-user-privilege-set/><ICAL:calendar-color/>
<CAL:supported-calendar-component-set/><CS:getctag/><sync-token/></prop></propfind>"""

SYNC = """<sync-collection xmlns="DAV:"><sync-token>{}</sync-token><sync-level>1</sync-level>
<prop><getetag/></prop></sync-collection>"""

MULTIGET = """<C:calendar-multiget xmlns:D="DAV:" xmlns:C="urn:ietf:params:xml:ns:caldav">
<D:prop><D:getetag/><C:calendar-data/></D:prop>{}</C:calendar-multiget>"""

IPHONE_EVENT = """BEGIN:VCALENDAR\r
VERSION:2.0\r
PRODID:-//Apple Inc.//iOS 18.2//EN\r
CALSCALE:GREGORIAN\r
BEGIN:VTIMEZONE\r
TZID:Europe/London\r
BEGIN:STANDARD\r
DTSTART:19701025T020000\r
TZOFFSETFROM:+0100\r
TZOFFSETTO:+0000\r
RRULE:FREQ=YEARLY;BYMONTH=10;BYDAY=-1SU\r
END:STANDARD\r
BEGIN:DAYLIGHT\r
DTSTART:19700329T010000\r
TZOFFSETFROM:+0000\r
TZOFFSETTO:+0100\r
RRULE:FREQ=YEARLY;BYMONTH=3;BYDAY=-1SU\r
END:DAYLIGHT\r
END:VTIMEZONE\r
BEGIN:VEVENT\r
UID:7F3A-PHONE-1\r
DTSTAMP:20261223T100000Z\r
DTSTART;TZID=Europe/London:20270104T090000\r
DTEND;TZID=Europe/London:20270104T093000\r
RRULE:FREQ=WEEKLY;COUNT=10\r
SUMMARY:Standup\r
LOCATION:Room 2\r
BEGIN:VALARM\r
ACTION:DISPLAY\r
DESCRIPTION:Reminder\r
TRIGGER:-PT10M\r
END:VALARM\r
END:VEVENT\r
BEGIN:VEVENT\r
UID:7F3A-PHONE-1\r
DTSTAMP:20261223T100000Z\r
RECURRENCE-ID;TZID=Europe/London:20270111T090000\r
DTSTART;TZID=Europe/London:20270111T100000\r
DTEND;TZID=Europe/London:20270111T103000\r
SUMMARY:Standup (late)\r
END:VEVENT\r
END:VCALENDAR\r
"""


def basic(user, password):
    return {"Authorization": "Basic " + base64.b64encode(f"{user}:{password}".encode()).decode()}


def xml(r):
    return ET.fromstring(r.content)  # noqa: S314


def app_password(c, h) -> str:
    r = c.post("/api/dav/passwords", json={"label": "iPhone"}, headers=h)
    assert r.status_code == 200, r.text
    return r.json()["password"]


def collections(c, user, dav) -> dict[str, ET.Element]:
    r = c.request("PROPFIND", f"/dav/home/{user}/", headers=dav | {"Depth": "1"},
                  content=DAVX5_COLLECTIONS)  # fmt: skip
    assert r.status_code == 207, r.text
    out = {}
    for resp in xml(r).findall("d:response", NS):
        name = resp.find(".//d:displayname", NS)
        if resp.find(".//c:calendar", NS) is not None:
            out[name.text] = resp
    return out


def href_of(resp) -> str:
    return resp.find("d:href", NS).text


def test_two_way_sync(client):
    sam = person(client, "sam", "admin")
    assert client.get("/api/dav", headers=AUTH).status_code == 403
    pw = app_password(client, sam)
    dav = basic("sam", pw)
    r = client.request("PROPFIND", "/.well-known/caldav", headers=dav, follow_redirects=False)
    assert r.status_code == 301
    cals = collections(client, "sam", dav)
    personal = cals["Personal"]
    assert personal.find(".//d:current-user-privilege-set//d:write", NS) is not None
    assert personal.find(".//ical:calendar-color", NS).text.startswith("#")
    base = href_of(personal)
    first = personal.find(".//d:sync-token", NS).text

    r = client.put(base + "7F3A-PHONE-1.ics", headers=dav | {"If-None-Match": "*"},
                   content=IPHONE_EVENT)  # fmt: skip
    assert r.status_code == 201, r.text
    cid = base.rstrip("/").rsplit("/", 1)[-1]
    r = client.get("/api/events", params={"from": "2027-01-01", "to": "2027-01-20",
                                          "tz": "Europe/London"}, headers=sam)  # fmt: skip
    titles = sorted((e["title"], e["start"]) for e in r.json())
    assert ("Standup (late)", "2027-01-11T10:00:00Z") in titles
    assert sum(1 for t in titles if t[0] == "Standup") == 2
    mine = [e for e in r.json() if e["title"] == "Standup"][0]
    assert mine["calendar_id"] == cid and mine["reminders"] == [10]

    r = client.get(base + "7F3A-PHONE-1.ics", headers=dav)
    assert r.status_code == 200 and "RECURRENCE-ID" in r.text and "UID:7F3A-PHONE-1" in r.text
    etag = r.headers["etag"]
    r = client.request("REPORT", base, headers=dav, content=SYNC.format(first).encode())
    changed = [href_of(x) for x in xml(r).findall("d:response", NS)]
    assert changed == [base + "7F3A-PHONE-1.ics"]
    token = xml(r).find("d:sync-token", NS).text

    made = client.post("/api/events", json={"calendar_id": cid, "title": "Dentist",
                                            "start": "2027-01-05T15:00", "end": "2027-01-05T16:00"},
                       headers=sam).json()  # fmt: skip
    r = client.request("REPORT", base, headers=dav, content=SYNC.format(token).encode())
    new = [href_of(x) for x in xml(r).findall("d:response", NS)]
    assert new == [base + made["id"] + ".ics"]
    r = client.request("REPORT", base, headers=dav,
                       content=MULTIGET.format(f"<D:href>{new[0]}</D:href>").encode())  # fmt: skip
    assert "SUMMARY:Dentist" in xml(r).find(".//c:calendar-data", NS).text

    moved = IPHONE_EVENT.replace("SUMMARY:Standup (late)", "SUMMARY:Standup (later)")
    moved = moved.replace("20270111T100000", "20270111T110000").replace(
        "20270111T103000", "20270111T113000"
    )
    assert client.put(base + "7F3A-PHONE-1.ics", headers=dav | {"If-Match": '"stale"'},
                      content=moved).status_code == 412  # fmt: skip
    r = client.put(base + "7F3A-PHONE-1.ics", headers=dav | {"If-Match": etag}, content=moved)
    assert r.status_code == 204, r.text
    r = client.get("/api/events", params={"from": "2027-01-11", "to": "2027-01-12",
                                          "tz": "Europe/London"}, headers=sam)  # fmt: skip
    assert [e["title"] for e in r.json()] == ["Standup (later)"]
    activity = client.get("/api/activity", headers=sam).json()
    change = [a for a in activity if "from a synced app" in a["summary"]][0]
    assert change["summary"] == "Changed Standup from a synced app" and change["can_undo"]
    assert client.post(f"/api/activity/{change['id']}/undo", headers=sam).status_code == 204
    r = client.get("/api/events", params={"from": "2027-01-11", "to": "2027-01-12",
                                          "tz": "Europe/London"}, headers=sam)  # fmt: skip
    assert [e["title"] for e in r.json()] == ["Standup (late)"]

    assert client.delete(base + made["id"] + ".ics", headers=dav).status_code == 204
    assert client.get(f"/api/events/{made['id']}", headers=sam).status_code == 404
    junk = client.put(base + "x.ics", headers=dav, content="BEGIN:VCARD\r\nEND:VCARD\r\n")
    assert junk.status_code == 415


def test_read_only_and_privacy(client):
    sam = person(client, "sam", "admin")
    kim = person(client, "kim")
    lunch = client.post("/api/events", json={"title": "Sam's lunch", "start": "2027-01-05T12:00"},
                        headers=sam).json()  # fmt: skip
    r = client.post(f"/api/calendars/{lunch['calendar_id']}/shares",
                    json={"username": "kim", "role": "viewer"}, headers=sam)  # fmt: skip
    assert r.status_code == 200, r.text
    kim_dav = basic("kim", app_password(client, kim))
    cals = collections(client, "kim", kim_dav)
    shared = [r for n, r in cals.items() if "(sam)" in n][0]
    assert shared.find(".//d:current-user-privilege-set//d:write", NS) is None
    base = href_of(shared)
    r = client.request("PROPFIND", base, headers=kim_dav | {"Depth": "1"},
                       content=b'<propfind xmlns="DAV:"><prop><getetag/></prop></propfind>')  # fmt: skip
    item = [href_of(x) for x in xml(r).findall("d:response", NS) if x is not None][1]
    assert "Sam's lunch" in client.get(item, headers=kim_dav).text
    event = client.get(item, headers=kim_dav).text
    assert client.put(item, headers=kim_dav, content=event).status_code == 403
    assert client.delete(item, headers=kim_dav).status_code == 403
    assert client.request("PROPFIND", "/dav/home/sam/", headers=kim_dav).status_code == 403
    sam_pw = app_password(client, sam)
    assert client.request("PROPFIND", "/dav/", headers=basic("kim", sam_pw)).status_code == 401
    r = client.post("/api/auth/hub/account-deleted", json={"token": "x"})
    assert r.status_code in (400, 401, 403)


def test_tasks_layer_is_read_only(tmp_path):
    tasks = FakeTasks()
    settings = Settings(data_dir=tmp_path, api_key="test-key", hub_secret=SECRET,
                        static_dir=tmp_path / "no-static", reminders=False,
                        tasks_url="http://tasks:8530", tasks_key="tasks-key")  # fmt: skip
    app = create_app(settings)
    fake = httpx.AsyncClient(transport=httpx.MockTransport(tasks.handler))
    app.state.calendars.tasks = TasksLink("http://tasks:8530", "tasks-key", lambda: fake)
    with TestClient(app) as c:
        sam = person(c, "sam", "admin")
        dav = basic("sam", app_password(c, sam))
        cals = collections(c, "sam", dav)
        layer = cals["Tasks"]
        assert layer.find(".//d:current-user-privilege-set//d:write", NS) is None
        base = href_of(layer)
        r = c.request("REPORT", base, headers=dav, content=SYNC.format("").encode())
        hrefs = [href_of(x) for x in xml(r).findall("d:response", NS)]
        assert len(hrefs) == 2
        bodies = [c.get(h, headers=dav).text for h in hrefs]
        assert any("SUMMARY:Fix login" in b and "1/3" in b for b in bodies)
        assert any("DTSTART:" in b and "T090000" in b for b in bodies)
        assert c.put(hrefs[0], headers=dav, content=bodies[0]).status_code == 403
