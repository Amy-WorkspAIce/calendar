"""What Calendar's hub service accounts may be given: every API route and MCP tool belongs to a
scope. The main key isn't limited."""

from amy_common.hub_accounts import HubAccounts
from amy_common.scopes import NEVER, PUBLIC, TOOLS, Scope, ScopeMap

SCOPES = ScopeMap(
    [
        Scope(
            "calendar:freebusy",
            "See when people are busy",
            "Busy times of anyone on the install and free times to meet, never what the events are",
        ),
        Scope(
            "calendar:read",
            "Read calendars",
            "The sponsor's calendars and events, ones shared with them, and their invitations",
        ),
        Scope(
            "calendar:write",
            "Change calendars",
            "Add, change and delete events, answer invitations, and manage the sponsor's calendars",
        ),
    ],
    [
        *HubAccounts.RULES,
        ("POST /api/auth/*", PUBLIC),
        ("GET /api/public/*", PUBLIC),
        ("* /api/backup*", NEVER),
        ("* /api/export*", NEVER),
        ("* /api/me/export", NEVER),
        ("* /api/me/settings", NEVER),
        ("GET /mcp", PUBLIC),
        ("POST /mcp", TOOLS),
        ("GET /api/freebusy", "calendar:freebusy"),
        ("POST /api/find-time", "calendar:freebusy"),
        ("GET /api/*", "calendar:read"),
        ("* /api/*", "calendar:write"),
    ],
    tools=[
        ("find_free_time", "calendar:freebusy"),
        ("list_*", "calendar:read"),
        ("read_*", "calendar:read"),
        ("*", "calendar:write"),
    ],
)
