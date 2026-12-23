"""Times, time zones and repeats.

A timed event is kept as wall-clock times in its own time zone, so "every Monday at 9:00" stays
at 9:00 across daylight-saving changes; occurrences are worked out in that zone and turned into
UTC instants only when they are shown. All-day events are dates and float: the 24th is the 24th
wherever you are.
"""

import datetime as dt
import json
import re
from dataclasses import dataclass
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from dateutil.rrule import rrulestr

UTC = dt.UTC
MAX_OCCURRENCES = 2000
FREQS = {"DAILY", "WEEKLY", "MONTHLY", "YEARLY"}
SIMPLE_REPEATS = {
    "daily": "FREQ=DAILY",
    "weekdays": "FREQ=WEEKLY;BYDAY=MO,TU,WE,TH,FR",
    "weekly": "FREQ=WEEKLY",
    "fortnightly": "FREQ=WEEKLY;INTERVAL=2",
    "biweekly": "FREQ=WEEKLY;INTERVAL=2",
    "monthly": "FREQ=MONTHLY",
    "yearly": "FREQ=YEARLY",
    "annually": "FREQ=YEARLY",
}


class TimeError(ValueError):
    """A time, date, zone or repeat that can't be read; the message says what's expected."""


def zone(name: str | None) -> ZoneInfo:
    try:
        return ZoneInfo((name or "UTC").strip() or "UTC")
    except (ZoneInfoNotFoundError, ValueError) as exc:
        raise TimeError(f"'{name}' isn't a time zone. Use a name like Europe/London.") from exc


def parse_date(text: str) -> dt.date:
    try:
        return dt.date.fromisoformat(str(text).strip()[:10])
    except ValueError as exc:
        raise TimeError(f"'{text}' isn't a date. Use YYYY-MM-DD.") from exc


def parse_local(text: str) -> dt.datetime:
    """A wall-clock time, ``YYYY-MM-DDTHH:MM`` (seconds and a space instead of T are fine)."""
    t = str(text).strip().replace(" ", "T")
    m = re.fullmatch(r"(\d{4}-\d{2}-\d{2})T(\d{1,2}):(\d{2})(?::\d{2}(?:\.\d+)?)?", t)
    if not m:
        raise TimeError(f"'{text}' isn't a time. Use YYYY-MM-DD HH:MM.")
    try:
        return dt.datetime.combine(
            dt.date.fromisoformat(m.group(1)), dt.time(int(m.group(2)), int(m.group(3)))
        )
    except ValueError as exc:
        raise TimeError(f"'{text}' isn't a time. Use YYYY-MM-DD HH:MM.") from exc


def parse_instant(text: str, tz: str) -> dt.datetime:
    """A moment: ISO with an offset or Z, or a wall-clock time read in ``tz``. Returns UTC."""
    t = str(text).strip().replace(" ", "T")
    if re.search(r"(Z|[+-]\d{2}:?\d{2})$", t):
        try:
            return dt.datetime.fromisoformat(t.replace("Z", "+00:00")).astimezone(UTC)
        except ValueError as exc:
            raise TimeError(f"'{text}' isn't a time.") from exc
    return to_utc(parse_local(t), tz)


def to_utc(local: dt.datetime, tz: str) -> dt.datetime:
    return local.replace(tzinfo=zone(tz)).astimezone(UTC)


def local_text(local: dt.datetime) -> str:
    return local.strftime("%Y-%m-%dT%H:%M")


def iso_utc(moment: dt.datetime) -> str:
    return moment.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def repeat_rule(text: str | None) -> str:
    """An RFC 5545 rule from a rule or a word (daily, weekdays, weekly, monthly, yearly)."""
    t = (text or "").strip()
    if not t or t.lower() in ("none", "never", "no"):
        return ""
    t = SIMPLE_REPEATS.get(t.lower(), t)
    t = t.removeprefix("RRULE:").removeprefix("rrule:").strip().upper()
    parts = dict(p.split("=", 1) for p in t.split(";") if "=" in p)
    if parts.get("FREQ") not in FREQS:
        raise TimeError(
            "A repeat is daily, weekdays, weekly, monthly, yearly, or a rule like "
            "FREQ=WEEKLY;BYDAY=MO,WE."
        )
    if "UNTIL" in parts and re.fullmatch(r"\d{8}", parts["UNTIL"]):
        parts["UNTIL"] = parts["UNTIL"] + "T235959Z"
    elif "UNTIL" in parts and re.fullmatch(r"\d{8}T\d{6}", parts["UNTIL"]):
        parts["UNTIL"] = parts["UNTIL"] + "Z"
    rule = ";".join(f"{k}={v}" for k, v in parts.items())
    try:
        rrulestr(rule, dtstart=dt.datetime(2000, 1, 1, tzinfo=UTC))
    except (ValueError, TypeError) as exc:
        raise TimeError(f"That repeat rule can't be read: {exc}.") from exc
    return rule


def describe_rule(rule: str) -> str:
    """A short, plain reading of a rule, for Amy and lists."""
    if not rule:
        return ""
    for word, r in SIMPLE_REPEATS.items():
        if rule == r and word not in ("biweekly", "annually"):
            return word
    parts = dict(p.split("=", 1) for p in rule.split(";") if "=" in p)
    every = int(parts.get("INTERVAL", "1"))
    unit = {"DAILY": "day", "WEEKLY": "week", "MONTHLY": "month", "YEARLY": "year"}[parts["FREQ"]]
    text = f"every {unit}" if every == 1 else f"every {every} {unit}s"
    if "BYDAY" in parts:
        text += " on " + parts["BYDAY"].replace(",", ", ")
    if "COUNT" in parts:
        text += f", {parts['COUNT']} times"
    if "UNTIL" in parts:
        text += f", until {parts['UNTIL'][:4]}-{parts['UNTIL'][4:6]}-{parts['UNTIL'][6:8]}"
    return text


