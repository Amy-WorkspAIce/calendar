"""Private by default, sharing, invitations, repeats, undo, ICS and feeds."""

from tests.conftest import person

WEEK = {"from": "2027-01-04", "to": "2027-01-10", "tz": "UTC"}


def events(client, who, **params):
    r = client.get("/api/events", params=WEEK | params, headers=who)
    assert r.status_code == 200, r.text
    return r.json()


def add(client, who, **body):
    r = client.post(
        "/api/events",
        json={"title": "Thing", "start": "2027-01-05T10:00", "end": "2027-01-05T11:00", "tz": "UTC"}
        | body,
        headers=who,
    )
    assert r.status_code == 201, r.text
    return r.json()


def setup(client):
    alex = person(client, "alex", "admin")
    kim = person(client, "kim")
    jo = person(client, "jo")
    for who in (alex, kim, jo):
        client.get("/api/system", headers=who)
    return alex, kim, jo


def test_everyone_gets_a_private_calendar_and_others_see_only_busy(client):
    alex, kim, jo = setup(client)
    cals = client.get("/api/calendars", headers=kim).json()
    assert [c["name"] for c in cals] == ["Personal"] and cals[0]["mine"]
    add(client, kim, title="Dentist", reminders=[])
    assert [e["title"] for e in events(client, kim)] == ["Dentist"]
    assert events(client, jo) == []
    fb = client.get("/api/freebusy", params=WEEK | {"users": "kim"}, headers=jo).json()
    assert fb == {"kim": [{"start": "2027-01-05T10:00:00Z", "end": "2027-01-05T11:00:00Z"}]}
    eid = events(client, kim)[0]["event_id"]
    assert client.get(f"/api/events/{eid}", headers=jo).status_code == 404


def test_sharing_as_viewer_and_editor(client):
    alex, kim, jo = setup(client)
    cal = client.get("/api/calendars", headers=kim).json()[0]["id"]
    e = add(client, kim, title="Standup")
    r = client.post(
        f"/api/calendars/{cal}/shares", json={"username": "jo", "role": "viewer"}, headers=kim
    )
    assert r.json() == [{"username": "jo", "role": "viewer"}]
    seen = events(client, jo)
    assert (
        seen[0]["title"] == "Standup" and seen[0]["source"] == "shared" and not seen[0]["can_edit"]
    )
    assert (
        client.patch(f"/api/events/{e['id']}", json={"title": "Nope"}, headers=jo).status_code
        == 403
    )
    client.post(
        f"/api/calendars/{cal}/shares", json={"username": "jo", "role": "editor"}, headers=kim
    )
    assert (
        client.patch(f"/api/events/{e['id']}", json={"title": "Daily standup"}, headers=jo).json()[
            "title"
        ]
        == "Daily standup"
    )
    assert (
        client.post(
            f"/api/calendars/{cal}/shares", json={"username": "kim", "role": "viewer"}, headers=jo
        ).status_code
        == 403
    )


def test_invitations_show_on_the_guests_calendar_and_count_as_busy_once_accepted(client):
    alex, kim, jo = setup(client)
    e = add(client, kim, title="Planning", attendees=[{"username": "jo"}])
    assert client.get("/api/system", headers=jo).json()["counts"]["invitations"] == 1
    seen = events(client, jo)
    assert seen[0]["source"] == "invite" and seen[0]["my_status"] == "needs-action"
    assert client.get("/api/freebusy", params=WEEK | {"users": "jo"}, headers=alex).json() == {
        "jo": []
    }
    assert (
        client.post(
            f"/api/events/{e['id']}/respond", json={"status": "accepted"}, headers=jo
        ).json()["my_status"]
        == "accepted"
    )
    assert (
        len(client.get("/api/freebusy", params=WEEK | {"users": "jo"}, headers=alex).json()["jo"])
        == 1
    )
    assert (
        client.patch(f"/api/events/{e['id']}", json={"title": "Mine now"}, headers=jo).status_code
        == 403
    )
    assert (
        client.post(
            f"/api/events/{e['id']}/respond", json={"status": "accepted"}, headers=alex
        ).status_code
        == 404
    )


def test_changing_one_following_or_all_of_a_repeating_event(client):
    alex, kim, jo = setup(client)
    e = add(
        client, kim, title="Gym", start="2027-01-04T07:00", end="2027-01-04T08:00", rrule="daily"
    )
    assert len(events(client, kim)) == 7
    r = client.patch(
        f"/api/events/{e['id']}",
        params={"occurrence": "2027-01-06T07:00", "scope": "one"},
        json={"start": "2027-01-06T18:00", "end": "2027-01-06T19:00"},
        headers=kim,
    )
    assert r.status_code == 200, r.text
    week = events(client, kim)
    assert [o["start"][11:16] for o in week if o["start"].startswith("2027-01-06")] == ["18:00"]
    assert len(week) == 7
    client.patch(
        f"/api/events/{e['id']}",
        params={"occurrence": "2027-01-08T07:00", "scope": "following"},
        json={"title": "Holiday gym"},
        headers=kim,
    )
    titles = [o["title"] for o in events(client, kim)]
    assert titles.count("Holiday gym") == 3 and titles.count("Gym") == 4
    client.patch(
        f"/api/events/{e['id']}",
        params={"occurrence": "2027-01-05T07:00", "scope": "all"},
        json={"start": "2027-01-05T06:30", "end": "2027-01-05T07:30"},
        headers=kim,
    )
    early = [o for o in events(client, kim) if o["title"] == "Gym"]
    assert {o["start"][11:16] for o in early} == {"06:30", "18:00"}
    client.delete(
        f"/api/events/{e['id']}",
        params={"occurrence": "2027-01-04T06:30", "scope": "one"},
        headers=kim,
    )
    assert not any(o["start"].startswith("2027-01-04") for o in events(client, kim))


