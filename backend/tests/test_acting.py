"""The main key working as one person (X-Amy-As), as Tasks' day planner does."""

from tests.conftest import AUTH
from tests.test_calendar import WEEK, add, events, setup


def test_the_main_key_sees_only_what_that_person_sees(client):
    alex, kim, jo = setup(client)
    add(client, kim, title="Dentist", reminders=[])
    add(client, alex, title="Board meeting", reminders=[])
    as_kim = AUTH | {"X-Amy-As": "kim"}
    assert [e["title"] for e in events(client, as_kim)] == ["Dentist"]
    assert events(client, AUTH | {"X-Amy-As": "jo"}) == []
    assert [e["title"] for e in events(client, AUTH | {"X-Amy-As": "alex"})] == ["Board meeting"]
    assert [e["title"] for e in events(client, AUTH | {"X-Amy-As": "newcomer"})] == []


def test_acting_needs_the_main_key_and_a_real_username(client):
    _, kim, jo = setup(client)
    add(client, kim, title="Dentist", reminders=[])
    r = client.get("/api/events", params=WEEK, headers=AUTH | {"X-Amy-As": "bad name!"})
    assert r.status_code == 400
    assert events(client, jo | {"X-Amy-As": "kim"}) == []


def test_a_subscription_made_as_a_person_is_theirs(client, monkeypatch):
    alex, kim, _ = setup(client)

    async def fake_fetch(http, url, allow, tasks_url):
        return "BEGIN:VCALENDAR\r\nVERSION:2.0\r\nX-WR-CALNAME:Holidays\r\nEND:VCALENDAR\r\n"

    monkeypatch.setattr("app.calendars.fetch_text", fake_fetch)
    r = client.post("/api/calendars/subscribe", json={"url": "https://example.com/h.ics"},
                    headers=AUTH | {"X-Amy-As": "kim"})  # fmt: skip
    assert r.status_code == 201, r.text
    assert "Holidays" in [c["name"] for c in client.get("/api/calendars", headers=kim).json()]
    assert "Holidays" not in [c["name"] for c in client.get("/api/calendars", headers=alex).json()]
