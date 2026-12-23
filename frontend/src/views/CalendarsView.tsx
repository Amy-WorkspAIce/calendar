import { useEffect, useState } from "react";
import { Icon } from "@amy-workspaice/suite/icons";
import { confirmDialog, promptDialog } from "@amy-workspaice/suite/dialog";
import type { Ctx } from "../App";
import type { Calendar } from "../api";
import { when } from "../dates";

async function copy(text: string): Promise<boolean> {
  try {
    await navigator.clipboard.writeText(text);
    return true;
  } catch {
    const area = document.createElement("textarea");
    area.value = text;
    document.body.appendChild(area);
    area.select();
    const ok = document.execCommand("copy");
    area.remove();
    return ok;
  }
}

export function CalendarsView({ ctx }: { ctx: Ctx }) {
  const { api, calendars, onError, touch, system } = ctx;
  const [url, setUrl] = useState("");
  const [adding, setAdding] = useState(false);
  const mine = calendars.filter((c) => c.mine && c.kind === "own");
  const subs = calendars.filter((c) => c.mine && c.kind === "subscription");
  const shared = calendars.filter((c) => !c.mine);
  const colors = system?.colors ?? ["magenta"];

  const run = async (fn: () => Promise<unknown>) => {
    try {
      await fn();
      touch();
    } catch (e) {
      onError(e);
    }
  };

  const newCalendar = async () => {
    const name = await promptDialog({ title: "New calendar", label: "Name", ok: "Make it" });
    if (name) await run(() => api.createCalendar(name, colors[(mine.length + 1) % colors.length]));
  };

  const subscribe = async () => {
    if (!url.trim()) return;
    setAdding(true);
    await run(() => api.subscribe(url.trim()));
    setUrl("");
    setAdding(false);
  };

  return (
    <div className="page">
      <div className="page-head">
        <h1>Calendars and sharing</h1>
        <button className="primary" onClick={() => void newCalendar()}>
          <Icon name="plus" /> New calendar
        </button>
      </div>
      <p className="intro muted">
        Your calendars are private: others only see when you're busy, never what the events are. Share a calendar to let people see it, or change
        it too.
      </p>
      <section>
        <h2>Your calendars</h2>
        {mine.map((c) => (
          <CalendarCard key={c.id} ctx={ctx} c={c} colors={colors} run={run} />
        ))}
      </section>
      <section>
        <h2>Subscribed</h2>
        <p className="muted small">
          Read-only calendars from an address (ICS or webcal): holidays, a work calendar, or your Tasks time blocks and due dates.
        </p>
        <div className="card">
          <h3>
            <Icon name="task" /> Show your Tasks here
          </h3>
          {system?.tasks ? (
            <p className="small">
              In Tasks, open <strong>Settings → Calendar feed</strong>, turn it on and copy its address, then paste it below. Calendar reads it from
              Tasks directly, so your time blocks and dated tasks show up here, and stay in Tasks.
            </p>
          ) : (
            <p className="small muted">Install Tasks (or reinstall Calendar after it) so Calendar can read your Tasks calendar feed.</p>
          )}
        </div>
        <div className="row">
          <input
            className="grow-input"
            placeholder="https://… or webcal://… or a Tasks feed link"
            value={url}
            onChange={(e) => setUrl(e.target.value)}
            onKeyDown={(e) => e.key === "Enter" && void subscribe()}
            aria-label="Calendar address"
          />
          <button onClick={() => void subscribe()} disabled={adding || !url.trim()}>
            {adding ? "Checking…" : "Subscribe"}
          </button>
        </div>
        {subs.map((c) => (
          <CalendarCard key={c.id} ctx={ctx} c={c} colors={colors} run={run} />
        ))}
      </section>
      {shared.length > 0 && (
        <section>
          <h2>Shared with you</h2>
          {shared.map((c) => (
            <div key={c.id} className="card row">
              <span className={`swatch c-${c.color}`} aria-hidden />
              <strong>{c.name}</strong>
              <span className="muted">
                {c.owner_name}'s · you can {c.role === "editor" ? "change events" : "see events"}
              </span>
            </div>
          ))}
        </section>
      )}
    </div>
  );
}

