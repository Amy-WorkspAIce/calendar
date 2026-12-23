"""CalDAV for phones and desktop calendar apps (AMY-217), on amy_common.dav.

Each calendar a person can see is a CalDAV calendar. Calendars kept here that they own or may
change sync both ways; subscriptions, their live Tasks and calendars shared with them to view
are read-only. One item is one event series (the series and its moved or changed occurrences
share a UID, as CalDAV wants). A change from a phone goes through the same checks as one made
in Calendar, keeps the invitations a phone doesn't know about, and can be undone in Activity.
"""

import datetime as dt
import hashlib
import json

import icalendar
from amy_common.dav import Collection, DavError
from amy_common.identity import use

from app import ics
from app.calendars import CalendarError, Calendars
from app.times import UTC, TimeError

HEX = {"magenta": "#C2185BFF", "cyan": "#0097A7FF", "violet": "#7B1FA2FF",
       "amber": "#FFA000FF", "green": "#388E3CFF", "red": "#D32F2FFF", "blue": "#1976D2FF",
       "gray": "#757575FF"}  # fmt: skip
TASKS_BEFORE = dt.timedelta(days=60)
TASKS_AFTER = dt.timedelta(days=400)


def _hash(*parts) -> str:
    return hashlib.sha256(json.dumps(parts, default=str).encode()).hexdigest()[:20]


