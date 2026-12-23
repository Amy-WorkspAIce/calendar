"""Calendar's web API (``/api``) and the MCP endpoint (``/mcp``)."""

import datetime as dt
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from pydantic import BaseModel, Field

from app import __version__
from app.calendars import COLORS, CalendarError, Calendars
from app.security import require_api_key
from app.times import UTC, TimeError, parse_date, zone

public = APIRouter()
router = APIRouter(prefix="/api", dependencies=[Depends(require_api_key)])
mcp = APIRouter(dependencies=[Depends(require_api_key)])

Scope = Literal["one", "following", "all"]


def _cal(request: Request) -> Calendars:
    return request.app.state.calendars


def _fail(exc: Exception):
    status = exc.status if isinstance(exc, CalendarError) else 400
    raise HTTPException(status, str(exc)) from exc


def _run(fn, *args, **kw):
    try:
        return fn(*args, **kw)
    except (CalendarError, TimeError) as exc:
        _fail(exc)


async def _arun(coro):
    try:
        return await coro
    except (CalendarError, TimeError) as exc:
        _fail(exc)


def _window(start: str, end: str, tz: str) -> tuple[dt.datetime, dt.datetime]:
    """Whole days ``start``..``end`` (inclusive) in the viewer's zone, as UTC instants."""
    z = zone(tz)
    first = parse_date(start)
    last = parse_date(end) if end else first
    return (
        dt.datetime.combine(first, dt.time(), z).astimezone(UTC),
        dt.datetime.combine(last + dt.timedelta(days=1), dt.time(), z).astimezone(UTC),
    )


@public.get("/health")
async def health() -> dict:
    return {"status": "ok", "version": __version__}


@public.get("/api/public/feed/{token}")
async def feed(request: Request, token: str) -> Response:
    """A calendar's private feed (ICS), for a phone or another calendar app."""
    text = _cal(request).feed_ics(token)
    if text is None:
        raise HTTPException(404, "No such calendar feed.")
    return Response(text, media_type="text/calendar; charset=utf-8")


@router.get("/system")
async def system(request: Request) -> dict:
    c = _cal(request)
    person = c.person()
    if c.me() is not None:
        _run(c.ensure_default)
    return {
        "version": __version__,
        "accounts": bool(request.app.state.settings.hub_secret),
        "me": {"username": person} if person else None,
        "tasks": bool(request.app.state.settings.tasks_url),
        "tasks_live": c.tasks is not None,
        "colors": list(COLORS),
        "counts": _run(c.counts) if c.me() is not None else {"invitations": 0},
    }


class SettingsIn(BaseModel):
    timezone: str | None = Field(default=None, max_length=64)
    week_start: int | None = None
    work_start: int | None = None
    work_end: int | None = None
    work_days: list[int] | None = Field(default=None, max_length=7)
    default_reminder: int | None = None
    ntfy_url: str | None = Field(default=None, max_length=500)
    ntfy_token: str | None = Field(default=None, max_length=200)
    tasks_layer: bool | None = None
    tasks_show: list[str] | None = Field(default=None, max_length=3)


@router.get("/me/settings")
async def get_settings(request: Request) -> dict:
    return _run(_cal(request).public_settings)


@router.put("/me/settings")
async def put_settings(request: Request, body: SettingsIn) -> dict:
    return _run(_cal(request).save_settings, body.model_dump(exclude_unset=True))


@router.get("/calendars")
async def calendars(request: Request) -> list[dict]:
    return _run(_cal(request).calendars)


class CalendarIn(BaseModel):
    name: str = Field(min_length=1, max_length=100)
    color: str | None = Field(default=None, max_length=20)


class SubscribeIn(BaseModel):
    url: str = Field(min_length=1, max_length=2000)
    name: str | None = Field(default=None, max_length=100)
    color: str | None = Field(default=None, max_length=20)


class CalendarPatch(BaseModel):
    name: str | None = Field(default=None, max_length=100)
    color: str | None = Field(default=None, max_length=20)
    free_busy: bool | None = None
    position: int | None = None


