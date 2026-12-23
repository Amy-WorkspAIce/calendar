"""Reminders reach the person's ntfy topic once."""

import asyncio
import datetime as dt

import httpx

from app.times import UTC
from tests.conftest import person


def test_a_reminder_is_pushed_once_at_its_time(client):
    person(client, "alex", "admin")
    kim = person(client, "kim")
    client.put(
        "/api/me/settings",
        json={"timezone": "UTC", "ntfy_url": "https://ntfy.example/kim"},
        headers=kim,
    )
    client.post("/api/events", json={"title": "Call mum", "start": "2027-02-01T18:00", "end": "2027-02-01T18:30",
                                     "tz": "UTC", "reminders": [10]}, headers=kim)  # fmt: skip
    pushed = []

    def handler(request: httpx.Request) -> httpx.Response:
        pushed.append((str(request.url), request.headers["Title"], request.content.decode()))
        return httpx.Response(200)

    cal = client.app.state.calendars
    mock = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    cal.http = lambda: mock
    cal.allow = {"ntfy.example"}
    reminders = client.app.state.reminders
    assert asyncio.run(reminders.tick(dt.datetime(2027, 2, 1, 17, 40, tzinfo=UTC))) == 0
    assert asyncio.run(reminders.tick(dt.datetime(2027, 2, 1, 17, 50, tzinfo=UTC))) == 1
    assert asyncio.run(reminders.tick(dt.datetime(2027, 2, 1, 17, 51, tzinfo=UTC))) == 0
    assert pushed == [("https://ntfy.example/kim", "Call mum", "18:00")]