class CalendarDav:
    kind = "caldav"
    extension = ".ics"
    content_type = "text/calendar; charset=utf-8"

    def __init__(self, calendars: Calendars):
        self.calendars = calendars

    @property
    def db(self):
        return self.calendars.db

    def act(self, username: str) -> bool:
        identity = self.calendars.identity
        actor = identity.user(username) if identity is not None else None
        if actor is None:
            return False
        use(actor)
        return True

    def _cal(self, collection: str) -> tuple[dict, str]:
        try:
            return self.calendars.calendar(collection)
        except CalendarError as exc:
            raise DavError(str(exc), exc.status) from exc

    async def collections(self, username: str) -> list[Collection]:
        self.calendars.ensure_default()
        out = []
        for c in self.calendars.calendars():
            read_only = c["kind"] != "own" or c["role"] == "viewer"
            name = c["name"] if c["mine"] else f"{c['name']} ({c['owner_name']})"
            what = {
                "subscription": "Subscribed calendar, read-only here",
                "tasks": "Your Tasks, live and read-only; change them in Tasks",
            }.get(c["kind"], "")
            out.append(Collection(c["id"], name, read_only, HEX.get(c["color"], ""), what))
        return out

    async def _tasks(self, cal: dict) -> list[dict]:
        today = dt.datetime.now(UTC)
        return await self.calendars._tasks_occurrences(
            cal, today - TASKS_BEFORE, today + TASKS_AFTER
        )

    def _subscription(self, cal: dict) -> dict[str, list]:
        """UID -> the subscribed file's components for it."""
        if not cal["body"]:
            return {}
        try:
            parsed = icalendar.Calendar.from_ical(cal["body"])
        except Exception:  # noqa: BLE001
            return {}
        out: dict[str, list] = {}
        for ev in parsed.walk("VEVENT"):
            uid = str(ev.get("UID") or "") or _hash(ev.to_ical().decode())
            out.setdefault(uid, []).append(ev)
        return out

    async def items(self, username: str, collection: str) -> dict[str, str]:
        cal, _ = self._cal(collection)
        if cal["kind"] == "tasks":
            return {self._task_id(o): _hash(o) for o in await self._tasks(cal)}
        if cal["kind"] == "subscription":
            return {
                "s" + _hash(uid)[:16]: _hash([c.to_ical().decode() for c in comps])
                for uid, comps in self._subscription(cal).items()
            }
        rows = self.db.rows(
            "SELECT id, recurrence_of, updated_at FROM events WHERE calendar_id = ?",
            (collection,),
        )
        stamps: dict[str, list] = {}
        for r in rows:
            stamps.setdefault(r["recurrence_of"] or r["id"], []).append((r["id"], r["updated_at"]))
        masters = {r["id"] for r in rows if not r["recurrence_of"]}
        return {i: _hash(sorted(s)) for i, s in stamps.items() if i in masters}

    @staticmethod
    def _task_id(o: dict) -> str:
        t = o["task"]
        return f"t-{t['kind']}-{t['id']}"

    def _task_event(self, o: dict) -> dict:
        t = o["task"]
        marks = []
        if t["done"]:
            marks.append("done")
        if t.get("overdue"):
            marks.append("overdue")
        if t.get("blocked"):
            marks.append("blocked")
        progress = t.get("progress")
        if isinstance(progress, dict) and progress.get("total"):
            marks.append(f"{progress.get('done', 0)}/{progress['total']}")
        title = ("✓ " if t["done"] else "") + o["title"]
        lines = [f"{t['key']}" + (f" in {t['project']}" if t.get("project") else "")]
        if t.get("status"):
            lines.append(f"Status: {t['status']}")
        if marks:
            lines.append(", ".join(marks).capitalize())
        lines.append("Read-only here: change it in Tasks.")
        all_day = o["all_day"]
        start, end = o["start"], o["end"]
        if not all_day:
            start = start.removesuffix("Z")[:16]
            end = end.removesuffix("Z")[:16]
        return {
            "id": self._task_id(o),
            "uid": f"{self._task_id(o)}@amy-workspaice-tasks",
            "title": title,
            "description": "\n".join(lines),
            "location": "",
            "all_day": all_day,
            "start": start,
            "end": end,
            "tz": "UTC",
            "rrule": "",
            "exdates": [],
            "busy": o["busy"],
            "reminders": [],
        }

    async def get(self, username: str, collection: str, item_id: str) -> str | None:
        cal, _ = self._cal(collection)
        if cal["kind"] == "tasks":
            for o in await self._tasks(cal):
                if self._task_id(o) == item_id:
                    return ics.write(cal["name"], [self._task_event(o)])
            return None
        if cal["kind"] == "subscription":
            for uid, comps in self._subscription(cal).items():
                if "s" + _hash(uid)[:16] == item_id:
                    out = icalendar.Calendar()
                    out.add("PRODID", "-//Amy-WorkspAIce//Calendar//EN")
                    out.add("VERSION", "2.0")
                    for c in comps:
                        out.add_component(c)
                    if hasattr(out, "add_missing_timezones"):
                        try:
                            out.add_missing_timezones()
                        except Exception:  # noqa: BLE001, S110
                            pass
                    return out.to_ical().decode()
            return None
        rows = self.db.rows(
            "SELECT * FROM events WHERE calendar_id = ? AND (id = ? OR recurrence_of = ?) "
            "ORDER BY recurrence_of IS NOT NULL, recurrence_start",
            (collection, item_id, item_id),
        )
        if not rows:
            return None
        return ics.write(cal["name"], [self.calendars._stored(r) for r in rows])

    def _editable(self, collection: str) -> dict:
        try:
            cal, _ = self.calendars.calendar(collection, "editor")
        except CalendarError as exc:
            raise DavError(str(exc), exc.status) from exc
        if cal["kind"] != "own":
            raise DavError(f"{cal['name']} is read-only here.", 403)
        return cal

    async def put(self, username: str, collection: str, item_id: str | None, body: str) -> str:
        self._editable(collection)
        c = self.calendars
        tz = c.settings()["timezone"]
        try:
            _, items = ics.parse_file(body, tz)
        except ics.IcsError as exc:
            raise DavError(str(exc), 415) from exc
        if not items:
            raise DavError("No event in that item (Calendar syncs events, not to-dos).", 415)
        uids = {i["uid"] for i in items}
        if len(uids) > 1:
            raise DavError("An item holds one event and its changed occurrences.", 400)
        uid = uids.pop()
        master = self.db.event(item_id) if item_id else None
        if master is None and uid:
            master = self.db.one(
                "SELECT * FROM events WHERE calendar_id = ? AND uid = ? AND recurrence_of IS NULL",
                (collection, uid),
            )
        if master is not None and item_id and uid and master["uid"] != uid:
            raise DavError("An item's UID can't change.", 400)
        series = [i for i in items if not i["recurrence_start"]]
        moved = [i for i in items if i["recurrence_start"]]
        if not series:
            if master is None:
                series, moved = [moved[0] | {"recurrence_start": None}], moved[1:]
        old = (
            {r["recurrence_start"]: r for r in self.db.rows(
                "SELECT * FROM events WHERE recurrence_of = ?", (master["id"],))}
            if master is not None else {}
        )  # fmt: skip
        ids = ([master["id"]] if master is not None else []) + [r["id"] for r in old.values()]
        before = self.db.snapshot([], ids)
        try:
            if series:
                data = series[0] | {"calendar_id": collection, "recurrence_of": None,
                                    "recurrence_start": None}  # fmt: skip
                data["exdates"] = sorted(
                    {*data["exdates"], *(m["recurrence_start"] for m in moved)}
                )
                base = c._stored(master) if master is not None else None
                row = c._row(data, tz, base)
                if master is None:
                    row["uid"] = uid or row["uid"]
                c._write_event(row, new=master is None)
                master_id = row["id"]
            else:
                master_id = master["id"]
            written = [master_id]
            keep = set()
            for m in moved:
                prev = old.get(m["recurrence_start"])
                data = m | {"calendar_id": collection, "recurrence_of": master_id}
                row = c._row(data, tz, c._stored(prev) if prev else None)
                row["recurrence_of"] = master_id
                row["recurrence_start"] = m["recurrence_start"]
                row["uid"] = uid or row["uid"]
                c._write_event(row, new=prev is None)
                written.append(row["id"])
                keep.add(m["recurrence_start"])
            for key, r in old.items():
                if key not in keep:
                    self.db.run("DELETE FROM events WHERE id = ?", (r["id"],))
        except (CalendarError, TimeError) as exc:
            raise DavError(str(exc), getattr(exc, "status", 400)) from exc
        title = (series[0] if series else master)["title"]
        what = "Changed" if master is not None else "Added"
        c._log(
            "update" if master is not None else "create",
            f"{what} {title} from a synced app",
            [],
            [*written, *ids],
            before,
        )
        return master_id

    async def delete(self, username: str, collection: str, item_id: str) -> None:
        self._editable(collection)
        e = self.db.event(item_id)
        if e is None or e["calendar_id"] != collection:
            raise DavError("No such event.", 404)
        try:
            self.calendars.delete_event(item_id)
        except CalendarError as exc:
            raise DavError(str(exc), exc.status) from exc
