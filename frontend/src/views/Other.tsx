import { useCallback, useEffect, useRef, useState } from "react";
import { Icon } from "@amy-workspaice/suite/icons";
import { PhoneSync } from "@amy-workspaice/suite/phonesync";
import "@amy-workspaice/suite/phonesync.css";
import type { Ctx } from "../App";
import type { Activity, EventDetail, Occurrence, Settings, Status } from "../api";
import { addDays, browserZone, fmt, fromYmd, momentOf, reminderText, spanOf, when, ymd } from "../dates";

export function InvitationsView({ ctx }: { ctx: Ctx }) {
  const [items, setItems] = useState<EventDetail[] | null>(null);
  const { api, onError, changed, touch } = ctx;
  useEffect(() => {
    api.invitations().then(setItems).catch(onError);
  }, [api, onError, changed]);

  const answer = async (id: string, status: Status) => {
    try {
      await api.respond(id, status);
      touch();
    } catch (e) {
      onError(e);
    }
  };

  return (
    <div className="page">
      <h1>Invitations</h1>
      <p className="intro muted">Events people on the install invited you to. Saying yes or maybe puts the time down as busy for you.</p>
      {items?.length === 0 && <p className="muted">No invitations.</p>}
      <ul className="agenda-list">
        {items?.map((d) => {
          const start = d.all_day ? fromYmd(d.start) : momentOf(d.start, d.tz);
          return (
            <li key={d.id} className="card invite">
              <button className="link grow-text" onClick={() => ctx.openEvent(d.id)}>
                <strong>{d.title}</strong>
                <span className="small muted">
                  {d.all_day ? fmt.long(start) : `${fmt.long(start)}, ${fmt.time(start)}`}
                  {d.repeat ? ` · repeats ${d.repeat}` : ""} · from {d.organizer}
                </span>
              </button>
              <div className="row">
                {(["accepted", "tentative", "declined"] as Status[]).map((s) => (
                  <button key={s} className={d.my_status === s ? "primary" : ""} onClick={() => void answer(d.id, s)}>
                    {s === "accepted" ? "Yes" : s === "tentative" ? "Maybe" : "No"}
                  </button>
                ))}
              </div>
            </li>
          );
        })}
      </ul>
    </div>
  );
}

export function ActivityView({ ctx }: { ctx: Ctx }) {
  const [items, setItems] = useState<Activity[] | null>(null);
  const { api, onError, changed, touch } = ctx;
  useEffect(() => {
    api.activity().then(setItems).catch(onError);
  }, [api, onError, changed]);

  return (
    <div className="page">
      <h1>Activity</h1>
      <p className="intro muted">Changes to your calendars, by you, Amy and the people you share with. Undo puts things back as they were.</p>
      {items?.length === 0 && <p className="muted">Nothing yet.</p>}
      <ul className="activity">
        {items?.map((a) => (
          <li key={a.id} className={a.undone ? "undone" : ""}>
            <span className={`who ${a.by === "amy" ? "amy" : ""}`}>{a.by === "amy" ? "Amy" : a.by}</span>
            <span className="what">{a.summary}</span>
            <span className="small faint">{when(a.at)}</span>
            {!a.undone && a.can_undo && (
              <button
                className="link small"
                onClick={() =>
                  void api
                    .undo(a.id)
                    .then(touch)
                    .catch(onError)
                }
              >
                <Icon name="undo" /> Undo
              </button>
            )}
            {a.undone && <span className="small faint">undone</span>}
          </li>
        ))}
      </ul>
    </div>
  );
}

const DAYS = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"];
const toTime = (m: number) => `${String(Math.floor(m / 60)).padStart(2, "0")}:${String(m % 60).padStart(2, "0")}`;
const fromTime = (t: string) => {
  const [h, m] = t.split(":").map(Number);
  return h * 60 + (m || 0);
};