function CalendarCard({ ctx, c, colors, run }: { ctx: Ctx; c: Calendar; colors: string[]; run: (fn: () => Promise<unknown>) => Promise<void> }) {
  const { api } = ctx;
  const [feed, setFeed] = useState<string | null>(null);
  const [who, setWho] = useState("");
  const [role, setRole] = useState<"viewer" | "editor">("viewer");
  const [note, setNote] = useState("");

  useEffect(() => {
    if (c.kind === "own" && c.feed) api.feedPath(c.id).then((r) => setFeed(r.path)).catch(() => setFeed(null));
    else setFeed(null);
  }, [api, c.id, c.kind, c.feed]);

  const rename = async () => {
    const name = await promptDialog({ title: "Rename calendar", label: "Name", value: c.name });
    if (name) await run(() => api.updateCalendar(c.id, { name }));
  };

  const remove = async () => {
    const ok = await confirmDialog({
      title: `Delete ${c.name}?`,
      text: c.kind === "own" ? "Its events go too. You can undo it in Activity." : "You can subscribe again with its address.",
      ok: "Delete",
      danger: true,
    });
    if (ok) await run(() => api.deleteCalendar(c.id));
  };

  const importFile = async (file: File) => {
    try {
      const r = await api.importIcs(c.id, await file.text());
      setNote(`Added ${r.created}, updated ${r.updated}.` + (r.problems.length ? ` Skipped: ${r.problems.join("; ")}` : ""));
      ctx.touch();
    } catch (e) {
      ctx.onError(e);
    }
  };

  const share = async () => {
    if (!who.trim()) return;
    await run(() => api.share(c.id, who.trim(), role));
    setWho("");
  };

  const feedUrl = feed ? location.origin + feed : "";

  return (
    <div className="card cal-card">
      <div className="row">
        <span className={`swatch big c-${c.color}`} aria-hidden />
        <strong className="grow-text">{c.name}</strong>
        {c.tasks && <span className="tag">Tasks</span>}
        <select value={c.color} onChange={(e) => void run(() => api.updateCalendar(c.id, { color: e.target.value }))} aria-label="Color">
          {colors.map((x) => (
            <option key={x} value={x}>
              {x}
            </option>
          ))}
        </select>
        <button className="link small" onClick={() => void rename()}>
          <Icon name="edit" /> Rename
        </button>
        {c.kind === "subscription" && (
          <button className="link small" onClick={() => void run(() => api.refresh(c.id))}>
            <Icon name="restart" /> Refresh
          </button>
        )}
        <button className="link small danger" onClick={() => void remove()}>
          <Icon name="trash" /> Delete
        </button>
      </div>
      {c.kind === "subscription" && (
        <p className="small muted">
          {c.url && <span className="clamp1">{c.url} · </span>}
          {c.fetched_at ? `checked ${when(c.fetched_at)}` : "not fetched yet"}
          {c.error && <span className="error"> · {c.error}</span>}
        </p>
      )}
      <label className="check small">
        <input type="checkbox" checked={c.free_busy} onChange={(e) => void run(() => api.updateCalendar(c.id, { free_busy: e.target.checked }))} />
        Count its events when others look for a free time
      </label>
      {c.kind === "own" && (
        <>
          <div className="share">
            <span className="label">Shared with</span>
            {(c.shares ?? []).length === 0 && <span className="small muted">Nobody: it's private.</span>}
            {(c.shares ?? []).map((s) => (
              <span key={s.username} className="tag">
                {s.username === "*" ? "Everyone signed in" : s.username} · {s.role === "editor" ? "can change" : "can see"}
                <button className="link small" aria-label={`Stop sharing with ${s.username}`} onClick={() => void run(() => api.share(c.id, s.username, null))}>
                  <Icon name="close" size={12} />
                </button>
              </span>
            ))}
            <div className="row">
              <input value={who} onChange={(e) => setWho(e.target.value)} placeholder="Username, or everyone" onKeyDown={(e) => e.key === "Enter" && void share()} aria-label="Share with" />
              <select value={role} onChange={(e) => setRole(e.target.value as "viewer" | "editor")} aria-label="Role">
                <option value="viewer">Can see events</option>
                <option value="editor">Can change events</option>
              </select>
              <button onClick={() => void share()} disabled={!who.trim()}>
                <Icon name="share" /> Share
              </button>
            </div>
          </div>
          <div className="row small">
            <button className="link small" onClick={() => void api.download(`/api/calendars/${c.id}/ics`, `${c.name}.ics`).catch(ctx.onError)}>
              <Icon name="download" /> Export .ics
            </button>
            <label className="link small file-pick">
              <Icon name="upload" /> Import .ics
              <input type="file" accept=".ics,text/calendar" hidden onChange={(e) => e.target.files?.[0] && void importFile(e.target.files[0])} />
            </label>
            {feed ? (
              <>
                <button className="link small" onClick={() => void copy(feedUrl).then((ok) => setNote(ok ? "Feed address copied. Anyone with it can see this calendar's events." : feedUrl))}>
                  <Icon name="link" /> Copy feed address
                </button>
                <button className="link small" onClick={() => void run(() => api.setFeed(c.id, false))}>
                  Turn the feed off
                </button>
              </>
            ) : (
              <button className="link small" onClick={() => void run(() => api.setFeed(c.id, true))}>
                <Icon name="link" /> Make a private feed address
              </button>
            )}
          </div>
        </>
      )}
      {note && <p className="small ok-notice notice">{note}</p>}
    </div>
  );
}
