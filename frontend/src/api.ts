const PREFIX = "amy.calendar.";

function storageGet(key: string): string {
  try {
    return localStorage.getItem(key) ?? "";
  } catch {
    return "";
  }
}

function storageSet(key: string, value: string): void {
  try {
    localStorage.setItem(key, value);
  } catch {
    return;
  }
}

export const getApiKey = () => storageGet(`${PREFIX}apiKey`);
export const setApiKey = (key: string) => storageSet(`${PREFIX}apiKey`, key);

/** The hub's Open button (or Home) signs you in after "#": "amy-id=" a short-lived token naming
 * you, exchanged here for a session, or "amy-key=" the app's key. Returns an error to show, or "". */
export async function takeKeyFromUrl(): Promise<string> {
  const hash = window.location.hash;
  const id = hash.match(/amy-id=([^&]+)/);
  const key = hash.match(/amy-key=([^&]+)/);
  if (!id && !key) return "";
  history.replaceState(null, "", window.location.pathname + window.location.search);
  if (key) {
    setApiKey(decodeURIComponent(key[1]));
    return "";
  }
  try {
    const resp = await fetch("/api/auth/hub", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ token: decodeURIComponent(id![1]) }),
    });
    const body = await resp.json().catch(() => ({}));
    if (!resp.ok) return `Couldn't sign you in: ${body.detail ?? resp.statusText}. Open it again from Home.`;
    setApiKey(body.session);
    return "";
  } catch {
    return "Couldn't sign you in. Open it again from Home.";
  }
}


export class AuthError extends Error {}

export const prefs = {
  get: (key: string) => storageGet(`${PREFIX}${key}`),
  set: (key: string, value: string) => storageSet(`${PREFIX}${key}`, value),
};

export type Role = "owner" | "editor" | "viewer";
export type Scope = "one" | "following" | "all";
export type Status = "accepted" | "declined" | "tentative" | "needs-action";

export type Calendar = {
  id: string;
  name: string;
  color: string;
  kind: "own" | "subscription" | "tasks";
  tasks: boolean;
  role: Role;
  owner_name: string;
  mine: boolean;
  free_busy: boolean;
  fetched_at: number | null;
  error: string | null;
  url: string;
  feed: boolean;
  position: number;
  shares?: { username: string; role: "viewer" | "editor" }[];
};

export type Attendee = { username: string; status: Status };

/** One time an event happens, as the calendar shows it. Timed: UTC instants; all-day: dates. */
export type Occurrence = {
  id: string;
  event_id: string | null;
  occurrence: string | null;
  calendar_id: string;
  calendar: string;
  color: string;
  title: string;
  location: string;
  description: string;
  all_day: boolean;
  start: string;
  end: string;
  tz: string;
  recurring: boolean;
  repeat: string;
  reminders: number[];
  attendees: Attendee[];
  my_status: Status | null;
  busy: boolean;
  source: "own" | "shared" | "subscription" | "invite" | "tasks";
  can_edit: boolean;
  tasks: boolean;
  task?: TaskInfo;
};

/** A task or time block on someone's Tasks calendar, read live from Tasks. */
export type TaskInfo = {
  kind: "task" | "block";
  id: string;
  key: string | null;
  path: string;
  project: string;
  status: string;
  done: boolean;
  overdue: boolean;
  blocked: boolean;
  progress: { done: number; total: number } | null;
  milestone: boolean;
  starts_only: boolean;
  why: "assigned" | "watching" | "projects" | "planned";
  list: boolean;
};

/** A stored event (a whole series), with wall-clock times in its own zone. */
export type EventDetail = {
  id: string;
  calendar_id: string;
  calendar: string;
  color: string;
  organizer: string;
  title: string;
  description: string;
  location: string;
  all_day: boolean;
  start: string;
  end: string;
  tz: string;
  rrule: string;
  repeat: string;
  exdates: string[];
  recurrence_of: string | null;
  recurrence_start: string | null;
  reminders: number[];
  attendees: Attendee[];
  my_status: Status | null;
  busy: boolean;
  role: Role | "guest";
  can_edit: boolean;
  created_by: string;
  created_at: number;
  updated_at: number;
};

export type EventInput = {
  calendar_id?: string;
  title?: string;
  start?: string;
  end?: string;
  all_day?: boolean;
  tz?: string;
  location?: string;
  description?: string;
  rrule?: string;
  reminders?: number[];
  attendees?: { username: string }[];
  busy?: boolean;
};

export type Settings = {
  timezone: string;
  week_start: number;
  work_start: number;
  work_end: number;
  work_days: number[];
  default_reminder: number | null;
  ntfy_url: string;
  ntfy_token_set: boolean;
  tasks_layer: boolean;
  tasks_show: TasksShow[];
};

export type TasksShow = "assigned" | "watching" | "projects";

export type SystemInfo = {
  version: string;
  accounts: boolean;
  me: { username: string } | null;
  tasks: boolean;
  tasks_live: boolean;
  colors: string[];
  counts: { invitations: number };
};

