"""ICS (RFC 5545): reading files and subscribed calendars, and writing feeds and exports.

Import keeps what Calendar can show and edit: title, notes, place, times and their zone, repeats
with their exceptions and moved occurrences, reminders (alarms before the start) and whether the
time counts as busy. Subscriptions are read as they are, repeats expanded for the days asked.
"""

import datetime as dt
from datetime import timedelta

import icalendar
import recurring_ical_events

from app.times import UTC, local_text, zone

MAX_EVENTS = 20000


class IcsError(ValueError):
    pass


def _zone_name(value: dt.datetime) -> str | None:
    tz = value.tzinfo
    if tz is None:
        return None
    for attr in ("key", "zone"):
        name = getattr(tz, attr, None)
        if isinstance(name, str):
            try:
                zone(name)
                return name
            except ValueError:
                break
    return "UTC" if value.utcoffset() == timedelta(0) else None


def _when(value, tz: str) -> tuple[str, str, bool]:
    """(wall-clock text or date, zone, all-day) for an ICS start or end."""
    if isinstance(value, dt.datetime):
        name = _zone_name(value)
        if value.tzinfo is None:
            return local_text(value), tz, False
        if name is None:
            return local_text(value.astimezone(zone(tz)).replace(tzinfo=None)), tz, False
        return local_text(value.replace(tzinfo=None)), name, False
    return value.isoformat(), tz, True


def _key(value, event_tz: str, all_day: bool) -> str:
    """An occurrence's key (its start in the series' own zone) from an EXDATE or RECURRENCE-ID."""
    if all_day:
        return (value.date() if isinstance(value, dt.datetime) else value).isoformat()
    if not isinstance(value, dt.datetime):
        return local_text(dt.datetime.combine(value, dt.time()))
    if value.tzinfo is None:
        return local_text(value)
    return local_text(value.astimezone(zone(event_tz)).replace(tzinfo=None))


