"""Who sees and changes which calendars and events, and every change to them.

**Private by default.** A calendar belongs to one person. They share it with people, or everyone
signed in, as **viewer** (see the events) or **editor** (change them too). Anyone else only sees
*when* its owner is busy (free/busy), never what the events are, and only for calendars the owner
leaves counted as busy.

**Whose calendars.** A person works in their own. The app key and the install's owner share one
set (``@owner``). A hub service account works in its sponsor's calendars (AMY-183); one with only
``calendar:freebusy`` sees just when people are busy.

**Invitations.** An event can invite suite accounts. They see it on their own calendar, answer
yes, no or maybe, and an accepted event counts as busy for them. Only the calendar's owner and
editors change the event; guests only answer.

**Tasks** stays the owner of tasks and time blocks. When Tasks is installed, each person has a
read-only **Tasks** calendar (kind ``tasks``) whose items are read live from Tasks for the range
shown (app.tasks_link): the tasks they're assigned with their progress, and their time blocks.
Nothing is copied, so ticking a task in Tasks shows here within a minute. Time blocks count as
busy (the calendar's free/busy switch); dated tasks never do. A pasted Tasks feed link from
before is replaced by it.
"""

import asyncio
import datetime as dt
import json
import re
import secrets
from collections.abc import Callable
from contextlib import contextmanager
from contextvars import ContextVar

import httpx
from amy_common.identity import current

from app import ics
from app.db import Database, new_id, now
from app.fetch import FetchError, fetch_text, tasks_feed_path
from app.tasks_link import SHOW, TasksLink, TasksUnavailable
from app.times import (
    UTC,
    TimeError,
    bounds,
    describe_rule,
    expand,
    iso_utc,
    parse_date,
    parse_local,
    repeat_rule,
    to_utc,
    until_before,
    zone,
)

OWNER = "@owner"
EVERYONE = "*"
COLORS = ("magenta", "cyan", "violet", "amber", "green", "red", "blue", "gray")
STATUSES = ("accepted", "declined", "tentative", "needs-action")
READ_SCOPES = {"calendar:read", "calendar:write"}
FRESH_SECONDS = 30 * 60
MAX_CALENDARS = 50
MAX_ATTENDEES = 50
MAX_REMINDERS = 5
MAX_REMINDER_MINUTES = 28 * 24 * 60
CONTEXT_PAST_DAYS = 14
CONTEXT_AHEAD_DAYS = 21
CONTEXT_MAX = 60
CONTEXT_DESCRIPTION = 300
USERNAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{1,31}$")
DEFAULT_SETTINGS = {
    "timezone": "UTC",
    "week_start": 1,
    "work_start": 9 * 60,
    "work_end": 17 * 60,
    "work_days": [0, 1, 2, 3, 4],
    "default_reminder": 10,
    "ntfy_url": "",
    "tasks_layer": True,
    "tasks_show": ["assigned"],
}

_for_amy: ContextVar[bool] = ContextVar("calendar_for_amy", default=False)


class CalendarError(ValueError):
    def __init__(self, message: str, status: int = 400):
        super().__init__(message)
        self.status = status


@contextmanager
def as_amy():
    """Changes made inside are credited to Amy."""
    token = _for_amy.set(True)
    try:
        yield
    finally:
        _for_amy.reset(token)


def _when(o: dict, tz, clock: bool = True) -> str:
    """An occurrence's day (and time) in the person's own time zone, for Brain's text."""
    if o["all_day"]:
        return dt.date.fromisoformat(o["start"][:10]).strftime("%a %d %b")
    start = dt.datetime.fromisoformat(o["start"]).astimezone(tz)
    return start.strftime("%a %d %b %H:%M" if clock else "%d %b")


def _loads(value, default):
    try:
        out = json.loads(value) if isinstance(value, str) else value
    except ValueError:
        return default
    return out if isinstance(out, type(default)) else default


def clean_reminders(values) -> list[int]:
    out = set()
    for v in values or []:
        try:
            m = int(v)
        except (TypeError, ValueError) as exc:
            raise CalendarError("A reminder is a number of minutes before the start.") from exc
        if not 0 <= m <= MAX_REMINDER_MINUTES:
            raise CalendarError("A reminder is between 0 minutes and 4 weeks before.")
        out.add(m)
    if len(out) > MAX_REMINDERS:
        raise CalendarError(f"An event can have at most {MAX_REMINDERS} reminders.")
    return sorted(out)