@router.post("/calendars", status_code=201)
async def create_calendar(request: Request, body: CalendarIn) -> dict:
    return _run(_cal(request).create_calendar, body.model_dump())


@router.post("/calendars/subscribe", status_code=201)
async def subscribe(request: Request, body: SubscribeIn) -> dict:
    return await _arun(_cal(request).subscribe(body.model_dump()))


@router.patch("/calendars/{calendar_id}")
async def update_calendar(request: Request, calendar_id: str, body: CalendarPatch) -> dict:
    return _run(_cal(request).update_calendar, calendar_id, body.model_dump(exclude_unset=True))


@router.delete("/calendars/{calendar_id}", status_code=204)
async def delete_calendar(request: Request, calendar_id: str) -> Response:
    _run(_cal(request).delete_calendar, calendar_id)
    return Response(status_code=204)


@router.post("/calendars/{calendar_id}/refresh")
async def refresh(request: Request, calendar_id: str) -> dict:
    return await _arun(_cal(request).refresh(calendar_id))


class ShareIn(BaseModel):
    username: str = Field(min_length=1, max_length=40)
    role: Literal["viewer", "editor"] | None = None


@router.post("/calendars/{calendar_id}/shares")
async def share(request: Request, calendar_id: str, body: ShareIn) -> list[dict]:
    return _run(_cal(request).share, calendar_id, body.username, body.role)


class FeedIn(BaseModel):
    on: bool


@router.post("/calendars/{calendar_id}/feed")
async def calendar_feed(request: Request, calendar_id: str, body: FeedIn) -> dict:
    token = _run(_cal(request).feed, calendar_id, body.on)
    return {"path": f"/api/public/feed/{token}.ics" if token else None}


@router.get("/calendars/{calendar_id}/feed")
async def calendar_feed_path(request: Request, calendar_id: str) -> dict:
    c = _cal(request)
    cal, _ = _run(c.calendar, calendar_id, "owner")
    token = cal["feed_token"]
    return {"path": f"/api/public/feed/{token}.ics" if token else None}


@router.get("/calendars/{calendar_id}/ics")
async def export_calendar(request: Request, calendar_id: str) -> Response:
    name, text = _run(_cal(request).export, calendar_id)
    safe = "".join(ch for ch in name if ch.isalnum() or ch in " -_").strip() or "calendar"
    return Response(
        text,
        media_type="text/calendar; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="{safe}.ics"'},
    )


class ImportIn(BaseModel):
    text: str = Field(max_length=20_000_000)


@router.post("/calendars/{calendar_id}/import")
async def import_calendar(request: Request, calendar_id: str, body: ImportIn) -> dict:
    return _run(_cal(request).import_file, calendar_id, body.text)


@router.get("/brain/context")
async def brain_context(request: Request) -> dict:
    """Who the person meets with and about what, for Brain (only their own meetings)."""
    return await _arun(_cal(request).brain_context())


@router.get("/events")
async def events(
    request: Request,
    start: str = Query(..., alias="from"),
    end: str = Query("", alias="to"),
    tz: str = "UTC",
    calendars: str = "",
    q: str = "",
) -> list[dict]:
    c = _cal(request)
    first, last = _run(_window, start, end, tz)
    ids = [i for i in calendars.split(",") if i] or None
    return await _arun(c.occurrences(first, last, ids, q=q.strip()[:200]))


class Attendee(BaseModel):
    username: str = Field(max_length=40)


class EventIn(BaseModel):
    calendar_id: str | None = Field(default=None, max_length=40)
    title: str = Field(min_length=1, max_length=300)
    start: str = Field(max_length=40)
    end: str | None = Field(default=None, max_length=40)
    all_day: bool = False
    tz: str | None = Field(default=None, max_length=64)
    location: str = Field(default="", max_length=500)
    description: str = Field(default="", max_length=20000)
    rrule: str | None = Field(default=None, max_length=500)
    reminders: list[int] | None = Field(default=None, max_length=5)
    attendees: list[Attendee] | None = Field(default=None, max_length=50)
    busy: bool = True