def test_undo_puts_a_deleted_event_back(client):
    alex, kim, jo = setup(client)
    e = add(client, kim, title="Lunch", attendees=[{"username": "jo"}])
    assert client.delete(f"/api/events/{e['id']}", headers=kim).status_code == 204
    assert events(client, kim) == [] and events(client, jo) == []
    last = client.get("/api/activity", headers=kim).json()[0]
    assert last["summary"] == "Deleted Lunch" and last["can_undo"]
    assert client.post(f"/api/activity/{last['id']}/undo", headers=kim).status_code == 204
    assert [o["title"] for o in events(client, kim)] == ["Lunch"]
    assert [o["title"] for o in events(client, jo)] == ["Lunch"]


def test_ics_export_import_and_private_feed(client):
    alex, kim, jo = setup(client)
    add(
        client,
        kim,
        title="Weekly review",
        start="2027-01-04T16:00",
        end="2027-01-04T17:00",
        tz="Europe/Paris",
        rrule="weekly",
        reminders=[15],
    )
    e = events(client, kim)[0]
    client.patch(
        f"/api/events/{e['event_id']}",
        params={"occurrence": e["occurrence"], "scope": "one"},
        json={"title": "Review (moved)", "start": "2027-01-05T16:00", "end": "2027-01-05T17:00"},
        headers=kim,
    )
    cal = client.get("/api/calendars", headers=kim).json()[0]["id"]
    text = client.get(f"/api/calendars/{cal}/ics", headers=kim).text
    assert "RRULE:FREQ=WEEKLY" in text and "RECURRENCE-ID" in text and "TRIGGER:-PT15M" in text
    new = client.post("/api/calendars", json={"name": "Copy", "color": "cyan"}, headers=jo).json()
    r = client.post(f"/api/calendars/{new['id']}/import", json={"text": text}, headers=jo)
    assert r.json()["created"] == 2, r.text
    copied = events(client, jo, to="2027-01-24")
    assert [o["title"] for o in copied][:2] == ["Review (moved)", "Weekly review"]
    assert {o["start"] for o in copied if o["title"] == "Weekly review"} >= {"2027-01-11T15:00:00Z"}
    again = client.post(
        f"/api/calendars/{new['id']}/import", json={"text": text}, headers=jo
    ).json()
    assert again["created"] == 0 and again["updated"] == 2
    path = client.post(f"/api/calendars/{cal}/feed", json={"on": True}, headers=kim).json()["path"]
    feed = client.get(path)
    assert feed.status_code == 200 and "Weekly review" in feed.text
    client.post(f"/api/calendars/{cal}/feed", json={"on": False}, headers=kim)
    assert client.get(path).status_code == 404


def test_find_time_skips_everyones_busy_times(client):
    alex, kim, jo = setup(client)
    client.put(
        "/api/me/settings",
        json={"timezone": "UTC", "work_start": 540, "work_end": 720},
        headers=kim,
    )
    add(client, kim, title="Busy", start="2027-01-04T09:00", end="2027-01-04T10:00")
    add(client, jo, title="Also busy", start="2027-01-04T10:00", end="2027-01-04T11:30")
    r = client.post(
        "/api/find-time",
        json={"with": ["jo"], "minutes": 30, "from": "2027-01-04", "to": "2027-01-04"},
        headers=kim,
    )
    assert r.status_code == 200, r.text
    assert [(s["start"], s["end"]) for s in r.json()] == [
        ("2027-01-04T11:30:00Z", "2027-01-04T12:00:00Z")
    ]


def test_settings_keep_the_ntfy_token_secret(client):
    alex, kim, jo = setup(client)
    r = client.put(
        "/api/me/settings",
        json={
            "timezone": "America/New_York",
            "ntfy_url": "https://ntfy.sh/t",
            "ntfy_token": "tk_secret",
        },
        headers=kim,
    )
    assert r.status_code == 200 and r.json()["ntfy_token_set"] and "ntfy_token" not in r.json()
    assert (
        client.put("/api/me/settings", json={"timezone": "Mars/Base"}, headers=kim).status_code
        == 400
    )


def test_a_person_can_only_delete_a_calendar_when_they_have_another(client):
    alex, kim, jo = setup(client)
    only = client.get("/api/calendars", headers=kim).json()[0]["id"]
    assert client.delete(f"/api/calendars/{only}", headers=kim).status_code == 400
    work = client.post("/api/calendars", json={"name": "Work"}, headers=kim).json()["id"]
    add(client, kim, calendar_id=work, title="Report")
    assert client.delete(f"/api/calendars/{work}", headers=kim).status_code == 204
    last = client.get("/api/activity", headers=kim).json()[0]
    client.post(f"/api/activity/{last['id']}/undo", headers=kim)
    assert [o["title"] for o in events(client, kim)] == ["Report"]


def test_hub_deleting_a_person_removes_their_calendars(client):
    alex, kim, jo = setup(client)
    add(client, kim, title="Private")
    client.app.state.calendars.delete_person("kim")
    assert client.app.state.calendars.db.rows("SELECT * FROM calendars WHERE owner = 'kim'") == []