class Calendars:
    def __init__(self, db: Database, identity, sponsor_of: Callable[[str], str | None],
                 http: Callable[[], httpx.AsyncClient], allow: set[str] | None = None,
                 tasks_url: str | None = None, tasks: TasksLink | None = None):  # fmt: skip
        self.db = db
        self.identity = identity
        self.sponsor_of = sponsor_of
        self.http = http
        self.allow = allow or set()
        self.tasks_url = tasks_url
        self.tasks = tasks
        self._refreshing: dict[str, asyncio.Task] = {}

    def owner_name(self) -> str | None:
        return self.identity.owner() if self.identity is not None else None

    def key_of(self, username: str) -> str:
        owner = self.owner_name()
        return OWNER if owner and owner.lower() == username.lower() else username

    def me(self) -> str | None:
        """Whose calendars this request works in; None for a key that may only see free/busy."""
        a = current()
        if a.service:
            return OWNER
        if a.bot:
            if a.scopes is not None and not (READ_SCOPES & set(a.scopes)):
                return None
            sponsor = self.sponsor_of(a.username)
            return self.key_of(sponsor) if sponsor else OWNER
        return self.key_of(a.username)

    def mine(self) -> str:
        me = self.me()
        if me is None:
            raise CalendarError("This key may only see when people are busy.", 403)
        return me

    def person(self) -> str | None:
        """The signed-in person's username (not a key or a bot)."""
        a = current()
        return None if a.service or a.bot else a.username

    def name_of(self, owner: str) -> str | None:
        """The username behind an owner key (None for an install with nobody signed in yet)."""
        return self.owner_name() if owner == OWNER else owner

    def viewer(self) -> str | None:
        """The username whose shares and invitations this request sees."""
        me = self.me()
        return self.name_of(me) if me else None

    def by(self) -> str:
        if _for_amy.get():
            return "amy"
        a = current()
        return "you" if a.service else a.username

    def label_of(self, owner: str) -> str:
        return (self.owner_name() or "the owner") if owner == OWNER else owner

    def settings(self, owner: str | None = None) -> dict:
        owner = owner or self.mine()
        row = self.db.one("SELECT data FROM person_settings WHERE owner = ?", (owner,))
        data = _loads(row["data"], {}) if row else {}
        out = DEFAULT_SETTINGS | {
            k: v for k, v in data.items() if k in DEFAULT_SETTINGS or k == "ntfy_token"
        }
        return out

    def public_settings(self) -> dict:
        s = self.settings()
        token = s.pop("ntfy_token", "")
        return s | {"ntfy_token_set": bool(token)}

    def save_settings(self, patch: dict) -> dict:
        me = self.mine()
        s = self.settings(me)
        if "timezone" in patch:
            zone(patch["timezone"])
            s["timezone"] = patch["timezone"]
        if "week_start" in patch:
            if patch["week_start"] not in (0, 1, 6):
                raise CalendarError("The week starts on Sunday (0), Monday (1) or Saturday (6).")
            s["week_start"] = patch["week_start"]
        for k in ("work_start", "work_end"):
            if k in patch:
                v = int(patch[k])
                if not 0 <= v <= 24 * 60:
                    raise CalendarError("Working hours are between 00:00 and 24:00.")
                s[k] = v
        if s["work_end"] <= s["work_start"]:
            raise CalendarError("Working hours end after they start.")
        if "work_days" in patch:
            days = sorted({int(d) for d in patch["work_days"] if 0 <= int(d) <= 6})
            s["work_days"] = days
        if "default_reminder" in patch:
            v = patch["default_reminder"]
            s["default_reminder"] = None if v is None else clean_reminders([v])[0]
        if "ntfy_url" in patch:
            url = (patch["ntfy_url"] or "").strip()
            if url and not url.startswith(("https://", "http://")):
                raise CalendarError(
                    "The ntfy address is the topic's full URL, like https://ntfy.sh/your-topic."
                )
            s["ntfy_url"] = url[:500]
        if "ntfy_token" in patch:
            s["ntfy_token"] = (patch["ntfy_token"] or "").strip()[:200]
        if "tasks_show" in patch:
            show = [x for x in SHOW if x in (patch["tasks_show"] or [])]
            if not show:
                raise CalendarError(
                    "Show at least one kind of task: assigned, watching or projects."
                )
            s["tasks_show"] = show
        if "tasks_layer" in patch:
            s["tasks_layer"] = bool(patch["tasks_layer"])
        self._put_settings(me, s)
        if "tasks_layer" in patch:
            self.ensure_tasks_layer()
        if self.tasks is not None:
            self.tasks.forget(self.name_of(me))
        return self.public_settings()

    def _put_settings(self, owner: str, s: dict) -> None:
        self.db.run(
            "INSERT INTO person_settings VALUES (?, ?) ON CONFLICT(owner) DO UPDATE SET data = excluded.data",
            (owner, json.dumps(s)),
        )

    def role(self, cal: dict) -> str | None:
        """owner, editor, viewer, or None."""
        me = self.me()
        if me is not None and cal["owner"] == me:
            return "owner"
        name = self.viewer()
        if name and self.identity is not None:
            return self.identity.shared_role("calendar", cal["id"], name)
        return None

    def calendar(self, calendar_id: str, need: str = "viewer") -> tuple[dict, str]:
        cal = self.db.calendar(calendar_id)
        role = self.role(cal) if cal else None
        if cal is None or role is None:
            raise CalendarError("No such calendar.", 404)
        rank = {"viewer": 0, "editor": 1, "owner": 2}
        if rank[role] < rank[need]:
            what = "change its events" if need == "editor" else "change this calendar"
            raise CalendarError(
                f"This is {self.label_of(cal['owner'])}'s calendar; you can't {what}.", 403
            )
        return cal, role

    def visible(self) -> dict[str, str]:
        """Calendar id -> my role, for every calendar I can see."""
        me = self.mine()
        self.ensure_tasks_layer()
        out = {
            r["id"]: "owner"
            for r in self.db.rows("SELECT id FROM calendars WHERE owner = ?", (me,))
        }
        name = self.viewer()
        if name and self.identity is not None:
            for cid, role in self.identity.shared_ids("calendar", name).items():
                out.setdefault(cid, role)
        return out

    def ensure_default(self) -> dict | None:
        """My first calendar, made the first time I use Calendar."""
        me = self.me()
        if me is None:
            return None
        row = self.db.one(
            "SELECT * FROM calendars WHERE owner = ? AND kind = 'own' ORDER BY position, created_at LIMIT 1",
            (me,),
        )
        if row:
            self.ensure_tasks_layer()
            return row
        t = now()
        cid = new_id()
        self.db.insert("calendars", {
            "id": cid, "owner": me, "name": "Personal", "color": "magenta", "kind": "own",
            "url": "", "free_busy": 1, "position": 0, "created_at": t, "updated_at": t,
        })  # fmt: skip
        self.ensure_tasks_layer()
        return self.db.calendar(cid)

    def ensure_tasks_layer(self) -> None:
        """Each person's live Tasks calendar, while Tasks is linked and they haven't turned it
        off; it replaces a Tasks feed link they pasted before."""
        me = self.me()
        if me is None or self.tasks is None:
            return
        row = self.db.one("SELECT id FROM calendars WHERE owner = ? AND kind = 'tasks'", (me,))
        on = self.settings(me)["tasks_layer"]
        if row and not on:
            self.db.run("DELETE FROM calendars WHERE id = ?", (row["id"],))
            self._log("calendar", "Stopped showing your Tasks on your calendar", [], [], None)
        if row or not on:
            return
        t = now()
        self.db.insert("calendars", {
            "id": new_id(), "owner": me, "name": "Tasks", "color": "cyan", "kind": "tasks",
            "url": "", "free_busy": 1, "position": 1000, "created_at": t, "updated_at": t,
        })  # fmt: skip
        pasted = [
            c for c in self.db.rows(
                "SELECT * FROM calendars WHERE owner = ? AND kind = 'subscription'", (me,))
            if tasks_feed_path(c["url"])
        ]  # fmt: skip
        for c in pasted:
            self.db.run("DELETE FROM calendars WHERE id = ?", (c["id"],))
        self._log("calendar", "Your Tasks now show on your calendar by themselves"
                  + (", in place of the Tasks feed link you pasted" if pasted else ""),
                  [], [], None)  # fmt: skip

    def shown_calendar(self, cal: dict, role: str) -> dict:
        mine = role == "owner"
        out = {
            "id": cal["id"],
            "name": cal["name"],
            "color": cal["color"],
            "kind": cal["kind"],
            "tasks": cal["kind"] == "tasks"
            or (cal["kind"] == "subscription" and tasks_feed_path(cal["url"]) is not None),
            "role": role,
            "owner_name": self.label_of(cal["owner"]),
            "mine": mine,
            "free_busy": bool(cal["free_busy"]),
            "fetched_at": cal["fetched_at"],
            "error": cal["error"],
            "url": cal["url"] if mine and not tasks_feed_path(cal["url"]) else "",
            "feed": bool(cal["feed_token"]) if mine else False,
            "position": cal["position"],
        }
        if mine and self.identity is not None and cal["kind"] == "own":
            out["shares"] = [
                {"username": s["username"], "role": s["role"]}
                for s in self.identity.shares("calendar", cal["id"])
            ]
        return out

    def calendars(self) -> list[dict]:
        roles = self.visible()
        if not roles:
            return []
        marks = ",".join("?" * len(roles))
        rows = self.db.rows(
            f"SELECT * FROM calendars WHERE id IN ({marks}) ORDER BY owner != ?, position, created_at",
            [*roles, self.mine()],
        )
        return [self.shown_calendar(c, roles[c["id"]]) for c in rows]

    def _clean_calendar(self, data: dict, partial: bool = False) -> dict:
        out = {}
        if "name" in data or not partial:
            name = " ".join(str(data.get("name") or "").split())[:100]
            if not name:
                raise CalendarError("Give the calendar a name.")
            out["name"] = name
        if "color" in data or not partial:
            color = data.get("color") or COLORS[0]
            if color not in COLORS:
                raise CalendarError(f"The color is one of {', '.join(COLORS)}.")
            out["color"] = color
        if "free_busy" in data:
            out["free_busy"] = 1 if data["free_busy"] else 0
        return out

    def _log(self, action: str, summary: str, calendar_ids: list[str], event_ids: list[str],
             before: dict | None, owner: str | None = None) -> None:  # fmt: skip
        self.db.log(
            owner or self.mine(), self.by(), action, summary, calendar_ids, event_ids, before
        )

    def create_calendar(self, data: dict) -> dict:
        me = self.mine()
        if (
            self.db.one("SELECT COUNT(*) AS n FROM calendars WHERE owner = ?", (me,))["n"]
            >= MAX_CALENDARS
        ):
            raise CalendarError(f"You can have at most {MAX_CALENDARS} calendars.")
        fields = self._clean_calendar(data)
        t = now()
        cid = new_id()
        last = self.db.one("SELECT MAX(position) AS p FROM calendars WHERE owner = ?", (me,))["p"]
        self.db.insert("calendars", {
            "id": cid, "owner": me, "kind": "own", "url": "", "free_busy": 1,
            "position": (last or 0) + 1, "created_at": t, "updated_at": t, **fields,
        })  # fmt: skip
        self._log("calendar", f"Made the calendar {fields['name']}", [], [], None)
        return self.shown_calendar(self.db.calendar(cid), "owner")

    async def subscribe(self, data: dict) -> dict:
        me = self.mine()
        url = str(data.get("url") or "").strip()
        if not url:
            raise CalendarError("Paste the calendar's address (ICS, webcal or a Tasks feed link).")
        if len(url) > 2000:
            raise CalendarError("That address is too long.")
        try:
            body = await fetch_text(self.http(), url, self.allow, self.tasks_url)
            ics.occurrences(body, dt.datetime.now(UTC), dt.datetime.now(UTC) + dt.timedelta(days=1))
        except (FetchError, ics.IcsError) as exc:
            raise CalendarError(str(exc)) from exc
        if tasks_feed_path(url) and not self.tasks_url:
            raise CalendarError(
                "Calendar isn't linked to Tasks yet. Reinstall Calendar from the Admin Dashboard "
                "so it gets Tasks' address."
            )
        name = (
            data.get("name")
            or ("Tasks" if tasks_feed_path(url) else ics.calendar_name(body))
            or "Subscribed calendar"
        )
        fields = self._clean_calendar(
            {
                "name": name,
                "color": data.get("color") or ("cyan" if tasks_feed_path(url) else "violet"),
            }
        )
        t = now()
        cid = new_id()
        self.db.insert("calendars", {
            "id": cid, "owner": me, "kind": "subscription", "url": url, "body": body,
            "fetched_at": t, "error": None, "free_busy": 0 if tasks_feed_path(url) else 1,
            "position": 1000, "created_at": t, "updated_at": t, **fields,
        })  # fmt: skip
        self._log("calendar", f"Subscribed to {fields['name']}", [], [], None)
        return self.shown_calendar(self.db.calendar(cid), "owner")

    async def refresh(self, calendar_id: str) -> dict:
        cal, role = self.calendar(calendar_id)
        if cal["kind"] != "subscription":
            raise CalendarError("Only a subscribed calendar is fetched again.")
        await self._refresh(cal)
        return self.shown_calendar(self.db.calendar(calendar_id), role)

    async def _refresh(self, cal: dict) -> None:
        try:
            body = await fetch_text(self.http(), cal["url"], self.allow, self.tasks_url)
            ics.occurrences(body, dt.datetime.now(UTC), dt.datetime.now(UTC) + dt.timedelta(days=1))
            self.db.run(
                "UPDATE calendars SET body = ?, fetched_at = ?, error = NULL WHERE id = ?",
                (body, now(), cal["id"]),
            )
        except (FetchError, ics.IcsError) as exc:
            self.db.run(
                "UPDATE calendars SET fetched_at = ?, error = ? WHERE id = ?",
                (now(), str(exc), cal["id"]),
            )

    def update_calendar(self, calendar_id: str, patch: dict) -> dict:
        cal, role = self.calendar(calendar_id, "owner")
        fields = self._clean_calendar(patch, partial=True)
        if "position" in patch:
            fields["position"] = int(patch["position"])
        self.db.update("calendars", calendar_id, fields | {"updated_at": now()})
        self._log("calendar", f"Changed the calendar {cal['name']}", [], [], None)
        return self.shown_calendar(self.db.calendar(calendar_id), role)

    def delete_calendar(self, calendar_id: str) -> None:
        cal, _ = self.calendar(calendar_id, "owner")
        if cal["kind"] == "tasks":
            s = self.settings(cal["owner"])
            self._put_settings(cal["owner"], s | {"tasks_layer": False})
            self.ensure_tasks_layer()
            return
        mine = self.db.rows(
            "SELECT id FROM calendars WHERE owner = ? AND kind = 'own'", (cal["owner"],)
        )
        if cal["kind"] == "own" and len(mine) <= 1:
            raise CalendarError("This is your only calendar. Make another before deleting it.")
        before = self.db.snapshot([calendar_id], [])
        self.db.run("DELETE FROM calendars WHERE id = ?", (calendar_id,))
        if self.identity is not None:
            self.identity.forget_item("calendar", calendar_id)
        n = len(before["events"]) if before else 0
        self._log("delete", f"Deleted the calendar {cal['name']}" + (f" and its {n} events" if n else ""),
                  [calendar_id], [], before)  # fmt: skip

    def share(self, calendar_id: str, username: str, role: str | None) -> list[dict]:
        cal, _ = self.calendar(calendar_id, "owner")
        if cal["kind"] != "own":
            raise CalendarError("Only a calendar kept in Calendar can be shared.")
        if self.identity is None:
            raise CalendarError("Sharing needs people to sign in through the hub.")
        try:
            rows = self.identity.set_share(
                "calendar", calendar_id, username, role, self.by(), self.name_of(cal["owner"])
            )
        except ValueError as exc:
            raise CalendarError(str(exc), getattr(exc, "status", 400)) from exc
        who = "everyone" if username.strip().lower() in ("*", "everyone", "all") else username
        self._log("share", f"{'Shared' if role else 'Stopped sharing'} {cal['name']} with {who}"
                  + (f" as {role}" if role else ""), [], [], None)  # fmt: skip
        return [{"username": r["username"], "role": r["role"]} for r in rows]

    def feed(self, calendar_id: str, on: bool) -> str | None:
        """Turn the calendar's private feed address on (a new one each time) or off."""
        cal, _ = self.calendar(calendar_id, "owner")
        if cal["kind"] != "own":
            raise CalendarError("Only a calendar kept in Calendar has a feed.")
        token = secrets.token_urlsafe(24) if on else None
        self.db.run("UPDATE calendars SET feed_token = ? WHERE id = ?", (token, calendar_id))
        return token

    def feed_ics(self, token: str) -> str | None:
        token = token.removesuffix(".ics")
        if not token or len(token) > 100:
            return None
        cal = self.db.one("SELECT * FROM calendars WHERE feed_token = ?", (token,))
        if cal is None:
            return None
        return self._export(cal)

    def _export(self, cal: dict) -> str:
        rows = self.db.rows("SELECT * FROM events WHERE calendar_id = ?", (cal["id"],))
        return ics.write(cal["name"], [self._stored(r) for r in rows])

    def export(self, calendar_id: str) -> tuple[str, str]:
        cal, _ = self.calendar(calendar_id)
        if cal["kind"] != "own":
            raise CalendarError("A subscribed calendar is exported from where it comes from.")
        return cal["name"], self._export(cal)

    def import_file(self, calendar_id: str, text: str) -> dict:
        """Add a file's events to a calendar; an event already there (same UID) is updated."""
        cal, _ = self.calendar(calendar_id, "editor")
        if cal["kind"] != "own":
            raise CalendarError("Events can only be added to a calendar kept in Calendar.")
        tz = self.settings()["timezone"]
        try:
            _, items = ics.parse_file(text, tz)
        except ics.IcsError as exc:
            raise CalendarError(str(exc)) from exc
        if not items:
            raise CalendarError("No events found in that file.")
        existing = {r["uid"]: r["id"] for r in self.db.rows(
            "SELECT id, uid FROM events WHERE calendar_id = ? AND recurrence_of IS NULL", (calendar_id,))}  # fmt: skip
        overrides = {(r["recurrence_of"], r["recurrence_start"]): r["id"] for r in self.db.rows(
            "SELECT id, recurrence_of, recurrence_start FROM events WHERE calendar_id = ? AND recurrence_of IS NOT NULL",
            (calendar_id,))}  # fmt: skip
        before_ids = list(existing.values()) + list(overrides.values())
        before = self.db.snapshot([], before_ids)
        created = updated = 0
        problems: list[str] = []
        series = [i for i in items if not i["recurrence_start"]]
        moved = [i for i in items if i["recurrence_start"]]
        touched: list[str] = []
        for item in series + moved:
            parent = None
            if item["recurrence_start"]:
                parent = existing.get(item["uid"])
                if parent is None:
                    item = item | {"recurrence_start": None}
            try:
                row = self._row(item | {"calendar_id": calendar_id}, tz)
            except (CalendarError, TimeError) as exc:
                problems.append(f"{item['title']}: {exc}")
                continue
            if parent:
                row["recurrence_of"] = parent
                row["recurrence_start"] = item["recurrence_start"]
                p = self.db.event(parent)
                keys = _loads(p["exdates"], [])
                if item["recurrence_start"] not in keys:
                    self.db.update(
                        "events", parent, {"exdates": json.dumps([*keys, item["recurrence_start"]])}
                    )
                eid = overrides.get((parent, item["recurrence_start"]))
            else:
                eid = existing.get(item["uid"]) if item["uid"] else None
            if eid:
                row.pop("id")
                row.pop("created_at")
                row.pop("created_by")
                self.db.update("events", eid, row)
                updated += 1
                touched.append(eid)
            else:
                self.db.insert("events", row)
                created += 1
                touched.append(row["id"])
                if not parent and item["uid"]:
                    existing[item["uid"]] = row["id"]
        if created or updated:
            self._log(
                "import",
                f"Imported {created + updated} events into {cal['name']}",
                [],
                touched,
                before,
            )
        return {"created": created, "updated": updated, "problems": problems[:20]}

    def _stored(self, r: dict) -> dict:
        return r | {
            "all_day": bool(r["all_day"]),
            "busy": bool(r["busy"]),
            "exdates": _loads(r["exdates"], []),
            "reminders": _loads(r["reminders"], []),
            "attendees": _loads(r["attendees"], []),
        }

    def _row(self, data: dict, tz_default: str, base: dict | None = None) -> dict:
        """An events row from what was given (checked), on top of ``base`` for a change."""
        b = dict(base or {})
        merged = b | {
            k: v for k, v in data.items() if v is not None or k in ("location", "description")
        }
        title = " ".join(str(merged.get("title") or "").split())[:300]
        if not title:
            raise CalendarError("Give the event a title.")
        all_day = bool(merged.get("all_day"))
        tz = merged.get("tz") or tz_default
        zone(tz)
        start_text = str(merged.get("start") or "")
        end_text = str(merged.get("end") or "")
        if all_day:
            start = parse_date(start_text)
            end = parse_date(end_text) if end_text else start + dt.timedelta(days=1)
            if end <= start:
                end = start + dt.timedelta(days=1)
            start_v, end_v = start.isoformat(), end.isoformat()
        else:
            if not start_text:
                raise CalendarError("Say when the event starts.")
            start = (
                parse_local(start_text)
                if "T" in start_text.replace(" ", "T")
                else dt.datetime.combine(parse_date(start_text), dt.time(9))
            )
            end = (
                parse_local(end_text)
                if end_text and "T" in end_text.replace(" ", "T")
                else start + dt.timedelta(hours=1)
            )
            if end < start:
                raise CalendarError("The event ends before it starts.")
            if end - start > dt.timedelta(days=366):
                raise CalendarError("An event is at most a year long.")
            start_v, end_v = start.strftime("%Y-%m-%dT%H:%M"), end.strftime("%Y-%m-%dT%H:%M")
        rule = repeat_rule(merged.get("rrule")) if merged.get("rrule") else ""
        attendees = self._attendees(data.get("attendees"), _loads(b.get("attendees"), []))
        t = now()
        row = {
            "id": b.get("id") or new_id(),
            "calendar_id": merged["calendar_id"],
            "uid": b.get("uid") or merged.get("uid") or f"{new_id()}@amy-workspaice",
            "title": title,
            "description": str(merged.get("description") or "")[:20000],
            "location": str(merged.get("location") or "")[:500],
            "all_day": 1 if all_day else 0,
            "start": start_v,
            "end": end_v,
            "tz": "UTC" if all_day and not merged.get("tz") else tz,
            "rrule": rule,
            "exdates": json.dumps(_loads(merged.get("exdates"), [])),
            "recurrence_of": merged.get("recurrence_of"),
            "recurrence_start": merged.get("recurrence_start"),
            "reminders": json.dumps(clean_reminders(_loads(merged.get("reminders"), []))),
            "attendees": json.dumps(attendees),
            "busy": 1 if merged.get("busy", True) not in (False, 0) else 0,
            "created_by": b.get("created_by") or self.by(),
            "created_at": b.get("created_at") or t,
            "updated_at": t,
        }
        try:
            first, last = bounds(row)
        except (ValueError, TypeError) as exc:
            raise CalendarError(f"That repeat doesn't work with this start: {exc}.") from exc
        row["first_utc"], row["last_utc"] = first, last
        return row

    def _attendees(self, given, existing: list[dict]) -> list[dict]:
        if given is None:
            return existing
        status = {a["username"].lower(): a.get("status", "needs-action") for a in existing}
        out: dict[str, dict] = {}
        for a in given:
            name = (a.get("username") if isinstance(a, dict) else str(a)).strip().lstrip("@")
            if not USERNAME.match(name):
                raise CalendarError(f"'{name}' isn't a suite username.")
            out[name.lower()] = {
                "username": name,
                "status": status.get(name.lower(), "needs-action"),
            }
        if len(out) > MAX_ATTENDEES:
            raise CalendarError(f"An event can invite at most {MAX_ATTENDEES} people.")
        return list(out.values())

    def _sync_invitations(self, row: dict) -> None:
        names = [a["username"] for a in _loads(row["attendees"], [])]
        with self.db.connect() as conn:
            conn.execute("DELETE FROM invitations WHERE event_id = ?", (row["id"],))
            for n in names:
                conn.execute("INSERT OR IGNORE INTO invitations VALUES (?, ?)", (row["id"], n))

    def _write_event(self, row: dict, new: bool) -> None:
        if new:
            self.db.insert("events", row)
        else:
            fields = {k: v for k, v in row.items() if k not in ("id", "created_at", "created_by")}
            self.db.update("events", row["id"], fields)
        self._sync_invitations(row)

    def event(self, event_id: str, need: str = "viewer") -> tuple[dict, str]:
        """An event and my role on it ('guest' if I'm only invited)."""
        e = self.db.event(event_id)
        if e is None:
            raise CalendarError("No such event.", 404)
        cal = self.db.calendar(e["calendar_id"])
        role = self.role(cal) if cal else None
        if role is None:
            name = self.viewer()
            if name and self.db.one(
                "SELECT 1 AS x FROM invitations WHERE event_id = ? AND username = ?",
                (event_id, name),
            ):
                role = "guest"
        if role is None:
            raise CalendarError("No such event.", 404)
        if need == "editor" and role not in ("owner", "editor"):
            raise CalendarError(
                "You're a guest at this event: you can answer the invitation, but only "
                f"{self.label_of(cal['owner'])} changes it.",
                403,
            )
        return e, role

    def create_event(self, data: dict) -> dict:
        cid = data.get("calendar_id")
        if not cid:
            default = self.ensure_default()
            if default is None:
                raise CalendarError("This key may only see when people are busy.", 403)
            cid = default["id"]
        cal, _ = self.calendar(cid, "editor")
        if cal["kind"] != "own":
            raise CalendarError(
                "That calendar is subscribed from elsewhere; add events to one of yours."
            )
        s = self.settings()
        if data.get("reminders") is None:
            data = data | {
                "reminders": [] if s["default_reminder"] is None else [s["default_reminder"]]
            }
        row = self._row(
            data
            | {"calendar_id": cid, "exdates": [], "recurrence_of": None, "recurrence_start": None},
            s["timezone"],
        )
        self._write_event(row, new=True)
        self._log("create", f"Added {row['title']}", [], [row["id"]], {"calendars": [], "events": [], "invitations": []},
                  owner=self.mine())  # fmt: skip
        return self.detail(row["id"])

    def _occurrence_bounds(self, e: dict, key: str) -> tuple[str, str]:
        """The wall-clock start and end of one occurrence of a series, by its key."""
        if e["all_day"]:
            length = parse_date(e["end"]) - parse_date(e["start"])
            start = parse_date(key)
            return start.isoformat(), (start + length).isoformat()
        length = parse_local(e["end"]) - parse_local(e["start"])
        start = parse_local(key)
        return key, (start + length).strftime("%Y-%m-%dT%H:%M")

    def _check_occurrence(self, e: dict, key: str) -> None:
        first = (
            to_utc(parse_local(key), e["tz"])
            if not e["all_day"]
            else dt.datetime.combine(parse_date(key), dt.time(), UTC)
        )
        found = expand(
            self._stored(e) | {"exdates": "[]"},
            first - dt.timedelta(minutes=1),
            first + dt.timedelta(minutes=1),
        )
        if not any(o.key == key for o in found):
            raise CalendarError("That event doesn't happen then.")

    def update_event(self, event_id: str, patch: dict, occurrence: str | None = None,
                     scope: str = "all") -> dict:  # fmt: skip
        e, _ = self.event(event_id, "editor")
        tz = self.settings()["timezone"]
        if patch.get("calendar_id") and patch["calendar_id"] != e["calendar_id"]:
            target, _ = self.calendar(patch["calendar_id"], "editor")
            if target["kind"] != "own":
                raise CalendarError("Move it to a calendar kept in Calendar.")
            if e["rrule"] and scope == "one":
                raise CalendarError(
                    "Move the whole series to another calendar, not one occurrence."
                )
        if not e["rrule"] or not occurrence:
            return self._change(e, patch, tz)
        self._check_occurrence(e, occurrence)
        if scope == "one":
            return self._change_one(e, occurrence, patch, tz)
        if scope == "following" and occurrence != self._first_key(e):
            return self._change_following(e, occurrence, patch, tz)
        return self._change_all(e, occurrence, patch, tz)

    def _first_key(self, e: dict) -> str:
        return e["start"]

    def _change(self, e: dict, patch: dict, tz: str) -> dict:
        before = self.db.snapshot([], [e["id"]])
        row = self._row(patch, tz, base=e)
        self._write_event(row, new=False)
        self._log("update", f"Changed {row['title']}", [], [e["id"]], before)
        return self.detail(e["id"])

    def _change_one(self, e: dict, key: str, patch: dict, tz: str) -> dict:
        before = self.db.snapshot([], [e["id"]])
        start, end = self._occurrence_bounds(e, key)
        base = e | {"id": None, "uid": e["uid"], "rrule": "", "exdates": "[]", "start": start, "end": end,
                    "recurrence_of": e["id"], "recurrence_start": key, "created_at": None, "created_by": None}  # fmt: skip
        row = self._row({k: v for k, v in patch.items() if k != "rrule"}, tz, base=base)
        row["rrule"] = ""
        keys = _loads(e["exdates"], [])
        self.db.update(
            "events", e["id"], {"exdates": json.dumps([*keys, key]), "updated_at": now()}
        )
        self._write_event(row, new=True)
        self._log(
            "update", f"Changed {row['title']} on {key[:10]}", [], [e["id"], row["id"]], before
        )
        return self.detail(row["id"])

    def _shift(self, e: dict, key: str, patch: dict) -> dict:
        """For a change to the whole series made on one occurrence: move the series by as much
        as that occurrence moved, and keep the new length."""
        if "start" not in patch:
            return patch
        occ_start, occ_end = self._occurrence_bounds(e, key)
        out = dict(patch)
        all_day = bool(patch.get("all_day", e["all_day"]))
        if all_day != bool(e["all_day"]):
            return out
        if all_day:
            delta = parse_date(patch["start"]) - parse_date(occ_start)
            length = (
                (parse_date(patch["end"]) - parse_date(patch["start"]))
                if patch.get("end")
                else (parse_date(occ_end) - parse_date(occ_start))
            )
            new_start = parse_date(e["start"]) + delta
            out["start"], out["end"] = new_start.isoformat(), (new_start + length).isoformat()
            shift = lambda k: (parse_date(k) + delta).isoformat()  # noqa: E731
        else:
            delta = parse_local(patch["start"]) - parse_local(occ_start)
            length = (
                (parse_local(patch["end"]) - parse_local(patch["start"]))
                if patch.get("end")
                else (parse_local(occ_end) - parse_local(occ_start))
            )
            new_start = parse_local(e["start"]) + delta
            out["start"] = new_start.strftime("%Y-%m-%dT%H:%M")
            out["end"] = (new_start + length).strftime("%Y-%m-%dT%H:%M")
            shift = lambda k: (parse_local(k) + delta).strftime("%Y-%m-%dT%H:%M")  # noqa: E731
        if delta:
            out["exdates"] = [shift(k) for k in _loads(e["exdates"], [])]
            out["_shift"] = shift
        return out

    def _change_all(self, e: dict, key: str, patch: dict, tz: str) -> dict:
        moved = self.db.rows("SELECT * FROM events WHERE recurrence_of = ?", (e["id"],))
        before = self.db.snapshot([], [e["id"]] + [m["id"] for m in moved])
        p = self._shift(e, key, patch)
        shift = p.pop("_shift", None)
        row = self._row(p, tz, base=e)
        self._write_event(row, new=False)
        if shift:
            for m in moved:
                self.db.update(
                    "events", m["id"], {"recurrence_start": shift(m["recurrence_start"])}
                )
        self._log(
            "update",
            f"Changed every {row['title']}",
            [],
            [e["id"]] + [m["id"] for m in moved],
            before,
        )
        return self.detail(e["id"])

    def _change_following(self, e: dict, key: str, patch: dict, tz: str) -> dict:
        before = self.db.snapshot([], [e["id"]])
        if e["all_day"]:
            cut = dt.datetime.combine(parse_date(key), dt.time(), UTC)
        else:
            cut = to_utc(parse_local(key), e["tz"])
        rule = e["rrule"]
        new_rule = rule
        if "COUNT=" in rule:
            done = len(
                expand(
                    self._stored(e) | {"exdates": "[]"},
                    dt.datetime(1970, 1, 1, tzinfo=UTC),
                    cut,
                    limit=100000,
                )
            )
            count = int(re.search(r"COUNT=(\d+)", rule).group(1))
            new_rule = re.sub(r"COUNT=\d+", f"COUNT={max(1, count - done)}", rule)
        keys = _loads(e["exdates"], [])
        old_keys = [k for k in keys if k < key]
        new_keys = [k for k in keys if k >= key]
        self.db.update("events", e["id"], {"rrule": until_before(rule, cut) if not e["all_day"] else _until_day(rule, parse_date(key)),
                                           "exdates": json.dumps(old_keys), "updated_at": now()})  # fmt: skip
        cut_row = self.db.event(e["id"])
        first, last = bounds(cut_row)
        self.db.update("events", e["id"], {"first_utc": first, "last_utc": last})
        start, end = self._occurrence_bounds(e, key)
        base = e | {"id": None, "uid": None, "rrule": new_rule, "exdates": json.dumps(new_keys), "start": start,
                    "end": end, "created_at": None, "created_by": None}  # fmt: skip
        p = self._shift(base | {"start": start, "end": end}, key, patch)
        p.pop("_shift", None)
        row = self._row(p, tz, base=base)
        self._write_event(row, new=True)
        self.db.run("UPDATE events SET recurrence_of = ? WHERE recurrence_of = ? AND recurrence_start >= ?",
                    (row["id"], e["id"], key))  # fmt: skip
        self._log(
            "update", f"Changed {row['title']} from {key[:10]} on", [], [e["id"], row["id"]], before
        )
        return self.detail(row["id"])

    def delete_event(
        self, event_id: str, occurrence: str | None = None, scope: str = "all"
    ) -> None:
        e, _ = self.event(event_id, "editor")
        if e["recurrence_of"] and scope == "one":
            before = self.db.snapshot([], [e["id"]])
            self.db.run("DELETE FROM events WHERE id = ?", (e["id"],))
            self._log(
                "delete",
                f"Deleted {e['title']} on {e['recurrence_start'][:10]}",
                [],
                [e["id"]],
                before,
            )
            return
        if e["recurrence_of"] and scope in ("all", "following"):
            parent = self.db.event(e["recurrence_of"])
            if parent is not None:
                return self.delete_event(parent["id"], e["recurrence_start"], scope)
        if (
            e["rrule"]
            and occurrence
            and (scope == "one" or (scope == "following" and occurrence != e["start"]))
        ):
            self._check_occurrence(e, occurrence)
            before = self.db.snapshot([], [e["id"]])
            if scope == "one":
                keys = _loads(e["exdates"], [])
                self.db.update(
                    "events",
                    e["id"],
                    {"exdates": json.dumps([*keys, occurrence]), "updated_at": now()},
                )
                self._log(
                    "delete", f"Deleted {e['title']} on {occurrence[:10]}", [], [e["id"]], before
                )
                return
            cut = (
                dt.datetime.combine(parse_date(occurrence), dt.time(), UTC)
                if e["all_day"]
                else to_utc(parse_local(occurrence), e["tz"])
            )
            rule = (
                until_before(e["rrule"], cut)
                if not e["all_day"]
                else _until_day(e["rrule"], parse_date(occurrence))
            )
            moved = [m["id"] for m in self.db.rows(
                "SELECT id FROM events WHERE recurrence_of = ? AND recurrence_start >= ?", (e["id"], occurrence))]  # fmt: skip
            before = self.db.snapshot([], [e["id"], *moved])
            self.db.update("events", e["id"], {"rrule": rule, "updated_at": now()})
            first, last = bounds(self.db.event(e["id"]))
            self.db.update("events", e["id"], {"first_utc": first, "last_utc": last})
            for m in moved:
                self.db.run("DELETE FROM events WHERE id = ?", (m,))
            self._log(
                "delete",
                f"Deleted {e['title']} from {occurrence[:10]} on",
                [],
                [e["id"], *moved],
                before,
            )
            return
        moved = [
            m["id"]
            for m in self.db.rows("SELECT id FROM events WHERE recurrence_of = ?", (e["id"],))
        ]
        before = self.db.snapshot([], [e["id"], *moved])
        self.db.run("DELETE FROM events WHERE id = ? OR recurrence_of = ?", (e["id"], e["id"]))
        self._log("delete", f"Deleted {e['title']}", [], [e["id"], *moved], before)

    def respond(self, event_id: str, status: str) -> dict:
        if status not in STATUSES[:3]:
            raise CalendarError("Answer accepted, declined or tentative.")
        e, _ = self.event(event_id)
        name = self.viewer() or ""
        attendees = _loads(e["attendees"], [])
        found = False
        for a in attendees:
            if a["username"].lower() == name.lower():
                a["status"] = status
                found = True
        if not found:
            raise CalendarError("You aren't invited to this event.")
        self.db.update("events", event_id, {"attendees": json.dumps(attendees)})
        return self.detail(event_id)

    def detail(self, event_id: str) -> dict:
        """One stored event (a series, not an occurrence) as the API shows it."""
        e, role = self.event(event_id)
        cal = self.db.calendar(e["calendar_id"])
        s = self._stored(e)
        name = (self.viewer() or "").lower()
        mine = next((a["status"] for a in s["attendees"] if a["username"].lower() == name), None)
        return {
            "id": e["id"],
            "calendar_id": e["calendar_id"],
            "calendar": cal["name"],
            "color": cal["color"],
            "organizer": self.label_of(cal["owner"]),
            "title": e["title"],
            "description": e["description"],
            "location": e["location"],
            "all_day": s["all_day"],
            "start": e["start"],
            "end": e["end"],
            "tz": e["tz"],
            "rrule": e["rrule"],
            "repeat": describe_rule(e["rrule"]),
            "exdates": s["exdates"],
            "recurrence_of": e["recurrence_of"],
            "recurrence_start": e["recurrence_start"],
            "reminders": s["reminders"],
            "attendees": s["attendees"],
            "my_status": mine,
            "busy": s["busy"],
            "role": role,
            "can_edit": role in ("owner", "editor"),
            "created_by": e["created_by"],
            "created_at": e["created_at"],
            "updated_at": e["updated_at"],
        }

    def _occurrence_out(self, e: dict, occ, cal: dict, role: str, source: str) -> dict:
        s = self._stored(e)
        name = (self.viewer() or "").lower()
        mine = next((a["status"] for a in s["attendees"] if a["username"].lower() == name), None)
        start = occ.start.isoformat() if occ.all_day else iso_utc(occ.start)
        end = occ.end.isoformat() if occ.all_day else iso_utc(occ.end)
        return {
            "id": f"{e['id']}:{occ.key}" if e["rrule"] else e["id"],
            "event_id": e["id"],
            "occurrence": occ.key if e["rrule"] else None,
            "calendar_id": cal["id"],
            "calendar": cal["name"],
            "color": cal["color"],
            "title": e["title"],
            "location": e["location"],
            "description": e["description"],
            "all_day": occ.all_day,
            "start": start,
            "end": end,
            "tz": e["tz"],
            "recurring": bool(e["rrule"] or e["recurrence_of"]),
            "repeat": describe_rule(e["rrule"]),
            "reminders": s["reminders"],
            "attendees": s["attendees"],
            "my_status": mine,
            "busy": s["busy"],
            "source": source,
            "can_edit": role in ("owner", "editor"),
            "tasks": False,
        }

    def _sub_out(self, item: dict, cal: dict) -> dict:
        start = item["start"].isoformat() if item["all_day"] else iso_utc(item["start"])
        end = item["end"].isoformat() if item["all_day"] else iso_utc(item["end"])
        return {
            "id": f"sub:{cal['id']}:{item['uid']}:{start}",
            "event_id": None,
            "occurrence": None,
            "calendar_id": cal["id"],
            "calendar": cal["name"],
            "color": cal["color"],
            "title": item["title"],
            "location": item["location"],
            "description": item["description"],
            "all_day": item["all_day"],
            "start": start,
            "end": end,
            "tz": "UTC",
            "recurring": False,
            "repeat": "",
            "reminders": [],
            "attendees": [],
            "my_status": None,
            "busy": item["busy"],
            "source": "subscription",
            "can_edit": False,
            "tasks": tasks_feed_path(cal["url"]) is not None,
        }

    async def _tasks_of(self, cal: dict, first: dt.datetime, last: dt.datetime) -> dict:
        """What the Tasks calendar's owner has in Tasks for ``[first, last)``, read live."""
        owner = cal["owner"]
        s = self.settings(owner)
        z = zone(s["timezone"])
        days = (first.astimezone(z).date(), (last - dt.timedelta(seconds=1)).astimezone(z).date())
        try:
            data = await self.tasks.items(self.name_of(owner), *days, s["tasks_show"])
        except TasksUnavailable as exc:
            if cal["error"] != str(exc):
                self.db.update("calendars", cal["id"], {"error": str(exc)})
            return {"items": [], "blocks": [], "zone": z}
        if cal["error"] or not cal["fetched_at"] or cal["fetched_at"] < now() - 60:
            self.db.update("calendars", cal["id"], {"error": None, "fetched_at": now()})
        return data | {"zone": z}

    def _task_out(self, cal: dict, item: dict, all_day: bool, start: str, end: str,
                  busy: bool, task: dict) -> dict:  # fmt: skip
        return {
            "id": f"tasks:{cal['id']}:{task['kind']}:{task['id']}",
            "event_id": None,
            "occurrence": None,
            "calendar_id": cal["id"],
            "calendar": cal["name"],
            "color": cal["color"],
            "title": item["title"],
            "location": "",
            "description": task.get("project") or "",
            "all_day": all_day,
            "start": start,
            "end": end,
            "tz": "UTC",
            "recurring": False,
            "repeat": "",
            "reminders": [],
            "attendees": [],
            "my_status": None,
            "busy": busy,
            "source": "tasks",
            "can_edit": False,
            "tasks": True,
            "task": task,
        }

    async def _tasks_occurrences(self, cal: dict, first: dt.datetime,
                                 last: dt.datetime) -> list[dict]:  # fmt: skip
        data = await self._tasks_of(cal, first, last)
        z = data["zone"]
        out = []
        for i in data["items"]:
            end = dt.date.fromisoformat(i["end"]) + dt.timedelta(days=1)
            task = {
                "kind": "task", "id": i["id"], "key": i["key"], "path": i["path"],
                "project": i["project"], "status": i["status"], "done": i["done"],
                "overdue": i["overdue"], "blocked": i["blocked"], "progress": i["progress"],
                "milestone": i["milestone"], "starts_only": i["starts_only"], "why": i["why"],
                "list": i["list"],
            }  # fmt: skip
            out.append(self._task_out(cal, i, True, i["start"], end.isoformat(), False, task))
        for b in data["blocks"]:
            day = dt.date.fromisoformat(b["day"])
            start = dt.datetime.combine(day, dt.time.fromisoformat(b["start"]), z)
            stop = start + dt.timedelta(minutes=b["minutes"])
            if stop <= first or start >= last:
                continue
            task = {
                "kind": "block", "id": b["id"], "key": b["task"], "path": b["path"],
                "project": b["project"] or "", "done": b["done"], "status": "",
                "overdue": False, "blocked": False, "progress": None, "milestone": False,
                "starts_only": False, "why": "planned", "list": False,
            }  # fmt: skip
            out.append(self._task_out(cal, b, False, iso_utc(start), iso_utc(stop),
                                      bool(cal["free_busy"]), task))  # fmt: skip
        return out

    async def _fresh(self, cals: list[dict]) -> list[dict]:
        stale = [
            c
            for c in cals
            if c["kind"] == "subscription" and (c["fetched_at"] or 0) < now() - FRESH_SECONDS
        ]
        if stale:
            await asyncio.gather(*(self._refresh(c) for c in stale))
            ids = [c["id"] for c in cals]
            marks = ",".join("?" * len(ids))
            cals = self.db.rows(f"SELECT * FROM calendars WHERE id IN ({marks})", ids)
        return cals

    def _events_in(
        self, calendar_ids: list[str], first: dt.datetime, last: dt.datetime
    ) -> list[dict]:
        if not calendar_ids:
            return []
        marks = ",".join("?" * len(calendar_ids))
        return self.db.rows(
            f"SELECT * FROM events WHERE calendar_id IN ({marks}) AND first_utc < ? "
            "AND (last_utc IS NULL OR last_utc > ?)",
            [*calendar_ids, last.timestamp() + 86400, first.timestamp() - 86400],
        )

    async def occurrences(self, first: dt.datetime, last: dt.datetime, calendar_ids: list[str] | None = None,
                          invitations: bool = True, q: str = "") -> list[dict]:  # fmt: skip
        """Everything I can see happening in ``[first, last)``: my calendars, ones shared with
        me, subscriptions, and events I'm invited to."""
        if last <= first:
            raise CalendarError("The end of the range is after its start.")
        if last - first > dt.timedelta(days=400):
            raise CalendarError("Ask for at most 400 days at a time.")
        roles = self.visible()
        ids = [c for c in roles if calendar_ids is None or c in calendar_ids]
        cals = self.db.rows(
            f"SELECT * FROM calendars WHERE id IN ({','.join('?' * len(ids))})", ids
        ) if ids else []  # fmt: skip
        cals = await self._fresh(cals)
        by_id = {c["id"]: c for c in cals}
        out = []
        own = [c["id"] for c in cals if c["kind"] == "own"]
        for e in self._events_in(own, first, last):
            cal = by_id[e["calendar_id"]]
            role = roles[cal["id"]]
            source = "own" if role == "owner" else "shared"
            for occ in expand(e, first, last):
                out.append(self._occurrence_out(e, occ, cal, role, source))
        for cal in cals:
            if cal["kind"] == "subscription" and cal["body"]:
                try:
                    items = ics.occurrences(cal["body"], first, last)
                except ics.IcsError:
                    continue
                out += [self._sub_out(i, cal) for i in items]
        layers = [c for c in cals if c["kind"] == "tasks" and self.tasks is not None]
        for part in await asyncio.gather(
            *(self._tasks_occurrences(c, first, last) for c in layers)
        ):
            out += part
        name = self.viewer()
        if invitations and name and calendar_ids is None:
            rows = self.db.rows(
                "SELECT e.* FROM events e JOIN invitations i ON i.event_id = e.id WHERE i.username = ? "
                "AND e.first_utc < ? AND (e.last_utc IS NULL OR e.last_utc > ?)",
                (name, last.timestamp() + 86400, first.timestamp() - 86400),
            )
            for e in rows:
                if e["calendar_id"] in roles:
                    continue
                cal = self.db.calendar(e["calendar_id"])
                for occ in expand(e, first, last):
                    out.append(
                        self._occurrence_out(e, occ, cal, "guest", "invite")
                        | {"calendar": f"From {self.label_of(cal['owner'])}"}
                    )
        if q:
            words = q.casefold().split()
            out = [
                o
                for o in out
                if all(
                    w in f"{o['title']} {o['location']} {o['description']}".casefold()
                    for w in words
                )
            ]
        out.sort(key=lambda o: (o["start"][:10], not o["all_day"], o["start"]))
        return out

    async def brain_context(self) -> dict:
        """What Brain learns about the person's world (AMY-219, ``/api/brain/context``): who they
        meet with and about what, from the last two weeks and the next three. Only meetings with
        someone else, in their own calendars or ones they're invited to: never the rest of a
        calendar someone shared with them, subscriptions or Tasks, and nothing they declined."""
        me = (self.viewer() or "").lower()
        tz = zone(self.settings()["timezone"])
        today = dt.datetime.now(UTC)
        first = today - dt.timedelta(days=CONTEXT_PAST_DAYS)
        last = today + dt.timedelta(days=CONTEXT_AHEAD_DAYS)
        meetings: dict[str, dict] = {}
        for o in await self.occurrences(first, last):
            invited = o.get("my_status") is not None
            if o.get("my_status") == "declined" or not (o["source"] == "own" or invited):
                continue
            if o.get("tasks") or not o.get("event_id"):
                continue
            others = [a["username"] for a in o["attendees"] if a["username"].lower() != me]
            if o["source"] != "own":
                host = self.name_of(self.db.calendar(o["calendar_id"])["owner"])
                others = ([host] if host and host.lower() != me else []) + others
            others = list(dict.fromkeys(others))
            if not others or not o["title"].strip():
                continue
            m = meetings.setdefault(o["event_id"], {"o": o, "people": others, "times": []})
            m["times"].append(o)
        entries, people, links, titles = [], {}, [], {}
        for ref, m in sorted(meetings.items(), key=lambda kv: kv[1]["times"][0]["start"]):
            o = m["o"]
            title = " ".join(o["title"].split())[:150]
            titles[title] = titles.get(title, 0) + 1
            if titles[title] > 1:
                title = f"{title} ({_when(m['times'][0], tz, False)})"
            nxt = next((t for t in m["times"] if t["end"] >= iso_utc(today)), None)
            if o["recurring"] and o["repeat"]:
                when = f"Repeats {o['repeat'].lower()}"
                when += f"; next {_when(nxt, tz)}" if nxt else ""
            else:
                when = ("Coming up " if nxt else "Was ") + _when(m["times"][0], tz)
            bits = [f"Meeting in Calendar. {when}.", "With " + ", ".join(m["people"]) + "."]
            if o["location"]:
                bits.append(f"Where: {o['location'][:120]}.")
            if o["description"].strip():
                bits.append(" ".join(o["description"].split())[:CONTEXT_DESCRIPTION])
            entries.append({"ref": ref, "title": title, "kind": "event", "details": " ".join(bits)})
            links.append({"from": "self", "to": ref, "type": "attends"})
            for u in m["people"]:
                people[u.lower()] = {"ref": f"@{u.lower()}", "username": u}
                links.append({"from": f"@{u.lower()}", "to": ref, "type": "attends"})
        links += [{"from": "self", "to": p["ref"], "type": "meets_with"} for p in people.values()]
        return {"entries": entries[:CONTEXT_MAX], "people": list(people.values()), "links": links}

    async def busy(
        self, username: str, first: dt.datetime, last: dt.datetime
    ) -> list[tuple[dt.datetime, dt.datetime]]:
        """When this person is busy in ``[first, last)``: timed events in their calendars counted
        as busy, and invitations they accepted. Never what the events are."""
        if not USERNAME.match(username or ""):
            raise CalendarError(f"'{username}' isn't a suite username.")
        return await self._busy_of(self.key_of(username), username, first, last)

    async def _busy_of(self, owner: str, username: str | None, first: dt.datetime,
                       last: dt.datetime) -> list[tuple[dt.datetime, dt.datetime]]:  # fmt: skip
        cals = self.db.rows("SELECT * FROM calendars WHERE owner = ? AND free_busy = 1", (owner,))
        cals = await self._fresh(cals)
        spans = []
        for e in self._events_in([c["id"] for c in cals if c["kind"] == "own"], first, last):
            if e["busy"] and not e["all_day"]:
                spans += [(o.start, o.end) for o in expand(e, first, last)]
        for cal in cals:
            if cal["kind"] == "subscription" and cal["body"]:
                try:
                    items = ics.occurrences(cal["body"], first, last)
                except ics.IcsError:
                    continue
                spans += [(i["start"], i["end"]) for i in items if i["busy"] and not i["all_day"]]
            if cal["kind"] == "tasks" and self.tasks is not None:
                spans += [
                    (dt.datetime.fromisoformat(o["start"]), dt.datetime.fromisoformat(o["end"]))
                    for o in await self._tasks_occurrences(cal, first, last)
                    if o["busy"] and not o["task"]["done"]
                ]
        name = self.name_of(owner) or username or ""
        for e in self.db.rows(
            "SELECT e.* FROM events e JOIN invitations i ON i.event_id = e.id WHERE i.username = ? "
            "AND e.first_utc < ? AND (e.last_utc IS NULL OR e.last_utc > ?)",
            (name, last.timestamp() + 86400, first.timestamp() - 86400),
        ):
            att = _loads(e["attendees"], [])
            ok = any(
                a["username"].lower() == name.lower() and a["status"] in ("accepted", "tentative")
                for a in att
            )
            if ok and e["busy"] and not e["all_day"]:
                spans += [(o.start, o.end) for o in expand(e, first, last)]
        return merge(spans, first, last)

    async def free_busy(self, usernames: list[str], first: dt.datetime, last: dt.datetime) -> dict:
        if len(usernames) > 20:
            raise CalendarError("Ask about at most 20 people at a time.")
        out = {}
        for u in usernames:
            out[u] = [
                {"start": iso_utc(s), "end": iso_utc(e)} for s, e in await self.busy(u, first, last)
            ]
        return out

    async def find_time(self, usernames: list[str], minutes: int, first_day: dt.date, last_day: dt.date,
                        limit: int = 10) -> list[dict]:  # fmt: skip
        """Free times of at least ``minutes`` in my working hours when all these people (and
        I) are free, earliest first."""
        if not 5 <= minutes <= 12 * 60:
            raise CalendarError("A meeting is between 5 minutes and 12 hours.")
        if last_day < first_day or (last_day - first_day).days > 62:
            raise CalendarError("Look within at most two months.")
        s = self.settings()
        tz = zone(s["timezone"])
        me = (self.viewer() or "").lower()
        people = [
            u
            for u in dict.fromkeys(u.strip().lstrip("@") for u in usernames if u.strip())
            if u.lower() != me
        ]
        first = dt.datetime.combine(first_day, dt.time(), tz).astimezone(UTC)
        last = dt.datetime.combine(last_day + dt.timedelta(days=1), dt.time(), tz).astimezone(UTC)
        busy = await self._busy_of(self.mine(), self.viewer(), first, last)
        for u in people:
            busy += await self.busy(u, first, last)
        busy = merge(busy, first, last)
        slots = []
        current_time = dt.datetime.now(UTC)
        day = first_day
        while day <= last_day and len(slots) < limit:
            if day.weekday() in s["work_days"]:
                lo = dt.datetime.combine(day, dt.time(), tz) + dt.timedelta(minutes=s["work_start"])
                hi = dt.datetime.combine(day, dt.time(), tz) + dt.timedelta(minutes=s["work_end"])
                lo, hi = lo.astimezone(UTC), hi.astimezone(UTC)
                if lo < current_time:
                    lo = _round_up(current_time)
                t = lo
                for b_start, b_end in busy + [(hi, hi)]:
                    if b_end <= t:
                        continue
                    gap_end = min(b_start, hi)
                    if gap_end - t >= dt.timedelta(minutes=minutes):
                        slots.append({"start": iso_utc(t), "end": iso_utc(gap_end),
                                      "local": t.astimezone(tz).strftime("%a %Y-%m-%d %H:%M") + "–" + gap_end.astimezone(tz).strftime("%H:%M")})  # fmt: skip
                        if len(slots) >= limit:
                            break
                    t = max(t, b_end)
                    if t >= hi:
                        break
            day += dt.timedelta(days=1)
        return slots

    def activity(self, limit: int = 100) -> list[dict]:
        rows = self.db.rows(
            "SELECT id, by, action, summary, at, undone, before IS NOT NULL AS can_undo FROM activity "
            "WHERE owner = ? ORDER BY at DESC LIMIT ?",
            (self.mine(), limit),
        )
        return [r | {"undone": bool(r["undone"]), "can_undo": bool(r["can_undo"])} for r in rows]

    def undo(self, activity_id: str) -> None:
        a = self.db.one("SELECT * FROM activity WHERE id = ?", (activity_id,))
        if a is None or a["owner"] != self.mine():
            raise CalendarError("No such change.", 404)
        if a["undone"]:
            raise CalendarError("That change was already undone.")
        if a["before"] is None:
            raise CalendarError("That change can't be undone.")
        self.db.restore(
            _loads(a["calendar_ids"], []), _loads(a["event_ids"], []), json.loads(a["before"])
        )
        for e in self.db.rows(
            "SELECT * FROM events WHERE id IN (SELECT value FROM json_each(?))", (a["event_ids"],)
        ):
            self._sync_invitations(e)
        self.db.run("UPDATE activity SET undone = 1 WHERE id = ?", (activity_id,))

    def counts(self) -> dict:
        name = self.viewer()
        pending = 0
        if name:
            for e in self.db.rows(
                "SELECT e.attendees FROM events e JOIN invitations i ON i.event_id = e.id "
                "WHERE i.username = ? AND (e.last_utc IS NULL OR e.last_utc > ?)",
                (name, now()),
            ):
                pending += any(a["username"].lower() == name.lower() and a["status"] == "needs-action"
                               for a in _loads(e["attendees"], []))  # fmt: skip
        return {"invitations": pending}

    def invitations(self) -> list[dict]:
        name = self.viewer()
        if not name:
            return []
        rows = self.db.rows(
            "SELECT e.id FROM events e JOIN invitations i ON i.event_id = e.id WHERE i.username = ? "
            "AND (e.last_utc IS NULL OR e.last_utc > ?) ORDER BY e.first_utc",
            (name, now()),
        )
        return [self.detail(r["id"]) for r in rows]

    async def my_day(self, limit: int = 6) -> dict:
        """Home's My day cards: today's events in the person's own time zone (or the next ones,
        when today is free) and invitations waiting for an answer. Tasks items are left out:
        Home shows tasks itself."""
        z = zone(self.settings()["timezone"])
        here = dt.datetime.now(z)
        start = dt.datetime.combine(here.date(), dt.time(), z).astimezone(UTC)
        ahead = 1
        found: list[dict] = []
        for ahead in (1, 7):
            occs = await self.occurrences(start, start + dt.timedelta(days=ahead))
            found = [o for o in occs if not o["tasks"] and o["my_status"] != "declined"
                     and (o["all_day"] or _instant(o["end"]) > here)]  # fmt: skip
            if found:
                break
        found.sort(key=lambda o: (o["start"][:10], not o["all_day"], o["start"]))
        events = {
            "id": "events",
            "title": "Today's events" if ahead == 1 else "Coming up",
            "items": [_day_item(o, z, here, ahead == 1) for o in found[:limit]],
            "more": max(0, len(found) - limit),
            "open": f"/{'day' if ahead == 1 else 'agenda'}/{here.date().isoformat()}",
        }
        waiting = [e for e in self.invitations() if e["my_status"] == "needs-action"]
        invites = {
            "id": "invitations",
            "title": "Invitations",
            "items": [_invite_item(e, z) for e in waiting[:limit]],
            "more": max(0, len(waiting) - limit),
            "open": "/agenda",
        }
        return {"app": "calendar", "cards": [c for c in (events, invites) if c["items"]]}

    async def search(self, q: str, limit: int = 20) -> list[dict]:
        """Home's one search box (AMY-212): events whose words match, from a month back to a
        year ahead, each once (a repeating one at its next time), coming ones first."""
        if not q.strip():
            return []
        z = zone(self.settings()["timezone"])
        here = dt.datetime.now(z)
        start = dt.datetime.combine(here.date(), dt.time(), z).astimezone(UTC)
        occs = await self.occurrences(start - dt.timedelta(days=30), start + dt.timedelta(days=365),
                                      q=q.strip()[:200])  # fmt: skip
        coming, past = [], []
        for o in sorted(occs, key=lambda o: o["start"]):
            ended = not o["all_day"] and _instant(o["end"]) <= here
            (past if ended or o["start"][:10] < here.date().isoformat() else coming).append(o)
        seen: set[str] = set()
        out = []
        for o in coming + past[::-1]:
            key = o["event_id"] or o["id"]
            if key not in seen:
                seen.add(key)
                out.append(_day_item(o, z, here, False))
        return out[:limit]

    def my_export(self) -> dict:
        me = self.mine()
        cals = self.db.rows("SELECT * FROM calendars WHERE owner = ?", (me,))
        return {
            "calendars": [
                {k: v for k, v in c.items() if k not in ("body", "feed_token")} for c in cals
            ],
            "events": [
                self._stored(e)
                for e in self._events_in(
                    [c["id"] for c in cals if c["kind"] == "own"],
                    dt.datetime(1970, 1, 1, tzinfo=UTC),
                    dt.datetime(9000, 1, 1, tzinfo=UTC),
                )
            ],  # fmt: skip
            "settings": self.public_settings(),
            "activity": self.activity(300),
        }

    def delete_person(self, username: str) -> dict:
        """When the hub deletes an account: their calendars, events, settings and history."""
        owner = self.key_of(username)
        ids = [r["id"] for r in self.db.rows("SELECT id FROM calendars WHERE owner = ?", (owner,))]
        n = self.db.run("DELETE FROM calendars WHERE owner = ?", (owner,))
        if self.identity is not None:
            for cid in ids:
                self.identity.forget_item("calendar", cid)
        self.db.run("DELETE FROM person_settings WHERE owner = ?", (owner,))
        self.db.run("DELETE FROM activity WHERE owner = ?", (owner,))
        self.db.run("DELETE FROM invitations WHERE username = ?", (username,))
        return {"calendars": n}


