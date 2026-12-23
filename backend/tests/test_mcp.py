"""Amy's tools work as the person she's helping, in their time zone."""

from tests.conftest import Mcp, access, bot, person


def test_amy_adds_lists_and_moves_events_for_the_person(client):
    person(client, "alex", "admin")
    kim_ui = person(client, "kim")
    client.put("/api/me/settings", json={"timezone": "Europe/London"}, headers=kim_ui)
    kim = Mcp(client, access("kim"))
    jo = Mcp(client, access("jo"))
    text, err = kim.call(
        "create_event", title="Dentist", start="2027-02-01 15:00", minutes=45, location="High St"
    )
    assert not err and "Added Dentist on 2027-02-01 15:00 to 15:45" in text, text
    listed, _ = kim.call("list_events", start="2027-02-01", end="2027-02-01")
    assert "Mon 2027-02-01 15:00–15:45; Dentist" in listed and "at High St" in listed
    assert "Nothing" in jo.call("list_events", start="2027-02-01", end="2027-02-01")[0]
    eid = listed.split("(id ")[1].split(")")[0]
    assert not kim.call("update_event", event=eid, start="2027-02-01 16:00", minutes=45)[1]
    assert "16:00–16:45" in kim.call("list_events", start="2027-02-01", end="2027-02-01")[0]
    assert kim.call("update_event", event="nope", title="x")[1]
    events = client.get(
        "/api/events", params={"from": "2027-02-01", "to": "2027-02-01"}, headers=kim_ui
    ).json()
    detail = client.get(f"/api/events/{events[0]['event_id']}", headers=kim_ui).json()
    assert detail["created_by"] == "amy"


def test_amy_finds_time_with_others_without_seeing_their_events(client):
    person(client, "alex", "admin")
    kim_ui = person(client, "kim")
    jo_ui = person(client, "jo")
    client.put(
        "/api/me/settings",
        json={"timezone": "UTC", "work_start": 540, "work_end": 660},
        headers=kim_ui,
    )
    client.post(
        "/api/events",
        json={
            "title": "Secret interview",
            "start": "2027-02-01T09:00",
            "end": "2027-02-01T10:00",
            "tz": "UTC",
        },
        headers=jo_ui,
    )
    kim = Mcp(client, access("kim"))
    text, err = kim.call(
        "find_free_time", minutes=60, start="2027-02-01", end="2027-02-01", **{"with": ["jo"]}
    )
    assert not err and "Mon 2027-02-01 10:00–11:00" in text and "Secret" not in text, text


def test_a_freebusy_bot_only_gets_the_free_time_tool(client):
    person(client, "alex", "admin")
    reader = Mcp(client, bot(client, "Scheduler", ["calendar:freebusy"]))
    assert reader.names() == {"find_free_time"}
    writer = Mcp(client, bot(client, "Helper", ["calendar:read", "calendar:write"], sponsor="alex"))
    text, err = writer.call("create_event", title="From the bot", start="2027-03-01")
    assert not err, text
    assert "From the bot" in writer.call("list_events", start="2027-03-01", end="2027-03-01")[0]
