"""Each person's Tasks on their calendar, read live from Tasks (AMY-215, ADR-0020).

Calendar owns events and Tasks owns tasks, so nothing is copied: when Tasks is installed, every
person has a read-only **Tasks** calendar whose items come from Tasks' ``/api/me/calendar-items``
for the range being shown. Calendar calls it with Tasks' key and ``X-Amy-As: <username>``,
so each person gets only the tasks they can see in Tasks. Answers are kept for a minute, so
progress shows within a minute of a change in Tasks.
"""

import datetime as dt
import time

import httpx

SHOW = ("assigned", "watching", "projects")
FRESH_SECONDS = 60
MAX_CACHED = 500


class TasksUnavailable(Exception):
    pass


class TasksLink:
    def __init__(self, url: str, key: str, http):
        self.url = url.rstrip("/")
        self.key = key
        self.http = http
        self._cache: dict[tuple, tuple[float, dict]] = {}

    async def items(self, username: str | None, first: dt.date, last: dt.date,
                    show: list[str]) -> dict:  # fmt: skip
        """The person's dated tasks and time blocks for ``[first, last]``. ``username`` None is
        the install's owner (Tasks' key works as them)."""
        want = ",".join(s for s in SHOW if s in show) or "assigned"
        cache_key = ((username or "").lower(), first, last, want)
        hit = self._cache.get(cache_key)
        if hit and hit[0] > time.time():
            return hit[1]
        headers = {"Authorization": f"Bearer {self.key}"}
        if username:
            headers["X-Amy-As"] = username
        try:
            resp = await self.http().get(
                f"{self.url}/api/me/calendar-items",
                params={"start": first.isoformat(), "end": last.isoformat(), "show": want},
                headers=headers,
                timeout=8,
            )
        except httpx.HTTPError as exc:
            raise TasksUnavailable("Couldn't reach Tasks just now.") from exc
        if resp.status_code in (401, 403):
            raise TasksUnavailable("Tasks didn't accept Calendar's key. Reinstall Calendar.")
        if resp.status_code == 404:
            raise TasksUnavailable("This Tasks is too old to show here. Update Tasks.")
        if resp.status_code != 200:
            raise TasksUnavailable(f"Tasks answered {resp.status_code}.")
        data = resp.json()
        if len(self._cache) >= MAX_CACHED:
            now = time.time()
            self._cache = {k: v for k, v in self._cache.items() if v[0] > now}
            if len(self._cache) >= MAX_CACHED:
                self._cache.clear()
        self._cache[cache_key] = (time.time() + FRESH_SECONDS, data)
        return data

    def forget(self, username: str | None = None) -> None:
        """Drop cached answers (all, or one person's) so the next look reads Tasks again."""
        if username is None:
            self._cache.clear()
            return
        name = username.lower()
        self._cache = {k: v for k, v in self._cache.items() if k[0] != name}