def merge(
    spans: list[tuple[dt.datetime, dt.datetime]], first: dt.datetime, last: dt.datetime
) -> list[tuple[dt.datetime, dt.datetime]]:
    out: list[list[dt.datetime]] = []
    for s, e in sorted((max(s, first), min(e, last)) for s, e in spans if e > first and s < last):
        if out and s <= out[-1][1]:
            out[-1][1] = max(out[-1][1], e)
        else:
            out.append([s, e])
    return [(s, e) for s, e in out]


def _round_up(t: dt.datetime) -> dt.datetime:
    t = t.replace(second=0, microsecond=0)
    return t + dt.timedelta(minutes=(15 - t.minute % 15) % 15)


def _until_day(rule: str, day: dt.date) -> str:
    """An all-day rule cut so its last occurrence is the day before ``day``."""
    parts = [p for p in rule.split(";") if not p.startswith(("UNTIL=", "COUNT="))]
    return ";".join(
        [*parts, "UNTIL=" + (day - dt.timedelta(days=1)).strftime("%Y%m%d") + "T000000"]
    )


def _instant(text: str) -> dt.datetime:
    return dt.datetime.fromisoformat(text.replace("Z", "+00:00"))


def _clock(text: str, z) -> dt.datetime:
    return _instant(text).astimezone(z)