class EventPatch(BaseModel):
    calendar_id: str | None = Field(default=None, max_length=40)
    title: str | None = Field(default=None, max_length=300)
    start: str | None = Field(default=None, max_length=40)
    end: str | None = Field(default=None, max_length=40)
    all_day: bool | None = None
    tz: str | None = Field(default=None, max_length=64)
    location: str | None = Field(default=None, max_length=500)
    description: str | None = Field(default=None, max_length=20000)
    rrule: str | None = Field(default=None, max_length=500)
    reminders: list[int] | None = Field(default=None, max_length=5)
    attendees: list[Attendee] | None = Field(default=None, max_length=50)
    busy: bool | None = None


@router.post("/events", status_code=201)
async def create_event(request: Request, body: EventIn) -> dict:
    return _run(_cal(request).create_event, body.model_dump(exclude_none=True) | {
        "attendees": body.model_dump()["attendees"], "reminders": body.reminders})  # fmt: skip


@router.get("/events/{event_id}")
async def event(request: Request, event_id: str) -> dict:
    return _run(_cal(request).detail, event_id)


@router.patch("/events/{event_id}")
async def update_event(request: Request, event_id: str, body: EventPatch,
                       occurrence: str | None = None, scope: Scope = "all") -> dict:  # fmt: skip
    patch = body.model_dump(exclude_unset=True)
    return _run(_cal(request).update_event, event_id, patch, occurrence, scope)


@router.delete("/events/{event_id}", status_code=204)
async def delete_event(request: Request, event_id: str, occurrence: str | None = None,
                       scope: Scope = "all") -> Response:  # fmt: skip
    _run(_cal(request).delete_event, event_id, occurrence, scope)
    return Response(status_code=204)


class RespondIn(BaseModel):
    status: Literal["accepted", "declined", "tentative"]


@router.post("/events/{event_id}/respond")
async def respond(request: Request, event_id: str, body: RespondIn) -> dict:
    return _run(_cal(request).respond, event_id, body.status)


@router.get("/invitations")
async def invitations(request: Request) -> list[dict]:
    return _run(_cal(request).invitations)


@router.get("/my-day")
async def my_day(request: Request) -> dict:
    """Cards for Home's My day: today's events and invitations waiting for an answer."""
    return await _arun(_cal(request).my_day())


@router.get("/freebusy")
async def freebusy(request: Request, users: str, start: str = Query(..., alias="from"),
                   end: str = Query("", alias="to"), tz: str = "UTC") -> dict:  # fmt: skip
    first, last = _run(_window, start, end, tz)
    names = [u.strip() for u in users.split(",") if u.strip()]
    return await _arun(_cal(request).free_busy(names, first, last))


class FindTimeIn(BaseModel):
    with_: list[str] = Field(default_factory=list, alias="with", max_length=20)
    minutes: int = 30
    start: str = Field(alias="from", max_length=10)
    end: str = Field(alias="to", max_length=10)


@router.post("/find-time")
async def find_time(request: Request, body: FindTimeIn) -> list[dict]:
    try:
        first, last = parse_date(body.start), parse_date(body.end)
    except TimeError as exc:
        _fail(exc)
    return await _arun(_cal(request).find_time(body.with_, body.minutes, first, last))


@router.get("/people")
async def people(request: Request) -> list[dict]:
    """Suite accounts that have opened Calendar, to invite."""
    identity = request.app.state.people.identity
    return [{"username": u["username"]} for u in identity.users()]


@router.get("/activity")
async def activity(request: Request) -> list[dict]:
    return _run(_cal(request).activity)


@router.post("/activity/{activity_id}/undo", status_code=204)
async def undo(request: Request, activity_id: str) -> Response:
    _run(_cal(request).undo, activity_id)
    return Response(status_code=204)


@router.get("/me/export")
async def my_export(request: Request) -> dict:
    return _run(_cal(request).my_export)


@mcp.post("/mcp")
async def mcp_post(request: Request) -> Response:
    return await request.app.state.mcp.handle(request)


@public.get("/mcp")
async def mcp_get() -> Response:
    return Response(status_code=405, headers={"Allow": "POST"})