export type Activity = { id: string; by: string; action: string; summary: string; at: number; undone: boolean; can_undo: boolean };
export type Slot = { start: string; end: string; local: string };

export class Api {
  constructor(private key: string) {}

  private async raw(path: string, init: RequestInit = {}): Promise<Response> {
    const json = typeof init.body === "string";
    const resp = await fetch(path, {
      ...init,
      headers: {
        Authorization: `Bearer ${this.key}`,
        ...(json ? { "Content-Type": "application/json" } : {}),
        ...init.headers,
      },
    });
    if (resp.status === 401) throw new AuthError("You're signed out. Open Calendar again from Home.");
    if (!resp.ok) {
      let detail: unknown = await resp.text();
      try {
        detail = JSON.parse(detail as string).detail ?? detail;
      } catch {
        detail = detail || resp.statusText;
      }
      throw new Error(typeof detail === "string" ? detail : JSON.stringify(detail));
    }
    return resp;
  }

  private async request<T>(path: string, init: RequestInit = {}): Promise<T> {
    const resp = await this.raw(path, init);
    return (resp.status === 204 ? undefined : await resp.json()) as T;
  }

  private send<T>(path: string, method: string, body?: unknown) {
    return this.request<T>(path, { method, body: body === undefined ? undefined : JSON.stringify(body) });
  }

  system = () => this.request<SystemInfo>("/api/system");
  settings = () => this.request<Settings>("/api/me/settings");
  saveSettings = (patch: Partial<Settings> & { ntfy_token?: string }) => this.send<Settings>("/api/me/settings", "PUT", patch);
  calendars = () => this.request<Calendar[]>("/api/calendars");
  createCalendar = (name: string, color: string) => this.send<Calendar>("/api/calendars", "POST", { name, color });
  subscribe = (url: string, name?: string) => this.send<Calendar>("/api/calendars/subscribe", "POST", { url, name: name || undefined });
  updateCalendar = (id: string, patch: Partial<Pick<Calendar, "name" | "color" | "free_busy" | "position">>) =>
    this.send<Calendar>(`/api/calendars/${id}`, "PATCH", patch);
  deleteCalendar = (id: string) => this.send<void>(`/api/calendars/${id}`, "DELETE");
  refresh = (id: string) => this.send<Calendar>(`/api/calendars/${id}/refresh`, "POST");
  share = (id: string, username: string, role: "viewer" | "editor" | null) =>
    this.send<{ username: string; role: string }[]>(`/api/calendars/${id}/shares`, "POST", { username, role });
  feedPath = (id: string) => this.request<{ path: string | null }>(`/api/calendars/${id}/feed`);
  setFeed = (id: string, on: boolean) => this.send<{ path: string | null }>(`/api/calendars/${id}/feed`, "POST", { on });
  importIcs = (id: string, text: string) =>
    this.send<{ created: number; updated: number; problems: string[] }>(`/api/calendars/${id}/import`, "POST", { text });
  events = (from: string, to: string, tz: string, q = "") =>
    this.request<Occurrence[]>(`/api/events?${new URLSearchParams({ from, to, tz, q })}`);
  event = (id: string) => this.request<EventDetail>(`/api/events/${id}`);
  createEvent = (e: EventInput) => this.send<EventDetail>("/api/events", "POST", e);
  updateEvent = (id: string, patch: EventInput, occurrence?: string | null, scope: Scope = "all") =>
    this.send<EventDetail>(`/api/events/${id}?${new URLSearchParams(occurrence ? { occurrence, scope } : { scope })}`, "PATCH", patch);
  deleteEvent = (id: string, occurrence?: string | null, scope: Scope = "all") =>
    this.send<void>(`/api/events/${id}?${new URLSearchParams(occurrence ? { occurrence, scope } : { scope })}`, "DELETE");
  respond = (id: string, status: Status) => this.send<EventDetail>(`/api/events/${id}/respond`, "POST", { status });
  invitations = () => this.request<EventDetail[]>("/api/invitations");
  people = () => this.request<{ username: string }[]>("/api/people");
  findTime = (withPeople: string[], minutes: number, from: string, to: string) =>
    this.send<Slot[]>("/api/find-time", "POST", { with: withPeople, minutes, from, to });
  activity = () => this.request<Activity[]>("/api/activity");
  undo = (id: string) => this.send<void>(`/api/activity/${id}/undo`, "POST");
  signOut = () => this.send<void>("/api/auth/sign-out", "POST").catch(() => undefined);

  /** Download a file through the signed-in API. */
  async download(path: string, filename: string): Promise<void> {
    const resp = await this.raw(path);
    const url = URL.createObjectURL(await resp.blob());
    const a = document.createElement("a");
    a.href = url;
    a.download = filename;
    a.click();
    setTimeout(() => URL.revokeObjectURL(url), 1000);
  }
}