def _day_item(o: dict, z, here: dt.datetime, today: bool) -> dict:
    """One event as a My day item: its time in the person's zone, where, and whose calendar."""
    if o["all_day"]:
        day = dt.date.fromisoformat(o["start"][:10])
        when = day.isoformat()
        time = "All day" if today else f"{day:%a %d %b}, all day"
        now_on = False
    else:
        start, end = _clock(o["start"], z), _clock(o["end"], z)
        when = start.isoformat()
        time = f"{start:%H:%M}–{end:%H:%M}" if today else f"{start:%a %d %b}, {start:%H:%M}"
        now_on = start <= here < end
    bits = [time, o["location"], o["calendar"] if o["source"] != "own" else ""]
    badge = "Now" if now_on else ("Maybe" if o["my_status"] == "tentative" else "")
    return {
        "id": o["id"], "title": o["title"], "kind": "event", "when": when,
        "snippet": " · ".join(b for b in bits if b), "badge": badge,
        "open": f"/e/{o['event_id']}" if o["event_id"] else f"/day/{when[:10]}",
    }  # fmt: skip


def _invite_item(e: dict, z) -> dict:
    """An invitation as a My day item: when it is and who asked."""
    if e["all_day"]:
        when = str(e["start"])[:10]
        time = f"{dt.date.fromisoformat(when):%a %d %b}, all day"
    else:
        start = to_utc(parse_local(e["start"]), e["tz"]).astimezone(z)
        when = start.isoformat()
        time = f"{start:%a %d %b}, {start:%H:%M}"
    by = e.get("created_by") or ""
    return {
        "id": e["id"], "title": e["title"], "kind": "invitation", "when": when,
        "snippet": " · ".join(b for b in (time, f"from {by}" if by else "") if b),
        "badge": "Reply", "open": f"/e/{e['id']}",
    }  # fmt: skip
