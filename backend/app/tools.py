"""Calendar's MCP tools: how Amy reads and plans the person's time (``/mcp``).

The AI Platform calls them as the person Amy is helping, so she sees their calendars, ones shared
with them and their invitations, and only when other people are busy, never their events.
Times Amy gives and gets are in the person's own time zone (Settings).
"""

import datetime as dt
import inspect

from amy_common.mcp import McpTool, ToolFailed

from app.calendars import CalendarError, Calendars, as_amy
from app.times import UTC, TimeError, parse_date, parse_local, zone

INSTRUCTIONS = (
    "Calendar holds the person's events: their own calendars, calendars shared with them, "
    "calendars they subscribe to, their Tasks (the tasks they're assigned, with progress, and "
    "their time blocks; read-only here, changed in Tasks), and "
    "events they're invited to. Before saying when something is, or planning anything, "
    "list_events. To schedule with other people, find_free_time first: you only ever see when "
    "others are busy, not what they're doing. Times are in the person's time zone, written "
    "YYYY-MM-DD HH:MM. Add events to their calendar only when they ask; invite people only when "
    "they say who. For a repeating event, change or delete one occurrence (scope one) unless "
    "they clearly mean the whole series."
)

WHEN = {
    "type": "string",
    "description": "YYYY-MM-DD HH:MM in the person's time zone, or YYYY-MM-DD for all-day",
}
EVENT = {
    "type": "string",
    "description": "The event's id from list_events (for a repeating event, its event id)",
}
OCCURRENCE = {
    "type": "string",
    "description": "For a repeating event: which time, the occurrence value from list_events",
}
SCOPE = {"type": "string", "enum": ["one", "following", "all"],
         "description": "For a repeating event: this one, this and later ones, or all"}  # fmt: skip


