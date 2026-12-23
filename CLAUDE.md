# Notes for AI coding assistants

**Calendar** is an Amy-WorkspAIce app: each person's calendars and events, sharing, invitations
and free/busy (epic AMY-188 in the AMY backlog, ADR-0020 in the strategy repo).

- Same stack as the other suite apps: Python/FastAPI backend, React/Vite/TS frontend, SQLite in
  `/data`, one container, port 8570.
- **Private by default** is the core rule. Who sees and changes what lives in `Calendars.role`,
  `visible` and `_busy_of` in `app/calendars.py`; every route and tool goes through them. Others
  get free/busy only (start and end, no title). Add a test in `tests/test_calendar.py` for any
  change to these rules.
- Calendar owns events; Tasks owns tasks. Never copy Tasks items into Calendar: show them by
  reading the Tasks feed (`app/fetch.py` rewrites a Tasks feed link to `AMY_TASKS_URL`).
- Time: a timed event stores wall-clock start and end in its own `tz`; all-day events store
  dates with an exclusive end. Repeats are RFC 5545 rules expanded by `app/times.py`. An
  occurrence is keyed by its original start; a changed occurrence is an override row
  (`recurrence_of`, `recurrence_start`) and its time goes in the series' `exdates`.
- Every change logs a snapshot (`Database.snapshot`) in `activity`; Undo restores it. Keep that
  true for new kinds of change.
- Outside addresses (subscriptions, ntfy) go through `app/fetch.py` only: public hosts, or ones
  in `AMY_CALENDAR_ALLOW_HOSTS`, size and time limits. Move to the shared fetch when AMY-191 lands.
- Amy's tools are in `app/tools.py` (`amy_common.mcp`), working in the person's settings time
  zone, credited to Amy. Keep results short and errors written as advice to the model.
- Shared code comes from `amy-common` (https://github.com/Amy-WorkspAIce/common), pinned to a
  release tag in `backend/pyproject.toml` and `frontend/package.json`. Fix bugs there, not with
  a local copy. Icons and dialogs come from `@amy-workspaice/suite`.
- Brand: follow https://github.com/Amy-WorkspAIce/brand (vendored in `frontend/src/brand` and
  `frontend/public/brand`). Name: `Amy-WorkspAIce`.
- Checks: `ruff check . && ruff format --check . && pytest` in `backend/`; `npm run build` in
  `frontend/`.
- License is AGPL-3.0-or-later; only add dependencies with compatible licenses.
- **No comments in code** (ADR-0018). Explain with clear names, and Python docstrings or JSDoc
  on declarations. A workaround, to-do or known limit goes on a card in the AMY backlog, never
  in a comment. Linter directives are fine. CI enforces it: `python scripts/no_comments.py` and
  `node ../scripts/no-comments.mjs` from `frontend/`.
- Scripts print UTF-8 (AMY-186): every Python script's entry point calls `utf8_output()` first, which reconfigures stdout and stderr to UTF-8 with `errors="replace"` (copy it from `scripts/no_comments.py`), so non-ASCII text can't crash on a Windows console or a pipe. Node scripts already write UTF-8.
