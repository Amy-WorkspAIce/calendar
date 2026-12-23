"""Reminders pushed to people's phones through ntfy.

A loop checks once a minute. For each event with reminders whose time has come (the minutes
before an occurrence's start), it sends one push to the calendar's owner, and to guests who said
yes or maybe, if they set an ntfy topic in Settings. What was sent is remembered, so a restart
doesn't send it twice. Open pages show their own reminders, so ntfy is only for the phone.
"""

import asyncio
import base64
import datetime as dt
import json
import logging

import httpx

from app.calendars import OWNER, Calendars
from app.fetch import FetchError, check_url
from app.times import UTC, expand, zone

log = logging.getLogger(__name__)

LOOKAHEAD = dt.timedelta(days=29)
GRACE = dt.timedelta(minutes=10)


def header_text(text: str) -> str:
    """Headers are ASCII: anything else goes RFC 2047-encoded, which ntfy decodes."""
    if text.isascii():
        return text
    return "=?UTF-8?B?" + base64.b64encode(text.encode()).decode() + "?="


class Reminders:
    def __init__(self, calendars: Calendars):
        self.c = calendars

    def due(self, at: dt.datetime) -> list[dict]:
        """Reminders whose time is in the last few minutes and weren't sent yet."""
        db = self.c.db
        rows = db.rows(
            "SELECT e.*, c.owner AS cal_owner FROM events e JOIN calendars c ON c.id = e.calendar_id "
            "WHERE e.reminders != '[]' AND e.first_utc < ? AND (e.last_utc IS NULL OR e.last_utc > ?)",
            ((at + LOOKAHEAD).timestamp(), at.timestamp()),
        )
        out = []
        for e in rows:
            minutes = json.loads(e["reminders"])
            longest = dt.timedelta(minutes=max(minutes))
            people = [e["cal_owner"]] + [
                a["username"] for a in json.loads(e["attendees"])
                if a.get("status") in ("accepted", "tentative")
            ]  # fmt: skip
            for occ in expand(e, at - GRACE, at + longest + dt.timedelta(minutes=1)):
                start = occ.start_utc()
                for m in minutes:
                    when = start - dt.timedelta(minutes=m)
                    if not (at - GRACE < when <= at):
                        continue
                    for who in people:
                        if db.one(
                            "SELECT 1 AS x FROM reminders_sent WHERE event_id = ? AND occurrence = ? "
                            "AND minutes = ? AND username = ?",
                            (e["id"], occ.key, m, who),
                        ):
                            continue
                        out.append({"event": e, "occurrence": occ, "minutes": m, "owner": who})
        return out

    def mark(self, item: dict) -> None:
        self.c.db.run(
            "INSERT OR IGNORE INTO reminders_sent VALUES (?, ?, ?, ?, ?)",
            (item["event"]["id"], item["occurrence"].key, item["minutes"], item["owner"],
             dt.datetime.now(UTC).timestamp()),
        )  # fmt: skip

    def text(self, item: dict, tz: str) -> tuple[str, str]:
        e, occ = item["event"], item["occurrence"]
        if occ.all_day:
            when = "today" if item["minutes"] < 24 * 60 else occ.start.strftime("%a %d %b")
        else:
            local = occ.start.astimezone(zone(tz))
            when = (
                local.strftime("%H:%M")
                if item["minutes"] < 12 * 60
                else local.strftime("%a %d %b %H:%M")
            )
        message = f"{when}" + (f" · {e['location']}" if e["location"] else "")
        return e["title"], message

    async def send(self, item: dict) -> bool:
        owner = item["owner"]
        key = owner if owner == OWNER else self.c.key_of(owner)
        s = self.c.settings(key)
        url = s.get("ntfy_url")
        if not url:
            return False
        title, message = self.text(item, s["timezone"])
        try:
            url = await check_url(url, self.c.allow)
        except FetchError as exc:
            log.warning("Not sending a reminder to %s's ntfy: %s", owner, exc)
            return False
        headers = {"Title": header_text(title), "Tags": "calendar"}
        if s.get("ntfy_token"):
            headers["Authorization"] = f"Bearer {s['ntfy_token']}"
        try:
            resp = await self.c.http().post(
                url, content=message.encode(), headers=headers, timeout=10, follow_redirects=False
            )
            return resp.status_code < 400
        except httpx.HTTPError as exc:
            log.warning("Couldn't send a reminder through ntfy: %s", exc.__class__.__name__)
            return False

    async def tick(self, at: dt.datetime | None = None) -> int:
        at = at or dt.datetime.now(UTC)
        sent = 0
        for item in self.due(at):
            self.mark(item)
            sent += await self.send(item)
        return sent

    async def run(self) -> None:
        while True:
            try:
                await self.tick()
            except Exception:  # noqa: BLE001
                log.exception("Reminder check failed")
            await asyncio.sleep(60)