def tools(cal: Calendars) -> list[McpTool]:
    def run(fn):
        async def wrapped(args: dict) -> str:
            with as_amy():
                try:
                    out = fn(args)
                    return await out if inspect.isawaitable(out) else out
                except (CalendarError, TimeError) as exc:
                    raise ToolFailed(str(exc)) from exc

        return wrapped

    def tz() -> str:
        return cal.settings()["timezone"]

    def local(iso: str, all_day: bool) -> str:
        if all_day:
            return iso
        return (
            dt.datetime.fromisoformat(iso.replace("Z", "+00:00"))
            .astimezone(zone(tz()))
            .strftime("%a %Y-%m-%d %H:%M")
        )

    def line(o: dict) -> str:
        if o["all_day"]:
            last = (dt.date.fromisoformat(o["end"]) - dt.timedelta(days=1)).isoformat()
            when = o["start"] + ("" if last == o["start"] else f" to {last}") + ", all day"
        else:
            when = local(o["start"], False) + "–" + local(o["end"], False)[-5:]
        bits = [when, o["title"], f"in {o['calendar']}"]
        if o["location"]:
            bits.append(f"at {o['location']}")
        if o["repeat"]:
            bits.append(f"repeats {o['repeat']}")
        if o["source"] == "invite":
            bits.append(f"invited, answered {o['my_status']}")
        elif o["attendees"]:
            bits.append(
                "with " + ", ".join(f"{a['username']} ({a['status']})" for a in o["attendees"])
            )
        if o["tasks"]:
            t = o.get("task") or {}
            state = [
                "done" if t.get("done") else "",
                "overdue" if t.get("overdue") else "",
                "blocked" if t.get("blocked") else "",
                f"{t['progress']['done']}/{t['progress']['total']} subtasks done"
                if t.get("progress") else "",
                "time block" if t.get("kind") == "block" else "",
            ]  # fmt: skip
            bits.append(" ".join(filter(None, [f"from Tasks {t.get('key') or ''}".strip(),
                                               ", ".join(filter(None, state))])))  # fmt: skip
        ref = (
            f"id {o['event_id']}" + (f", occurrence {o['occurrence']}" if o["occurrence"] else "")
            if o["event_id"]
            else "read-only"
        )
        return "- " + "; ".join(bits) + f" ({ref})"

    def days(args: dict, default: int) -> tuple[dt.date, dt.date]:
        today = dt.datetime.now(zone(tz())).date()
        first = parse_date(args["start"]) if args.get("start") else today
        last = (
            parse_date(args["end"]) if args.get("end") else first + dt.timedelta(days=default - 1)
        )
        return first, last

    async def list_events(args: dict) -> str:
        first, last = days(args, 7)
        z = zone(tz())
        lo = dt.datetime.combine(first, dt.time(), z).astimezone(UTC)
        hi = dt.datetime.combine(last + dt.timedelta(days=1), dt.time(), z).astimezone(UTC)
        ids = None
        if args.get("calendar"):
            want = args["calendar"].strip().casefold()
            found = [
                c["id"]
                for c in cal.calendars()
                if c["id"] == args["calendar"] or c["name"].casefold() == want
            ]
            if not found:
                raise CalendarError(f"No calendar called {args['calendar']}. Use list_calendars.")
            ids = found
        items = await cal.occurrences(lo, hi, ids, q=args.get("query") or "")
        if not items:
            return f"Nothing between {first} and {last} ({tz()})."
        shown = items[:150]
        more = f"\n…and {len(items) - 150} more; ask for fewer days." if len(items) > 150 else ""
        return f"Events {first} to {last} ({tz()}):\n" + "\n".join(line(o) for o in shown) + more

    def list_calendars(_: dict) -> str:
        cals = cal.calendars()
        if not cals:
            return "No calendars."
        out = []
        for c in cals:
            kind = (
                "your Tasks, live and read-only"
                if c["kind"] == "tasks"
                else "Tasks feed"
                if c["tasks"]
                else ("subscribed, read-only" if c["kind"] == "subscription" else c["role"])
            )
            if not c["mine"]:
                kind = f"{c['owner_name']}'s, you're {c['role']}"
            out.append(f"- {c['name']} ({kind}; id {c['id']})")
        return "Calendars:\n" + "\n".join(out)

    async def find_free_time(args: dict) -> str:
        first, last = days(args, 7)
        people = [p.strip().lstrip("@") for p in args.get("with") or [] if p.strip()]
        slots = await cal.find_time(people, int(args.get("minutes") or 30), first, last)
        who = " and ".join(["the person", *people]) if people else "the person"
        if not slots:
            return f"No free time of {args.get('minutes') or 30} minutes for {who} in working hours from {first} to {last}."
        return f"Free in working hours ({tz()}) for {who}:\n" + "\n".join(
            f"- {s['local']}" for s in slots
        )

    def event_fields(args: dict) -> dict:
        out = {}
        for k in ("title", "location", "description"):
            if args.get(k) is not None:
                out[k] = args[k]
        if args.get("start"):
            out["start"] = args["start"]
            out["all_day"] = bool(args.get("all_day")) or len(args["start"].strip()) == 10
        if args.get("end"):
            out["end"] = args["end"]
        elif args.get("minutes") and args.get("start") and not out.get("all_day"):
            out["end"] = (
                parse_local(args["start"]) + dt.timedelta(minutes=int(args["minutes"]))
            ).strftime("%Y-%m-%d %H:%M")
        if args.get("repeat") is not None:
            out["rrule"] = args["repeat"]
        if args.get("reminders") is not None:
            out["reminders"] = args["reminders"]
        if args.get("invite") is not None:
            out["attendees"] = [{"username": u} for u in args["invite"]]
        if args.get("calendar"):
            want = args["calendar"].strip().casefold()
            found = [
                c
                for c in cal.calendars()
                if c["id"] == args["calendar"] or c["name"].casefold() == want
            ]
            if not found:
                raise CalendarError(f"No calendar called {args['calendar']}. Use list_calendars.")
            out["calendar_id"] = found[0]["id"]
        return out

    def summary(d: dict) -> str:
        when = (
            d["start"]
            if d["all_day"]
            else f"{d['start'].replace('T', ' ')} to {d['end'][-5:]} ({d['tz']})"
        )
        extra = f", repeats {d['repeat']}" if d["repeat"] else ""
        guests = (
            f", invited {', '.join(a['username'] for a in d['attendees'])}"
            if d["attendees"]
            else ""
        )
        return f"{d['title']} on {when} in {d['calendar']}{extra}{guests} (id {d['id']})"

    def create_event(args: dict) -> str:
        fields = event_fields(args)
        if "start" not in fields:
            raise CalendarError("Say when it starts (start).")
        d = cal.create_event(fields | {"tz": tz()})
        return "Added " + summary(d)

    def update_event(args: dict) -> str:
        fields = event_fields(args)
        if not fields:
            raise CalendarError("Say what to change.")
        d = cal.update_event(
            args["event"], fields, args.get("occurrence"), args.get("scope") or "one"
        )
        return "Changed " + summary(d)

    def delete_event(args: dict) -> str:
        d = cal.detail(args["event"])
        cal.delete_event(args["event"], args.get("occurrence"), args.get("scope") or "one")
        what = (
            "every"
            if (args.get("scope") or "one") == "all" or not d["repeat"]
            else "that occurrence of"
        )
        return f"Deleted {what} {d['title']}. The person can undo it in Calendar's Activity."

    def respond(args: dict) -> str:
        d = cal.respond(args["event"], args["answer"])
        return f"Answered {d['my_status']} to {d['title']}."

    def read_invitations(_: dict) -> str:
        items = cal.invitations()
        if not items:
            return "No invitations."
        return "Invitations:\n" + "\n".join(
            f"- {summary(d)}; from {d['organizer']}, answered {d['my_status']}" for d in items
        )

    event_props = {
        "title": {"type": "string"},
        "start": WHEN,
        "end": {**WHEN, "description": "When it ends (or give minutes)"},
        "minutes": {"type": "integer", "description": "How long, instead of end"},
        "all_day": {"type": "boolean"},
        "location": {"type": "string"},
        "description": {"type": "string"},
        "repeat": {
            "type": "string",
            "description": "daily, weekdays, weekly, monthly, yearly, an RRULE like FREQ=WEEKLY;BYDAY=MO,WE, or none",
        },
        "reminders": {
            "type": "array",
            "items": {"type": "integer"},
            "description": "Minutes before the start",
        },
        "invite": {
            "type": "array",
            "items": {"type": "string"},
            "description": "Suite usernames to invite",
        },
        "calendar": {
            "type": "string",
            "description": "Which calendar (name or id); the first one otherwise",
        },
    }
    return [
        McpTool("list_events", "List events",
                "The person's events between two days (default the next 7), with ids to change them.",
                run(list_events), {"start": {"type": "string", "description": "First day, YYYY-MM-DD (default today)"},
                                   "end": {"type": "string", "description": "Last day, YYYY-MM-DD"},
                                   "calendar": {"type": "string"}, "query": {"type": "string", "description": "Words to look for"}},
                read_only=True),
        McpTool("list_calendars", "List calendars", "The person's calendars and ones shared with them.",
                run(list_calendars), read_only=True),
        McpTool("read_invitations", "Read invitations", "Events the person is invited to, and their answers.",
                run(read_invitations), read_only=True),
        McpTool("find_free_time", "Find free time",
                "When the person (and others) are all free in the person's working hours.",
                run(find_free_time), {"minutes": {"type": "integer", "description": "How long (default 30)"},
                                      "with": {"type": "array", "items": {"type": "string"}, "description": "Suite usernames"},
                                      "start": {"type": "string", "description": "First day, YYYY-MM-DD"},
                                      "end": {"type": "string", "description": "Last day, YYYY-MM-DD"}},
                read_only=True),
        McpTool("create_event", "Add an event", "Add an event to the person's calendar.", run(create_event),
                event_props, ["title", "start"]),
        McpTool("update_event", "Change an event", "Change an event; for a repeating one say which time and scope.",
                run(update_event), {"event": EVENT, "occurrence": OCCURRENCE, "scope": SCOPE, **event_props}, ["event"]),
        McpTool("delete_event", "Delete an event", "Delete an event; for a repeating one say which time and scope.",
                run(delete_event), {"event": EVENT, "occurrence": OCCURRENCE, "scope": SCOPE}, ["event"], destructive=True),
        McpTool("respond_to_invitation", "Answer an invitation", "Say yes, no or maybe to an event the person is invited to.",
                run(respond), {"event": EVENT, "answer": {"type": "string", "enum": ["accepted", "declined", "tentative"]}},
                ["event", "answer"]),
    ]  # fmt: skip
