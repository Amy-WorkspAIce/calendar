"""Repeats keep their wall-clock time across daylight saving, and their exceptions."""

import datetime as dt

import pytest

from app.times import (
    UTC,
    TimeError,
    bounds,
    describe_rule,
    expand,
    parse_instant,
    repeat_rule,
    until_before,
)


def event(**kw) -> dict:
    base = {"all_day": 0, "start": "2026-03-02T09:00", "end": "2026-03-02T10:00",
            "tz": "Europe/London", "rrule": "FREQ=WEEKLY", "exdates": "[]"}  # fmt: skip
    return base | kw


def test_weekly_meeting_stays_at_nine_across_the_clock_change():
    occ = expand(event(), dt.datetime(2026, 3, 20, tzinfo=UTC), dt.datetime(2026, 4, 7, tzinfo=UTC))
    assert [o.key for o in occ] == ["2026-03-23T09:00", "2026-03-30T09:00", "2026-04-06T09:00"]
    assert occ[0].start.hour == 9 and occ[1].start.hour == 8
    assert occ[1].end - occ[1].start == dt.timedelta(hours=1)


def test_exdates_and_skips_remove_occurrences():
    e = event(exdates='["2026-03-09T09:00"]')
    occ = expand(
        e,
        dt.datetime(2026, 3, 1, tzinfo=UTC),
        dt.datetime(2026, 3, 20, tzinfo=UTC),
        skip={"2026-03-16T09:00"},
    )
    assert [o.key for o in occ] == ["2026-03-02T09:00"]


def test_all_day_events_float_and_repeat_until_a_day():
    e = event(
        all_day=1,
        start="2026-12-24",
        end="2026-12-25",
        tz="UTC",
        rrule=repeat_rule("FREQ=YEARLY;UNTIL=20281231"),
    )
    occ = expand(e, dt.datetime(2026, 1, 1, tzinfo=UTC), dt.datetime(2030, 1, 1, tzinfo=UTC))
    assert [o.key for o in occ] == ["2026-12-24", "2027-12-24", "2028-12-24"]
    assert bounds(e)[1] is not None


def test_forever_has_no_end_and_count_does():
    assert bounds(event())[1] is None
    first, last = bounds(event(rrule="FREQ=DAILY;COUNT=3"))
    assert last - first == pytest.approx(2 * 86400 + 3600)


def test_repeat_words_and_bad_rules():
    assert repeat_rule("weekdays") == "FREQ=WEEKLY;BYDAY=MO,TU,WE,TH,FR"
    assert repeat_rule("") == ""
    assert describe_rule("FREQ=WEEKLY;INTERVAL=2;BYDAY=MO") == "every 2 weeks on MO"
    with pytest.raises(TimeError):
        repeat_rule("sometimes")


def test_cutting_a_series_before_an_occurrence():
    rule = until_before("FREQ=WEEKLY;COUNT=10", dt.datetime(2026, 3, 16, 9, tzinfo=UTC))
    occ = expand(
        event(rrule=rule, tz="UTC"),
        dt.datetime(2026, 3, 1, tzinfo=UTC),
        dt.datetime(2026, 5, 1, tzinfo=UTC),
    )
    assert [o.key for o in occ] == ["2026-03-02T09:00", "2026-03-09T09:00"]


def test_instants_with_and_without_offsets():
    assert parse_instant("2026-07-01 09:00", "Europe/London") == dt.datetime(
        2026, 7, 1, 8, tzinfo=UTC
    )
    assert parse_instant("2026-07-01T09:00:00Z", "Europe/London").hour == 9
