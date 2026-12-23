import { useCallback, useEffect, useMemo, useState } from "react";
import { Api, AuthError, getApiKey, prefs, setApiKey, type Calendar, type Occurrence, type Settings, type SystemInfo } from "./api";
import { useSuiteTheme } from "@amy-workspaice/suite/theme";
import { Icon, type IconName } from "@amy-workspaice/suite/icons";
import { DialogHost } from "@amy-workspaice/suite/dialog";
import { browserZone, fromYmd, ymd } from "./dates";
import { CalendarView, type Mode } from "./views/CalendarView";
import { EventDrawer, type Draft } from "./views/EventDrawer";
import { CalendarsView } from "./views/CalendarsView";
import { ActivityView, InvitationsView, ReminderToasts, SettingsView } from "./views/Other";
import { ScopeHost } from "./views/scope";

type Page = "calendar" | "calendars" | "invitations" | "activity" | "settings";
const MODES: Mode[] = ["day", "week", "month", "agenda"];
const PAGES: Page[] = ["calendars", "invitations", "activity", "settings"];

type Route = { page: Page; mode: Mode; date: Date; event: string | null };

function parse(path: string, fallback: Mode): Route {
  const [, first = "", second = ""] = path.split("/");
  if (first === "e" && second) return { page: "calendar", mode: fallback, date: new Date(), event: second };
  if ((MODES as string[]).includes(first)) {
    const date = /^\d{4}-\d{2}-\d{2}$/.test(second) ? fromYmd(second) : new Date();
    return { page: "calendar", mode: first as Mode, date, event: null };
  }
  if ((PAGES as string[]).includes(first)) return { page: first as Page, mode: fallback, date: new Date(), event: null };
  return { page: "calendar", mode: fallback, date: new Date(), event: null };
}

const pathOf = (r: Route) => (r.page === "calendar" ? `/${r.mode}/${ymd(r.date)}` : `/${r.page}`);

export type Ctx = {
  api: Api;
  system: SystemInfo | null;
  settings: Settings | null;
  calendars: Calendar[];
  hidden: Set<string>;
  onError: (e: unknown) => void;
  changed: number;
  touch: () => void;
  open: (o: Occurrence) => void;
  openEvent: (id: string) => void;
  create: (draft: Draft) => void;
  setSettings: (s: Settings) => void;
};

