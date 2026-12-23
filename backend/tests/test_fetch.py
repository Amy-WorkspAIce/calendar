"""Subscribed calendars can't reach into the server's network; a Tasks feed link is read from
Tasks inside the install."""

import asyncio

import httpx
import pytest

from app.fetch import FetchError, fetch_text, tasks_feed_path

ICS = "BEGIN:VCALENDAR\r\nVERSION:2.0\r\nX-WR-CALNAME:Tasks\r\nEND:VCALENDAR\r\n"


def test_private_addresses_are_refused_unless_allowed():
    async def go(url, allow=frozenset()):
        async with httpx.AsyncClient(
            transport=httpx.MockTransport(lambda r: httpx.Response(200, text=ICS))
        ) as c:
            return await fetch_text(c, url, set(allow))

    for url in ("http://127.0.0.1/cal.ics", "http://localhost:8530/x.ics", "file:///etc/passwd"):
        with pytest.raises(FetchError):
            asyncio.run(go(url))
    assert asyncio.run(go("http://localhost/x.ics", {"localhost"})) == ICS


def test_a_tasks_feed_link_is_read_from_tasks_inside_the_install():
    seen = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(str(request.url))
        return httpx.Response(200, text=ICS)

    async def go():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as c:
            return await fetch_text(
                c,
                "http://tasks.home.example:8530/api/public/calendar/AbCdEfGh123.ics",
                set(),
                tasks_url="http://localhost:8530",
            )

    assert asyncio.run(go()) == ICS
    assert seen == ["http://localhost:8530/api/public/calendar/AbCdEfGh123.ics"]
    assert (
        tasks_feed_path("https://x/api/public/calendar/AbCdEfGh123")
        == "/api/public/calendar/AbCdEfGh123.ics"
    )
    assert tasks_feed_path("https://x/api/other") is None
