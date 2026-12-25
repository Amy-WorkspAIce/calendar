"""Reaching outside addresses safely: subscribed calendars and ntfy.

A person types these addresses, so they're fetched with the suite's one safe fetch
(``amy_common.fetch``, AMY-191, AMY-222): http(s) only (``webcal://`` read as https), the name
resolved once and only public addresses reached, pinned to the address that was checked so DNS
rebinding can't swap in a private one, every redirect checked again (3 at most), 2 MB and 10
seconds. An admin allows hosts inside the network with ``AMY_FETCH_ALLOW_HOSTS`` (names,
addresses or ranges); the older ``AMY_CALENDAR_ALLOW_HOSTS`` still works.

A person's **Tasks calendar feed** (``…/api/public/calendar/<token>.ics``) is the exception that
makes "show my Tasks" work without opening the network: when Calendar is linked to Tasks
(``AMY_TASKS_URL``), it is read from Tasks' own address inside the install, using only the
private token from the link the person pasted.
"""

import re
from urllib.parse import urlsplit

import httpx
from amy_common.fetch import Allow, safe_fetch
from amy_common.fetch import FetchError as SharedFetchError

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


async def fetch_text(http: httpx.AsyncClient, url: str, allow: Allow | set[str],
                     tasks_url: str | None = None) -> str:  # fmt: skip
    """The text at a calendar address, with the guards above."""
    allow = allow if isinstance(allow, Allow) else Allow.parse(allow)
    feed = tasks_feed_path(url) if tasks_url else None
    if feed:
        url = tasks_url.rstrip("/") + feed
        allow = allow | [urlsplit(tasks_url).hostname or ""]
    try:
        got = await safe_fetch(url, http=http, allow=allow, webcal=True, who="Calendar",
                               headers={"Accept": "text/calendar"}, max_bytes=MAX_BYTES,
                               timeout=FETCH_SECONDS, max_redirects=MAX_REDIRECTS)  # fmt: skip
    except SharedFetchError as exc:
        raise FetchError(str(exc)) from exc
    if got.status == 404 and feed:
        raise FetchError("Tasks doesn't know that feed link any more. Copy it again from Tasks.")
    if not got.ok:
        raise FetchError(f"The calendar answered {got.status}.")
    return got.text


async def post(http: httpx.AsyncClient, url: str, allow: Allow | set[str], content: bytes,
               headers: dict[str, str]) -> int:  # fmt: skip
    """Send to an outside address (an ntfy topic) once, with the same guards; its status."""
    allow = allow if isinstance(allow, Allow) else Allow.parse(allow)
    try:
        got = await safe_fetch(url, http=http, allow=allow, method="POST", content=content,
                               headers=headers, who="Calendar", max_bytes=64 << 10)  # fmt: skip
    except SharedFetchError as exc:
        raise FetchError(str(exc)) from exc
    return got.status
