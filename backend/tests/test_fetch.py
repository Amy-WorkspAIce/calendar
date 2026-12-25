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


def test_a_name_that_rebinds_to_the_network_is_never_reached(monkeypatch):
    answers = iter([["93.184.215.14"]] + [["192.168.50.132"]] * 5)

    async def resolve(self, host, port, **kw):
        return [(2, 1, 6, "", (a, port)) for a in next(answers)]

    monkeypatch.setattr("asyncio.base_events.BaseEventLoop.getaddrinfo", resolve)
    seen = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request.url.host)
        if len(seen) == 1:
            return httpx.Response(302, headers={"location": "https://cal.example/again.ics"})
        return httpx.Response(200, text=ICS)

    async def go():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as c:
            return await fetch_text(c, "webcal://cal.example/a.ics", set())

    with pytest.raises(FetchError, match="inside your network"):
        asyncio.run(go())
    assert seen == ["93.184.215.14"]


def test_the_shared_allow_list_and_ranges_work(monkeypatch):
    monkeypatch.setenv("AMY_FETCH_ALLOW_HOSTS", "192.168.50.0/24")
    from app.config import Settings

    allow = Settings(calendar_allow_hosts="nas.lan").allow_hosts()
    assert allow.host("nas.lan") and allow.host("192.168.50.9") and not allow.host("10.0.0.1")