export function SettingsView({ ctx }: { ctx: Ctx }) {
  const { api, settings, onError, setSettings } = ctx;
  const [token, setToken] = useState("");
  const [saved, setSaved] = useState("");
  const [permission, setPermission] = useState(typeof Notification === "undefined" ? "unsupported" : Notification.permission);
  if (!settings) return <div className="page muted">Loading…</div>;
  const zones = (Intl as unknown as { supportedValuesOf?: (k: string) => string[] }).supportedValuesOf?.("timeZone") ?? [settings.timezone];

  const save = async (patch: Partial<Settings> & { ntfy_token?: string }) => {
    try {
      setSettings(await api.saveSettings(patch));
      setSaved("Saved.");
      setTimeout(() => setSaved(""), 1500);
    } catch (e) {
      onError(e);
    }
  };

  return (
    <div className="page settings">
      <h1>Settings</h1>
      <section>
        <h2>Time</h2>
        <label className="field">
          <span className="small muted">Your time zone (Amy and reminders use it; the calendar is drawn in your browser's, {browserZone()})</span>
          <select value={settings.timezone} onChange={(e) => void save({ timezone: e.target.value })}>
            {(zones.includes(settings.timezone) ? zones : [settings.timezone, ...zones]).map((z) => (
              <option key={z}>{z}</option>
            ))}
          </select>
        </label>
        <label className="field">
          <span className="small muted">Weeks start on</span>
          <select value={settings.week_start} onChange={(e) => void save({ week_start: Number(e.target.value) })}>
            <option value={1}>Monday</option>
            <option value={0}>Sunday</option>
            <option value={6}>Saturday</option>
          </select>
        </label>
        <div className="field">
          <span className="small muted">Working hours (free times are found inside them)</span>
          <div className="row">
            <input type="time" value={toTime(settings.work_start)} onChange={(e) => void save({ work_start: fromTime(e.target.value) })} aria-label="Work starts" />
            <span className="muted">to</span>
            <input type="time" value={toTime(settings.work_end)} onChange={(e) => void save({ work_end: fromTime(e.target.value) })} aria-label="Work ends" />
          </div>
          <div className="chips">
            {DAYS.map((d, i) => (
              <label key={d} className="check small">
                <input
                  type="checkbox"
                  checked={settings.work_days.includes(i)}
                  onChange={(e) => void save({ work_days: e.target.checked ? [...settings.work_days, i] : settings.work_days.filter((x) => x !== i) })}
                />
                {d}
              </label>
            ))}
          </div>
        </div>
      </section>
      <section>
        <h2>Reminders</h2>
        <label className="field">
          <span className="small muted">New events get</span>
          <select
            value={settings.default_reminder ?? ""}
            onChange={(e) => void save({ default_reminder: e.target.value === "" ? null : Number(e.target.value) })}
          >
            <option value="">No reminder</option>
            {[0, 5, 10, 15, 30, 60, 1440].map((m) => (
              <option key={m} value={m}>
                {reminderText(m)}
              </option>
            ))}
          </select>
        </label>
        <div className="field">
          <span className="small muted">In this browser</span>
          {permission === "granted" && <span className="small ok">Reminders show as notifications while Calendar is open.</span>}
          {permission === "default" && (
            <button onClick={() => void Notification.requestPermission().then(setPermission)}>
              <Icon name="bell" /> Allow notifications
            </button>
          )}
          {permission === "denied" && <span className="small muted">Notifications are blocked for this site; reminders show inside the page.</span>}
          {permission === "unsupported" && <span className="small muted">This browser can't show notifications; reminders show inside the page.</span>}
        </div>
        <label className="field">
          <span className="small muted">
            On your phone, through ntfy: your topic's full address, like https://ntfy.sh/your-secret-topic (install the ntfy app and subscribe to it)
          </span>
          <input defaultValue={settings.ntfy_url} placeholder="https://ntfy.sh/…" onBlur={(e) => e.target.value !== settings.ntfy_url && void save({ ntfy_url: e.target.value })} />
        </label>
        <label className="field">
          <span className="small muted">ntfy access token, if your topic needs one {settings.ntfy_token_set ? "(one is saved)" : ""}</span>
          <div className="row">
            <input type="password" value={token} onChange={(e) => setToken(e.target.value)} placeholder={settings.ntfy_token_set ? "••••••" : ""} autoComplete="off" />
            <button onClick={() => void save({ ntfy_token: token }).then(() => setToken(""))} disabled={!token}>
              Save token
            </button>
            {settings.ntfy_token_set && <button onClick={() => void save({ ntfy_token: "" })}>Remove</button>}
          </div>
        </label>
      </section>
      <section>
        <h2>Phone sync</h2>
        <PhoneSync api={api} appName="Calendar" onError={onError} />
      </section>
      {saved && <p className="small ok">{saved}</p>}
    </div>
  );
}

type Toast = { id: string; title: string; text: string };

/** Reminders while Calendar is open: a browser notification if allowed, and a note in the page. */
export function ReminderToasts({ ctx }: { ctx: Ctx }) {
  const [toasts, setToasts] = useState<Toast[]>([]);
  const items = useRef<Occurrence[]>([]);
  const shown = useRef(new Set<string>());
  const { api, changed } = ctx;

  const load = useCallback(() => {
    const today = new Date();
    api
      .events(ymd(today), ymd(addDays(today, 2)), browserZone())
      .then((list) => (items.current = list))
      .catch(() => undefined);
  }, [api]);

  useEffect(() => {
    load();
    const t = setInterval(load, 5 * 60000);
    return () => clearInterval(t);
  }, [load, changed]);

  useEffect(() => {
    const check = () => {
      const now = Date.now();
      for (const o of items.current) {
        if (o.source === "invite" && o.my_status !== "accepted" && o.my_status !== "tentative") continue;
        const start = spanOf(o).start.getTime();
        for (const m of o.reminders) {
          const at = start - m * 60000;
          const key = `${o.id}:${m}`;
          if (at <= now && now - at < 90000 && !shown.current.has(key)) {
            shown.current.add(key);
            const text = o.all_day ? "Today" : `${fmt.time(spanOf(o).start)}${o.location ? ` · ${o.location}` : ""}`;
            if (typeof Notification !== "undefined" && Notification.permission === "granted") new Notification(o.title, { body: text, tag: key });
            setToasts((t) => [...t, { id: key, title: o.title, text }]);
          }
        }
      }
    };
    const t = setInterval(check, 30000);
    check();
    return () => clearInterval(t);
  }, []);

  if (!toasts.length) return null;
  return (
    <div className="toasts" role="status">
      {toasts.map((t) => (
        <div key={t.id} className="toast">
          <Icon name="bell" />
          <span className="grow-text">
            <strong>{t.title}</strong>
            <span className="small muted">{t.text}</span>
          </span>
          <button className="link" aria-label="Dismiss" onClick={() => setToasts((all) => all.filter((x) => x.id !== t.id))}>
            <Icon name="close" />
          </button>
        </div>
      ))}
    </div>
  );
}
