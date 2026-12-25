"""Application entrypoint: ``uvicorn app.main:create_app --factory``."""

import asyncio
import json
import logging
from contextlib import asynccontextmanager

import httpx
from amy_common.backup import apply_pending_restore, backup_router, sqlite_export
from amy_common.dav import DavStore, dav_router
from amy_common.hub_accounts import HubAccounts
from amy_common.mcp import McpServer
from amy_common.people import People
from amy_common.search import search_router
from amy_common.suggest import PeopleSuggest
from fastapi import FastAPI, HTTPException
from fastapi.middleware.gzip import GZipMiddleware
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from app import __version__, routes, tools
from app.calendars import Calendars
from app.config import Settings, get_settings
from app.dav import CalendarDav
from app.db import Database
from app.reminders import Reminders
from app.scopes import SCOPES
from app.security import load_or_create_api_key, require_api_key
from app.tasks_link import TasksLink

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")


def _finder(app: FastAPI):
    """Events for Home's one search box, as the person asking sees them (AMY-212)."""

    async def find(q: str, limit: int) -> list[dict]:
        return await app.state.calendars.search(q, limit)

    return find


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or get_settings()
    apply_pending_restore(settings.data_dir)
    http: dict[str, httpx.AsyncClient] = {}

    def client() -> httpx.AsyncClient:
        if "c" not in http:
            http["c"] = httpx.AsyncClient()
        return http["c"]

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        task = None
        if settings.reminders:
            task = asyncio.create_task(app.state.reminders.run())
        try:
            yield
        finally:
            if task:
                task.cancel()
            if "c" in http:
                await http["c"].aclose()

    app = FastAPI(title="Calendar", version=__version__, lifespan=lifespan)
    app.state.settings = settings
    app.state.api_key = load_or_create_api_key(settings)
    app.state.hub_accounts = HubAccounts(
        settings.data_dir / "service-accounts.db", "Calendar", SCOPES
    )
    app.state.people = People(
        settings.data_dir / "accounts.db", settings.hub_secret, "calendar", "Calendar", "cal_"
    )
    app.state.calendars = Calendars(
        Database(settings.data_dir / "calendar.db"),
        app.state.people.identity,
        app.state.hub_accounts.sponsor_of,
        client,
        settings.allow_hosts(),
        settings.tasks_url,
        TasksLink(settings.tasks_url, settings.tasks_key, client)
        if settings.tasks_url and settings.tasks_key
        else None,
    )
    app.state.reminders = Reminders(app.state.calendars)
    app.state.dav = DavStore(settings.data_dir / "dav.db")
    app.state.mcp = McpServer(
        "Calendar", __version__, tools.INSTRUCTIONS, tools.tools(app.state.calendars),
        scopes=SCOPES,
    )  # fmt: skip

    app.add_middleware(GZipMiddleware, minimum_size=2048)
    app.include_router(
        backup_router(
            settings.data_dir, "calendar", __version__, exporter=_exporter(app.state.calendars)
        )
    )
    app.include_router(routes.public)

    def forget(username: str) -> None:
        app.state.dav.forget_person(username)
        app.state.calendars.delete_person(username)

    app.include_router(app.state.people.router(on_deleted=forget))
    app.include_router(PeopleSuggest(app.state.people.identity).router(require_api_key))
    app.include_router(
        dav_router(
            CalendarDav(app.state.calendars),
            app.state.dav,
            "Calendar",
            require_api_key,
            app.state.calendars.person,
        )
    )
    app.include_router(routes.router)
    app.include_router(search_router("Calendar", _finder(app), require_api_key))
    app.include_router(app.state.hub_accounts.router(require_api_key))
    app.include_router(routes.mcp)
    _mount_frontend(app, settings)
    return app


def _exporter(calendars: Calendars):
    """The open-format export (``GET /api/export``): every calendar and event, with each own
    calendar as ICS too."""

    def files():
        db = calendars.db
        cals = db.rows("SELECT * FROM calendars ORDER BY created_at")
        data = {
            "calendars": [
                {k: v for k, v in c.items() if k not in ("body", "feed_token")} for c in cals
            ],
            "events": db.rows("SELECT * FROM events ORDER BY calendar_id, first_utc"),
        }
        yield "calendar.json", json.dumps(data, indent=2).encode()
        for c in cals:
            if c["kind"] == "own":
                yield f"ics/{c['id']}.ics", calendars._export(c).encode()
        yield from sqlite_export(db.path)

    return files


def _mount_frontend(app: FastAPI, settings: Settings) -> None:
    """Serve the built React app, falling back to index.html for client-side routes."""
    static = settings.static_dir
    index = static / "index.html"
    if not index.exists():
        return

    if (static / "assets").is_dir():
        app.mount("/assets", ImmutableStaticFiles(directory=static / "assets"), name="assets")

    @app.get("/{path:path}", include_in_schema=False)
    async def spa(path: str) -> FileResponse:
        if path.split("/", 1)[0] in ("api", "mcp", "dav", ".well-known"):
            raise HTTPException(404, "Not found")
        candidate = (static / path).resolve()
        if path and candidate.is_file() and candidate.is_relative_to(static.resolve()):
            return FileResponse(candidate, headers=NO_CACHE)
        return FileResponse(index, headers=NO_CACHE)


NO_CACHE = {"Cache-Control": "no-cache"}


class ImmutableStaticFiles(StaticFiles):
    """Vite bundles have content hashes in their names, so they can be cached forever."""

    async def get_response(self, path, scope):
        response = await super().get_response(path, scope)
        if response.status_code == 200:
            response.headers["Cache-Control"] = "public, max-age=31536000, immutable"
        return response