export function App({ signInError = "" }: { signInError?: string }) {
  const [key, setKey] = useState(getApiKey);
  const api = useMemo(() => new Api(key), [key]);
  const [route, setRoute] = useState<Route>(() => parse(location.pathname, (prefs.get("mode") as Mode) || "week"));
  const [error, setError] = useState(signInError);
  const [system, setSystem] = useState<SystemInfo | null>(null);
  const [settings, setSettings] = useState<Settings | null>(null);
  const [calendars, setCalendars] = useState<Calendar[]>([]);
  const [hidden, setHidden] = useState<Set<string>>(() => new Set(prefs.get("hidden").split(",").filter(Boolean)));
  const [menuOpen, setMenuOpen] = useState(false);
  const [changed, setChanged] = useState(0);
  const [draft, setDraft] = useState<Draft | null>(() => (route.event ? { kind: "edit", id: route.event, occurrence: null } : null));

  const logout = useCallback(() => {
    setApiKey("");
    setKey("");
  }, []);

  const onError = useCallback(
    (e: unknown) => {
      if (e instanceof AuthError) logout();
      setError(e instanceof Error ? e.message : String(e));
    },
    [logout],
  );

  const touch = useCallback(() => setChanged((n) => n + 1), []);

  useEffect(() => {
    if (!key) return;
    api.system().then(setSystem).catch(onError);
    api.calendars().then(setCalendars).catch(onError);
  }, [api, key, onError, changed]);

  useEffect(() => {
    if (!key) return;
    api
      .settings()
      .then((s) => {
        const zone = browserZone();
        if (s.timezone === "UTC" && zone !== "UTC") return api.saveSettings({ timezone: zone });
        return s;
      })
      .then(setSettings)
      .catch(onError);
  }, [api, key, onError]);

  useEffect(() => {
    const onPop = () => {
      const r = parse(location.pathname, route.mode);
      setRoute(r);
      setDraft(r.event ? { kind: "edit", id: r.event, occurrence: null } : null);
    };
    addEventListener("popstate", onPop);
    return () => removeEventListener("popstate", onPop);
  }, [route.mode]);

  const go = (r: Route, replace = false) => {
    if (replace) history.replaceState(null, "", pathOf(r));
    else history.pushState(null, "", pathOf(r));
    setRoute(r);
    setMenuOpen(false);
    if (r.page === "calendar") prefs.set("mode", r.mode);
  };

  const toggle = (id: string) => {
    const next = new Set(hidden);
    if (next.has(id)) next.delete(id);
    else next.add(id);
    prefs.set("hidden", [...next].join(","));
    setHidden(next);
  };

  const open = useCallback((o: Occurrence) => {
    if (o.event_id) history.pushState(null, "", `/e/${o.event_id}`);
    setDraft(o.event_id ? { kind: "edit", id: o.event_id, occurrence: o } : { kind: "view", occurrence: o });
  }, []);

  const openEvent = useCallback((id: string) => {
    history.pushState(null, "", `/e/${id}`);
    setDraft({ kind: "edit", id, occurrence: null });
  }, []);

  const closeDraft = () => {
    if (location.pathname.startsWith("/e/")) history.pushState(null, "", pathOf(route));
    setDraft(null);
  };

  if (!key) {
    return (
      <KeyPrompt
        error={error}
        onSubmit={(k) => {
          setError("");
          setApiKey(k);
          setKey(k);
        }}
      />
    );
  }

  const ctx: Ctx = { api, system, settings, calendars, hidden, onError, changed, touch, open, openEvent, create: setDraft, setSettings };
  const nav = (page: Page, icon: IconName, label: string, count?: number) => (
    <button className={route.page === page ? "active" : ""} onClick={() => go({ ...route, page })}>
      <Icon name={icon} /> {label}
      {!!count && <span className="count badge">{count}</span>}
    </button>
  );

  return (
    <div className="shell">
      <aside className={`sidebar ${menuOpen ? "open" : ""}`}>
        <div className="brand">
          <Logo />
          {system && <span className="version">v{system.version}</span>}
        </div>
        <p className="readout product">Calendar</p>
        <button className="primary new-event" onClick={() => setDraft({ kind: "new" })}>
          <Icon name="plus" /> New event
        </button>
        <nav>
          {nav("calendar", "calendar", "Calendar")}
          {nav("invitations", "inbox", "Invitations", system?.counts.invitations)}
          {nav("calendars", "settings", "Calendars and sharing")}
          {nav("activity", "history", "Activity")}
          {nav("settings", "user", "Settings")}
        </nav>
        <div className="cal-list">
          <p className="label">Show</p>
          {calendars.map((c) => (
            <label key={c.id} className="cal-toggle" title={c.mine ? c.name : `${c.name} (${c.owner_name}'s)`}>
              <input type="checkbox" checked={!hidden.has(c.id)} onChange={() => toggle(c.id)} />
              <span className={`swatch c-${c.color}`} aria-hidden />
              <span className="clamp1">{c.name}</span>
              {c.tasks && <Icon name="task" label="From Tasks" />}
              {c.error && <Icon name="block" label={c.error} />}
              {!c.mine && <span className="faint small clamp1">{c.owner_name}</span>}
            </label>
          ))}
        </div>
        {system?.me && (
          <div className="signed-in">
            <span className="small muted">{system.me.username}</span>
            <button className="link small" onClick={() => void api.signOut().then(logout)}>
              Sign out
            </button>
          </div>
        )}
      </aside>
      {menuOpen && <div className="scrim" onClick={() => setMenuOpen(false)} />}
      <div className="main">
        <button className="menu-toggle" aria-label="Menu" onClick={() => setMenuOpen((o) => !o)}>
          <Icon name="menu" size={20} />
        </button>
        {error && (
          <p className="error banner" onClick={() => setError("")}>
            {error}
          </p>
        )}
        {route.page === "calendar" && (
          <CalendarView
            ctx={ctx}
            mode={route.mode}
            date={route.date}
            onNavigate={(mode, date) => go({ page: "calendar", mode, date, event: null }, mode === route.mode)}
          />
        )}
        {route.page === "calendars" && <CalendarsView ctx={ctx} />}
        {route.page === "invitations" && <InvitationsView ctx={ctx} />}
        {route.page === "activity" && <ActivityView ctx={ctx} />}
        {route.page === "settings" && <SettingsView ctx={ctx} />}
      </div>
      {draft && <EventDrawer key={draft.kind === "edit" ? draft.id + (draft.occurrence?.id ?? "") : draft.kind} ctx={ctx} draft={draft} onClose={closeDraft} />}
      <ReminderToasts ctx={ctx} />
      <ScopeHost />
      <DialogHost />
    </div>
  );
}

function KeyPrompt({ error, onSubmit }: { error: string; onSubmit: (key: string) => void }) {
  const [value, setValue] = useState("");
  return (
    <form
      className="key-prompt"
      onSubmit={(e) => {
        e.preventDefault();
        if (value.trim()) onSubmit(value.trim());
      }}
    >
      <div className="brand big">
        <Logo />
        <p className="readout product">Calendar</p>
      </div>
      <p className="muted">
        Installed from the hub? Use its <strong>Open</strong> button and you're signed in automatically. Otherwise enter Calendar's API key:
        it's printed in the container logs on first start and saved to <code>/data/secrets/api_key</code>.
      </p>
      <input type="password" autoFocus placeholder="amy-..." value={value} onChange={(e) => setValue(e.target.value)} />
      <button type="submit" className="primary">
        Continue
      </button>
      {error && <p className="error">{error}</p>}
    </form>
  );
}

function Logo() {
  const suite = useSuiteTheme();
  if (suite?.brand.logo || suite?.brand.name) {
    return (
      <span className="brand-custom">
        {suite.brand.logo && <img className="brand-logo custom" src={suite.brand.logo} alt={suite.brand.name ?? "Logo"} />}
        {suite.brand.name && !suite.brand.logo && <span className="brand-name">{suite.brand.name}</span>}
      </span>
    );
  }
  return (
    <>
      <img className="brand-logo on-dark" src="/brand/amy-workspaice-lockup.svg" alt="Amy-WorkspAIce" />
      <img className="brand-logo on-light" src="/brand/amy-workspaice-lockup-light.svg" alt="Amy-WorkspAIce" />
    </>
  );
}
