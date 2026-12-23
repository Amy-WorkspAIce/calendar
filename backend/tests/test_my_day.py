"""Home's My day cards: today's events, the next ones when today is free, and invitations."""

import datetime as dt

from tests.conftest import person


def day(client, who) -> dict:
    r = client.get("/api/my-day", headers=who)
    assert r.status_code == 200, r.text
    return {c["id"]: c for c in r.json()["cards"]}


def add(client, who, **body) -> dict:
    r = client.post("/api/events", json={"title": "Thing", "tz": "UTC"} | body, headers=who)
    assert r.status_code == 201, r.text
    return r.json()


def at(minutes: int) -> str:
    t = dt.datetime.now(dt.UTC) + dt.timedelta(minutes=minutes)
    return t.strftime("%Y-%m-%dT%H:%M")


def test_today_lists_all_day_first_marks_what_is_on_now_and_skips_tasks(client):
    kim = person(client, "kim")
    today = dt.datetime.now(dt.UTC).date().isoformat()
    add(client, kim, title="Holiday", start=today, all_day=True)
    on = add(client, kim, title="Standup", start=at(-10), end=at(10), location="Room 2")
    cards = day(client, kim)
    items = cards["events"]["items"]
    assert cards["events"]["title"] == "Today's events"
    assert [i["title"] for i in items] == ["Holiday", "Standup"]
    assert items[0]["snippet"] == "All day" and items[0]["when"] == today
    assert items[1]["badge"] == "Now" and "Room 2" in items[1]["snippet"]
    assert items[1]["open"] == f"/e/{on['id']}" and items[1]["kind"] == "event"
    assert "invitations" not in cards


def test_a_free_day_shows_what_comes_next(client):
    kim = person(client, "kim")
    later = (dt.datetime.now(dt.UTC) + dt.timedelta(days=3)).strftime("%Y-%m-%d")
    add(client, kim, title="Dentist", start=f"{later}T09:00", end=f"{later}T10:00")
    card = day(client, kim)["events"]
    assert card["title"] == "Coming up" and card["items"][0]["title"] == "Dentist"
    assert card["open"].startswith("/agenda/")


def test_nothing_planned_means_no_cards(client):
    assert day(client, person(client, "kim")) == {}


def test_invitations_wait_for_an_answer_and_declined_ones_leave_today(client):
    kim, jo = person(client, "kim"), person(client, "jo")
    client.get("/api/system", headers=jo)
    e = add(client, kim, title="Planning", start=at(30), end=at(60),
            attendees=[{"username": "jo"}])  # fmt: skip
    invites = day(client, jo)["invitations"]["items"]
    assert [i["title"] for i in invites] == ["Planning"]
    assert invites[0]["badge"] == "Reply" and "from kim" in invites[0]["snippet"]
    r = client.post(f"/api/events/{e['id']}/respond", json={"status": "declined"}, headers=jo)
    assert r.status_code == 200, r.text
    assert day(client, jo) == {}
