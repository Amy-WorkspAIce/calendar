"""What Brain learns from Calendar (AMY-219): who the person meets with and about what, and
nothing from calendars that only others can read or from events with no one else."""

import datetime as dt

from tests.conftest import person


def add(client, who, title, days=2, **body):
    day = (dt.date.today() + dt.timedelta(days=days)).isoformat()
    r = client.post(
        "/api/events",
        json={"title": title, "start": f"{day}T10:00", "end": f"{day}T11:00", "tz": "UTC"} | body,
        headers=who,
    )
    assert r.status_code == 201, r.text
    return r.json()


def context(client, username):
    r = client.get(
        "/api/brain/context", headers={"Authorization": "Bearer test-key", "X-Amy-As": username}
    )
    assert r.status_code == 200, r.text
    return r.json()


def test_meetings_people_and_privacy(client):
    alex = person(client, "alex", "admin")
    kim = person(client, "kim")
    jo = person(client, "jo")
    for who in (alex, kim, jo):
        client.get("/api/system", headers=who)
    add(client, kim, "Planning", attendees=[{"username": "jo"}], description="Q1 roadmap")
    add(client, kim, "Weekly 1:1", days=-3, rrule="weekly", attendees=[{"username": "alex"}])
    add(client, kim, "Dentist")
    add(client, kim, "Old sync", days=-30, attendees=[{"username": "jo"}])
    declined = add(client, kim, "Offsite", attendees=[{"username": "jo"}])
    client.post(f"/api/events/{declined['id']}/respond", json={"status": "declined"}, headers=jo)
    cal = client.get("/api/calendars", headers=kim).json()[0]["id"]
    client.post(f"/api/calendars/{cal}/shares", json={"username": "alex", "role": "viewer"},
                headers=kim)  # fmt: skip

    k = context(client, "kim")
    titles = {e["title"]: e for e in k["entries"]}
    assert set(titles) == {"Planning", "Weekly 1:1", "Offsite"}
    assert (
        "With jo." in titles["Planning"]["details"]
        and "Q1 roadmap" in titles["Planning"]["details"]
    )
    assert titles["Weekly 1:1"]["details"].startswith("Meeting in Calendar. Repeats weekly")
    assert {p["username"] for p in k["people"]} == {"jo", "alex"}
    assert {"from": "self", "to": "@jo", "type": "meets_with"} in k["links"]

    j = context(client, "jo")
    assert {e["title"] for e in j["entries"]} == {"Planning"}
    assert [p["username"] for p in j["people"]] == ["kim"]

    a = context(client, "alex")
    assert {e["title"] for e in a["entries"]} == {"Weekly 1:1"}
    assert "Dentist" not in str(a) and "Planning" not in str(a)
