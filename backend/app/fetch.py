"""Reaching outside addresses safely: subscribed calendars and ntfy.

A person types these addresses, so the server must not be used to reach into its own network.
Only http(s) (``webcal://`` read as https), at most 2 MB and 10 seconds, at most 3 redirects, and
every host must resolve to public internet addresses unless an admin allows it
(``AMY_CALENDAR_ALLOW_HOSTS``). The same rules as Tasks' calendar feeds; one shared safe fetch for
every app is AMY-191.

A person's **Tasks calendar feed** (``…/api/public/calendar/<token>.ics``) is the exception that
makes "show my Tasks" work without opening the network: when Calendar is linked to Tasks
(``AMY_TASKS_URL``), it is read from Tasks' own address inside the install, using only the
private token from the link the person pasted.
"""

import asyncio
import ipaddress
import re
import socket
from urllib.parse import urljoin, urlsplit

import httpx

MAX_BYTES = 2 << 20
FETCH_SECONDS = 10
MAX_REDIRECTS = 3
TASKS_FEED = re.compile(r"^/api/public/calendar/([A-Za-z0-9_\-]{8,100})(?:\.ics)?$")


class FetchError(ValueError):
    pass


def tasks_feed_path(url: str) -> str | None:
    """The path of a Tasks calendar feed link, or None if the link isn't one."""
    parts = urlsplit(url.strip())
    m = TASKS_FEED.match(parts.path or "")
    return f"/api/public/calendar/{m.group(1)}.ics" if m else None


def allowed(host: str, allow: set[str]) -> bool:
    host = host.lower().rstrip(".")
    return any(host == a or host.endswith("." + a) for a in allow)


async def public_only(host: str, port: int) -> None:
    """Refuse a host that resolves to anything but public internet addresses."""
    try:
        infos = await asyncio.get_running_loop().getaddrinfo(host, port, type=socket.SOCK_STREAM)
    except OSError as exc:
        raise FetchError(f"Couldn't find {host}.") from exc
    for info in infos:
        ip = ipaddress.ip_address(info[4][0].split("%")[0])
        if not ip.is_global or ip.is_multicast:
            raise FetchError(
                f"{host} is inside your network, so Calendar won't reach it. An admin can allow "
                "it with AMY_CALENDAR_ALLOW_HOSTS."
            )


async def check_url(url: str, allow: set[str]) -> str:
    """The URL to use (webcal read as https), after the network checks."""
    url = url.strip()
    if url.lower().startswith("webcal://"):
        url = "https://" + url[len("webcal://") :]
    parts = urlsplit(url)
    if parts.scheme not in ("http", "https") or not parts.hostname:
        raise FetchError("An address starts with https://, http:// or webcal://.")
    if not allowed(parts.hostname, allow):
        await public_only(parts.hostname, parts.port or (443 if parts.scheme == "https" else 80))
    return url


async def fetch_text(http: httpx.AsyncClient, url: str, allow: set[str],
                     tasks_url: str | None = None) -> str:  # fmt: skip
    """The text at a calendar address, with the guards above."""
    feed = tasks_feed_path(url) if tasks_url else None
    if feed:
        url = tasks_url.rstrip("/") + feed
        allow = allow | {urlsplit(tasks_url).hostname or ""}
    for _ in range(MAX_REDIRECTS + 1):
        url = await check_url(url, allow)
        try:
            async with http.stream("GET", url, follow_redirects=False, timeout=FETCH_SECONDS,
                                   headers={"Accept": "text/calendar"}) as resp:  # fmt: skip
                if resp.status_code in (301, 302, 303, 307, 308) and "location" in resp.headers:
                    url = urljoin(url, resp.headers["location"])
                    continue
                if resp.status_code == 404 and feed:
                    raise FetchError(
                        "Tasks doesn't know that feed link any more. Copy it again from Tasks."
                    )
                if resp.status_code >= 400:
                    raise FetchError(f"The calendar answered {resp.status_code}.")
                body = bytearray()
                async for chunk in resp.aiter_bytes():
                    body += chunk
                    if len(body) > MAX_BYTES:
                        raise FetchError("The calendar is bigger than 2 MB.")
                return body.decode("utf-8", errors="replace")
        except httpx.HTTPError as exc:
            raise FetchError(f"Couldn't fetch the calendar: {exc.__class__.__name__}.") from exc
    raise FetchError("The address redirects too many times.")