@dataclass
class Occurrence:
    """One time an event happens. ``key`` is its original start (the series' own value), which
    names it in ``exdates`` and ``recurrence_start``."""

    key: str
    all_day: bool
    start: dt.datetime | dt.date
    end: dt.datetime | dt.date

    def start_utc(self) -> dt.datetime:
        if isinstance(self.start, dt.datetime):
            return self.start
        return dt.datetime.combine(self.start, dt.time(), UTC)

    def end_utc(self) -> dt.datetime:
        if isinstance(self.end, dt.datetime):
            return self.end
        return dt.datetime.combine(self.end, dt.time(), UTC)


def _starts(event: dict) -> tuple[dt.datetime, dt.timedelta]:
    """The first start (aware in the event's zone, or naive midnight for all-day) and length."""
    if event["all_day"]:
        s = dt.datetime.combine(parse_date(event["start"]), dt.time())
        e = dt.datetime.combine(parse_date(event["end"]), dt.time())
        return s, max(e - s, dt.timedelta(days=1))
    z = zone(event["tz"])
    s = parse_local(event["start"]).replace(tzinfo=z)
    e = parse_local(event["end"]).replace(tzinfo=z)
    return s, max(e - s, dt.timedelta(0))


def _rule(rule: str, start: dt.datetime):
    """The rule from ``start``, with UNTIL in UTC for a zoned start and floating for an all-day
    one (dateutil wants them to match)."""
    if start.tzinfo is None:
        rule = re.sub(r"(UNTIL=\d{8}T\d{6})Z", r"\1", rule)
    else:
        rule = re.sub(r"(UNTIL=\d{8}T\d{6})(?=;|$)", r"\1Z", rule)
    return rrulestr(rule, dtstart=start)


def _occurrence(event: dict, start: dt.datetime, length: dt.timedelta) -> Occurrence:
    if event["all_day"]:
        return Occurrence(start.date().isoformat(), True, start.date(), (start + length).date())
    end = start + length
    return Occurrence(
        local_text(start.replace(tzinfo=None)), False, start.astimezone(UTC), end.astimezone(UTC)
    )


def expand(event: dict, first: dt.datetime, last: dt.datetime, skip: set[str] = frozenset(),
           limit: int = MAX_OCCURRENCES) -> list[Occurrence]:  # fmt: skip
    """The event's occurrences that overlap ``[first, last)`` (UTC), minus ``exdates`` and
    ``skip``. All-day occurrences match by date, a day either side, since they float."""
    start, length = _starts(event)
    removed = set(_json_list(event.get("exdates"))) | set(skip)
    if not event.get("rrule"):
        occ = _occurrence(event, start, length)
        return [occ] if _overlaps(occ, first, last) and occ.key not in removed else []
    if event["all_day"]:
        lo = dt.datetime.combine((first - dt.timedelta(days=1)).date(), dt.time()) - length
        hi = dt.datetime.combine((last + dt.timedelta(days=1)).date(), dt.time())
    else:
        lo, hi = first - length, last
    rule = _rule(event["rrule"], start)
    out = []
    for s in rule.xafter(lo, inc=True, count=limit * 4):
        if s >= hi:
            break
        occ = _occurrence(event, s, length)
        if occ.key in removed or not _overlaps(occ, first, last):
            continue
        out.append(occ)
        if len(out) >= limit:
            break
    return out


def _overlaps(occ: Occurrence, first: dt.datetime, last: dt.datetime) -> bool:
    if occ.all_day:
        return (
            occ.end > (first - dt.timedelta(days=1)).date()
            and occ.start < (last + dt.timedelta(days=1)).date()
        )
    return (
        occ.end > first and occ.start < last or (occ.start == occ.end and first <= occ.start < last)
    )


def bounds(event: dict) -> tuple[float, float | None]:
    """When the event first starts and last ends (UTC seconds; None: it repeats forever), so a
    query can skip events that can't fall in its window."""
    start, length = _starts(event)
    first = (start if start.tzinfo else start.replace(tzinfo=UTC)).astimezone(UTC)
    first_ts = first.timestamp() - (86400 if event["all_day"] else 0)
    if not event.get("rrule"):
        return first_ts, first.timestamp() + length.total_seconds() + (
            86400 if event["all_day"] else 0
        )
    rule = _rule(event["rrule"], start)
    parts = event["rrule"]
    if "COUNT=" not in parts and "UNTIL=" not in parts:
        return first_ts, None
    last = None
    for occurrence in rule:
        last = occurrence
    if last is None:
        return first_ts, first.timestamp()
    last_utc = (last if last.tzinfo else last.replace(tzinfo=UTC)).astimezone(UTC)
    return first_ts, last_utc.timestamp() + length.total_seconds() + (
        86400 if event["all_day"] else 0
    )


def until_before(rule: str, occurrence_start: dt.datetime) -> str:
    """The rule cut so its last occurrence is before ``occurrence_start`` (UTC)."""
    parts = [p for p in rule.split(";") if not p.startswith(("UNTIL=", "COUNT="))]
    stop = (occurrence_start - dt.timedelta(seconds=1)).astimezone(UTC)
    return ";".join([*parts, "UNTIL=" + stop.strftime("%Y%m%dT%H%M%SZ")])


def _json_list(value) -> list:
    if isinstance(value, list):
        return value
    try:
        out = json.loads(value or "[]")
    except ValueError:
        return []
    return out if isinstance(out, list) else []
