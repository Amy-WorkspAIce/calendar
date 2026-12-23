# Calendar

The calendar for [Amy-WorkspAIce](https://github.com/Amy-WorkspAIce): your events, private to
you and shared when you choose, with invitations, free/busy, reminders to your phone, and your
Tasks time blocks alongside. Amy can read it, find a free time and add events for you.

## Private by default, shared by choice

- **Your calendars are private.** Others on the install see only *when* you're busy (if the
  calendar counts for free/busy), never what the events are.
- **Share a calendar** with a person, or with everyone signed in, to let them see it or change it.
- **Invite people** by their suite username. They answer Yes, Maybe or No, and a yes or maybe
  marks them busy too. **Find a time** looks for a slot when everyone is free in your working hours.
- A **private feed address** per calendar lets your phone or another calendar app subscribe
  (read-only). Turn it off and the address stops working.

## Calendar and Tasks

Calendar owns **events**; Tasks owns **tasks and time blocks**. Neither copies the other:

- Turn on the calendar feed in Tasks and paste its address into **Calendars and sharing →
  Subscribed**. Calendar reads it straight from Tasks inside the install, so your time blocks
  and dated tasks show here, read-only; change them in Tasks.
- Calendar publishes free/busy (`calendar:freebusy`) so the Tasks day planner can plan around
  real meetings.

## Features (v0.1)

- **Day, week, month and agenda** views. Drag to move, drag the bottom edge to resize, drag on
  empty space to make an event. Keys: `t` today, `d w m a` views, `j k` back and forward, `n` new.
- **Repeating events** (every day, weekday, week, two weeks, month, year, or any RFC 5545 rule,
  with an end date). Change or delete just one, this and the following ones, or all.
- **Time zones**: each event keeps its own zone and stays right across daylight-saving changes;
  the calendar is drawn in your browser's zone.
- **Reminders** in the page, as browser notifications, and on your phone through
  [ntfy](https://ntfy.sh) (set your topic in Settings).
- **ICS**: import a .ics file (re-importing updates rather than duplicates), export a calendar,
  and **subscribe by address** (https or webcal), refreshed every 30 minutes. Addresses are
  fetched safely: public addresses only, small files, short timeouts.
- **Activity** with **Undo** for every change, by you, Amy or people you share with.
- **Amy** (through the AI Platform): `list_events`, `list_calendars`, `read_invitations`,
  `find_free_time`, `create_event`, `update_event`, `delete_event`, `respond_to_invitation`.
- **Bots** (hub service accounts) get scopes: `calendar:freebusy`, `calendar:read`,
  `calendar:write`, working in the calendars of the admin who sponsors them.
- When an account is deleted in the hub, its calendars and events go too.

## Install

From the hub's Admin Dashboard: **Apps → Calendar → Install**. It runs on port 8570 with its
data in `/data`. Open it from Home or the hub, and you're signed in.

Optional settings: `AMY_TASKS_URL` (set by the hub when Tasks is installed) and
`AMY_CALENDAR_ALLOW_HOSTS`, a comma-separated list of hosts inside your network that calendar
addresses and ntfy may reach (for a self-hosted ntfy or calendar server).

## Develop

```
cd backend && pip install -e ".[dev]" && uvicorn app.main:create_app --factory --port 8570
cd frontend && npm ci && npm run dev
```

Checks: `ruff check . && ruff format --check . && python ../scripts/no_comments.py && pytest`
in `backend/`; `node ../scripts/no-comments.mjs && npm run build` in `frontend/`.

License: AGPL-3.0-or-later.