def _alarms(ev, start) -> list[int]:
    out = []
    for alarm in ev.walk("VALARM"):
        trigger = alarm.get("TRIGGER")
        if trigger is None:
            continue
        t = trigger.dt
        if isinstance(t, timedelta):
            minutes = int(-t.total_seconds() // 60)
        elif isinstance(t, dt.datetime) and isinstance(start, dt.datetime):
            minutes = int((start - t).total_seconds() // 60)
        else:
            continue
        if 0 <= minutes <= 40320:
            out.append(minutes)
    return sorted(set(out))[:5]


def parse_file(text: str, tz: str) -> tuple[str, list[dict]]:
    """The calendar's name and its events, ready to store (floating times read in ``tz``)."""
    try:
        cal = icalendar.Calendar.from_ical(text)
    except Exception as exc:  # noqa: BLE001
        raise IcsError("That isn't a calendar file Calendar can read (ICS).") from exc
    name = str(cal.get("X-WR-CALNAME") or "").strip()[:100]
    out = []
    for ev in cal.walk("VEVENT"):
        start_prop = ev.get("DTSTART")
        if start_prop is None:
            continue
        s = start_prop.dt
        start, ev_tz, all_day = _when(s, tz)
        end_prop = ev.get("DTEND")
        if end_prop is not None:
            e = end_prop.dt
        elif ev.get("DURATION") is not None:
            e = s + ev.get("DURATION").dt
        else:
            e = s + (timedelta(days=1) if all_day else timedelta(0))
        if all_day and isinstance(e, dt.datetime):
            e = e.date()
        if not all_day and not isinstance(e, dt.datetime):
            e = dt.datetime.combine(e, dt.time())
        if not all_day and isinstance(e, dt.datetime) and isinstance(s, dt.datetime):
            if e.tzinfo is not None and s.tzinfo is not None:
                e = e.astimezone(s.tzinfo)
        end = _when(e, ev_tz)[0]
        if not all_day and end < start:
            end = start
        rule = ev.get("RRULE")
        exdates: list[str] = []
        for ex in (
            ev.get("EXDATE", []) if isinstance(ev.get("EXDATE"), list) else [ev.get("EXDATE")]
        ):
            if ex is None:
                continue
            exdates += [_key(d.dt, ev_tz, all_day) for d in ex.dts]
        rid = ev.get("RECURRENCE-ID")
        out.append({
            "uid": str(ev.get("UID") or "")[:300],
            "title": str(ev.get("SUMMARY") or "Untitled").strip()[:300] or "Untitled",
            "description": str(ev.get("DESCRIPTION") or "")[:20000],
            "location": str(ev.get("LOCATION") or "")[:500],
            "all_day": all_day,
            "start": start,
            "end": end,
            "tz": ev_tz,
            "rrule": rule.to_ical().decode() if rule is not None else "",
            "exdates": exdates,
            "recurrence_start": _key(rid.dt, ev_tz, all_day) if rid is not None else None,
            "reminders": _alarms(ev, s),
            "busy": str(ev.get("TRANSP") or "OPAQUE").upper() != "TRANSPARENT",
        })  # fmt: skip
        if len(out) > MAX_EVENTS:
            raise IcsError(f"That file has more than {MAX_EVENTS} events.")
    return name, out


def occurrences(text: str, first: dt.datetime, last: dt.datetime) -> list[dict]:
    """A subscribed calendar's occurrences overlapping ``[first, last)`` (UTC), repeats
    expanded; all-day ones a day either side, since they float."""
    try:
        cal = icalendar.Calendar.from_ical(text)
        found = recurring_ical_events.of(cal).between(
            first - timedelta(days=1), last + timedelta(days=1)
        )
    except Exception as exc:  # noqa: BLE001
        raise IcsError("That isn't a calendar Calendar can read (ICS).") from exc
    out = []
    for ev in found:
        start = ev.get("DTSTART")
        if start is None:
            continue
        s = start.dt
        all_day = not isinstance(s, dt.datetime)
        end_prop = ev.get("DTEND")
        if end_prop is not None:
            e = end_prop.dt
        elif ev.get("DURATION") is not None:
            e = s + ev.get("DURATION").dt
        else:
            e = s + (timedelta(days=1) if all_day else timedelta(0))
        if all_day:
            if isinstance(e, dt.datetime):
                e = e.date()
            start_v, end_v = s, max(e, s + timedelta(days=1))
        else:
            s = s if s.tzinfo else s.astimezone()
            e = e if isinstance(e, dt.datetime) else dt.datetime.combine(e, dt.time(), s.tzinfo)
            e = e if e.tzinfo else e.astimezone()
            start_v, end_v = s.astimezone(UTC), e.astimezone(UTC)
            if end_v <= first or start_v >= last:
                continue
        out.append({
            "uid": str(ev.get("UID") or ""),
            "title": str(ev.get("SUMMARY") or "Busy")[:300],
            "location": str(ev.get("LOCATION") or "")[:300],
            "description": str(ev.get("DESCRIPTION") or "")[:5000],
            "all_day": all_day,
            "start": start_v,
            "end": end_v,
            "busy": str(ev.get("TRANSP") or "OPAQUE").upper() != "TRANSPARENT",
        })  # fmt: skip
    return out


def calendar_name(text: str) -> str:
    try:
        cal = icalendar.Calendar.from_ical(text)
    except Exception:  # noqa: BLE001
        return ""
    return str(cal.get("X-WR-CALNAME") or "").strip()[:100]


def _value(text: str, tz: str, all_day: bool):
    if all_day:
        return dt.date.fromisoformat(text)
    return dt.datetime.fromisoformat(text).replace(tzinfo=zone(tz))


def write(name: str, events: list[dict], domain: str = "amy-workspaice") -> str:
    """An ICS calendar with these stored events (series, exceptions and moved occurrences)."""
    cal = icalendar.Calendar()
    cal.add("PRODID", "-//Amy-WorkspAIce//Calendar//EN")
    cal.add("VERSION", "2.0")
    cal.add("X-WR-CALNAME", name)
    stamp = dt.datetime.now(UTC)
    for e in events:
        ev = icalendar.Event()
        ev.add("UID", e["uid"] or f"{e['id']}@{domain}")
        ev.add("DTSTAMP", stamp)
        ev.add("SUMMARY", e["title"])
        if e["description"]:
            ev.add("DESCRIPTION", e["description"])
        if e["location"]:
            ev.add("LOCATION", e["location"])
        ev.add("DTSTART", _value(e["start"], e["tz"], e["all_day"]))
        ev.add("DTEND", _value(e["end"], e["tz"], e["all_day"]))
        if e["rrule"]:
            ev.add("RRULE", icalendar.vRecur.from_ical(e["rrule"]))
            for key in e["exdates"]:
                ev.add("EXDATE", _value(key, e["tz"], e["all_day"]))
        if e.get("recurrence_start"):
            ev.add("RECURRENCE-ID", _value(e["recurrence_start"], e["tz"], e["all_day"]))
        if not e["busy"]:
            ev.add("TRANSP", "TRANSPARENT")
        for minutes in e["reminders"]:
            alarm = icalendar.Alarm()
            alarm.add("ACTION", "DISPLAY")
            alarm.add("DESCRIPTION", e["title"])
            alarm.add("TRIGGER", -timedelta(minutes=minutes))
            ev.add_component(alarm)
        cal.add_component(ev)
    if hasattr(cal, "add_missing_timezones"):
        try:
            cal.add_missing_timezones()
        except Exception:  # noqa: BLE001, S110
            pass
    return cal.to_ical().decode()
