import { useEffect, useMemo, useState } from "react";
import { Icon } from "@amy-workspaice/suite/icons";
import { confirmDialog } from "@amy-workspaice/suite/dialog";
import type { Ctx } from "../App";
import type { EventDetail, EventInput, Occurrence, Slot, Status } from "../api";
import { addDays, addMinutes, browserZone, fmt, fromYmd, hm, momentOf, reminderText, spanOf, startOfDay, wallIn, ymd } from "../dates";
import { chooseScope } from "./scope";
import { TaskBits, taskClass, taskLink, taskSummary } from "./TaskBits";
import { useSuiteTheme, type SuiteTheme } from "@amy-workspaice/suite/theme";
import { appLink } from "@amy-workspaice/suite/people";
import { PersonPicker, suggestFrom } from "@amy-workspaice/suite/picker";

export type Draft =
  | { kind: "new"; start?: Date; end?: Date; allDay?: boolean }
  | { kind: "edit"; id: string; occurrence: Occurrence | null }
  | { kind: "view"; occurrence: Occurrence };

type Form = {
  title: string;
  calendar_id: string;
  all_day: boolean;
  startDate: string;
  startTime: string;
  endDate: string;
  endTime: string;
  tz: string;
  repeat: string;
  until: string;
  location: string;
  description: string;
  reminders: number[];
  guests: string[];
  busy: boolean;
};

const REPEATS: [string, string][] = [
  ["", "Doesn't repeat"],
  ["FREQ=DAILY", "Every day"],
  ["FREQ=WEEKLY;BYDAY=MO,TU,WE,TH,FR", "Every weekday"],
  ["FREQ=WEEKLY", "Every week"],
  ["FREQ=WEEKLY;INTERVAL=2", "Every 2 weeks"],
  ["FREQ=MONTHLY", "Every month"],
  ["FREQ=YEARLY", "Every year"],
];
const REMINDERS = [0, 5, 10, 15, 30, 60, 120, 1440, 2880, 10080];

function splitRule(rule: string): { repeat: string; until: string } {
  const parts = rule.split(";").filter(Boolean);
  const until = parts.find((p) => p.startsWith("UNTIL="));
  const rest = parts.filter((p) => !p.startsWith("UNTIL=")).join(";");
  const u = until ? until.slice(6, 14) : "";
  return { repeat: rest, until: u ? `${u.slice(0, 4)}-${u.slice(4, 6)}-${u.slice(6, 8)}` : "" };
}

function joinRule(repeat: string, until: string): string {
  if (!repeat) return "";
  return until ? `${repeat};UNTIL=${until.replaceAll("-", "")}` : repeat;
}

function blank(ctx: Ctx, draft: Extract<Draft, { kind: "new" }>): Form {
  const own = ctx.calendars.filter((c) => c.kind === "own" && (c.role === "owner" || c.role === "editor"));
  const now = new Date();
  const start = draft.start ?? addMinutes(startOfDay(now), Math.ceil((now.getHours() * 60 + now.getMinutes() + 1) / 30) * 30);
  const allDay = !!draft.allDay;
  const end = draft.end ?? (allDay ? addDays(start, 1) : addMinutes(start, 60));
  const reminder = ctx.settings?.default_reminder;
  return {
    title: "",
    calendar_id: own.find((c) => c.mine)?.id ?? own[0]?.id ?? "",
    all_day: allDay,
    startDate: ymd(start),
    startTime: hm(start),
    endDate: ymd(allDay ? addDays(end, -1) : end),
    endTime: hm(end),
    tz: browserZone(),
    repeat: "",
    until: "",
    location: "",
    description: "",
    reminders: reminder === null || reminder === undefined ? [] : [reminder],
    guests: [],
    busy: true,
  };
}

function fromDetail(d: EventDetail, o: Occurrence | null): Form {
  let start = d.start;
  let end = d.end;
  if (o && !o.all_day) {
    start = wallIn(new Date(o.start), d.tz);
    end = wallIn(new Date(o.end), d.tz);
  } else if (o && o.all_day) {
    start = o.start;
    end = o.end;
  }
  const { repeat, until } = splitRule(d.rrule);
  return {
    title: d.title,
    calendar_id: d.calendar_id,
    all_day: d.all_day,
    startDate: start.slice(0, 10),
    startTime: d.all_day ? "09:00" : start.slice(11, 16),
    endDate: d.all_day ? ymd(addDays(fromYmd(end), -1)) : end.slice(0, 10),
    endTime: d.all_day ? "10:00" : end.slice(11, 16),
    tz: d.tz,
    repeat,
    until,
    location: d.location,
    description: d.description,
    reminders: d.reminders,
    guests: d.attendees.map((a) => a.username),
    busy: d.busy,
  };
}

function toInput(f: Form): EventInput {
  const all = f.all_day;
  return {
    calendar_id: f.calendar_id,
    title: f.title.trim(),
    all_day: all,
    start: all ? f.startDate : `${f.startDate}T${f.startTime}`,
    end: all ? ymd(addDays(fromYmd(f.endDate || f.startDate), 1)) : `${f.endDate}T${f.endTime}`,
    tz: f.tz,
    location: f.location,
    description: f.description,
    rrule: joinRule(f.repeat, f.until),
    reminders: f.reminders,
    attendees: f.guests.map((username) => ({ username })),
    busy: f.busy,
  };
}

function changes(before: EventInput, after: EventInput): EventInput {
  const out: Record<string, unknown> = {};
  for (const [k, v] of Object.entries(after)) {
    if (JSON.stringify(v) !== JSON.stringify((before as Record<string, unknown>)[k])) out[k] = v;
  }
  if ("start" in out || "end" in out || "all_day" in out) Object.assign(out, { start: after.start, end: after.end, all_day: after.all_day });
  return out as EventInput;
}

/** Where an event's meeting notes open in Docs (AMY-220): Docs finds the page for this event, or
 * makes it with the title, time and guests. One page per meeting of a repeating event. */
export function notesLink(suite: SuiteTheme | null, d: EventDetail, saved: EventInput, o: Occurrence | null): string | null {
  const p = new URLSearchParams({ event: d.id, title: saved.title ?? d.title, start: saved.start ?? d.start, end: saved.end ?? "", tz: saved.tz ?? "" });
  if (saved.all_day) p.set("all_day", "true");
  if (o?.recurring && o.occurrence) p.set("occurrence", o.occurrence);
  for (const g of [d.organizer, ...d.attendees.map((a) => a.username)]) if (g) p.append("guest", g);
  return appLink(suite, "docs", `/meeting?${p}`);
}

export function EventDrawer({ ctx, draft, onClose }: { ctx: Ctx; draft: Draft; onClose: () => void }) {
  const [detail, setDetail] = useState<EventDetail | null>(null);
  const [form, setForm] = useState<Form | null>(() => (draft.kind === "new" ? blank(ctx, draft) : null));
  const [initial, setInitial] = useState<EventInput | null>(null);
  const [busy, setBusy] = useState(false);
  const [guest, setGuest] = useState("");
  const search = useMemo(() => suggestFrom((path) => ctx.api.raw(path)), [ctx.api]);
  const [slots, setSlots] = useState<Slot[] | null>(null);
  const occurrence = draft.kind === "new" ? null : draft.occurrence;
  const suite = useSuiteTheme();

  useEffect(() => {
    if (draft.kind !== "edit") return;
    ctx.api
      .event(draft.id)
      .then((d) => {
        setDetail(d);
        const f = fromDetail(d, draft.occurrence);
        setForm(f);
        setInitial(toInput(f));
      })
      .catch((e) => {
        ctx.onError(e);
        onClose();
      });
  }, [draft, ctx.api]);

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => e.key === "Escape" && !document.querySelector("dialog[open]") && onClose();
    addEventListener("keydown", onKey);
    return () => removeEventListener("keydown", onKey);
  }, [onClose]);

  const editable = draft.kind === "new" || (detail?.can_edit ?? false);
  const notes = detail && initial && draft.kind === "edit" ? notesLink(suite, detail, initial, occurrence) : null;
  const calendars = useMemo(() => ctx.calendars.filter((c) => c.kind === "own" && (c.role === "owner" || c.role === "editor")), [ctx.calendars]);
  const zones = useMemo(() => {
    const list = (Intl as unknown as { supportedValuesOf?: (k: string) => string[] }).supportedValuesOf?.("timeZone") ?? [];
    return list.includes(form?.tz ?? "") ? list : [form?.tz ?? "UTC", ...list];
  }, [form?.tz]);

  if (draft.kind === "view") return <ReadOnly o={draft.occurrence} onClose={onClose} />;
  if (!form)
    return (
      <Shell onClose={onClose}>
        <p className="muted">Loading…</p>
      </Shell>
    );

  const set = <K extends keyof Form>(k: K, v: Form[K]) => setForm({ ...form, [k]: v });

  const setStart = (date: string, time: string) => {
    if (form.all_day) {
      const days = Math.round((fromYmd(form.endDate).getTime() - fromYmd(form.startDate).getTime()) / 86400000);
      return setForm({ ...form, startDate: date, endDate: ymd(addDays(fromYmd(date), Math.max(0, days))) });
    }
    const before = momentOf(`${form.startDate}T${form.startTime}`, form.tz);
    const after = momentOf(`${date}T${time}`, form.tz);
    const end = new Date(momentOf(`${form.endDate}T${form.endTime}`, form.tz).getTime() + (after.getTime() - before.getTime()));
    const wall = wallIn(end, form.tz);
    setForm({ ...form, startDate: date, startTime: time, endDate: wall.slice(0, 10), endTime: wall.slice(11, 16) });
  };

  const save = async () => {
    if (!form.title.trim()) return ctx.onError(new Error("Give the event a title."));
    const input = toInput(form);
    setBusy(true);
    try {
      if (draft.kind === "new") {
        await ctx.api.createEvent(input);
      } else if (detail) {
        const patch = changes(initial!, input);
        if (Object.keys(patch).length) {
          let scope: "one" | "following" | "all" = "all";
          if (occurrence?.occurrence) {
            const chosen = await chooseScope("Save a repeating event", "Save");
            if (!chosen) return;
            scope = chosen;
          }
          await ctx.api.updateEvent(detail.id, patch, occurrence?.occurrence, scope);
        }
      }
      ctx.touch();
      onClose();
    } catch (e) {
      ctx.onError(e);
    } finally {
      setBusy(false);
    }
  };

  const remove = async () => {
    if (!detail) return;
    let scope: "one" | "following" | "all" = "all";
    if (occurrence?.occurrence) {
      const chosen = await chooseScope("Delete a repeating event", "Delete");
      if (!chosen) return;
      scope = chosen;
    } else if (!(await confirmDialog({ title: `Delete ${detail.title}?`, text: "You can undo it in Activity.", ok: "Delete", danger: true }))) {
      return;
    }
    try {
      await ctx.api.deleteEvent(detail.id, occurrence?.occurrence, scope);
      ctx.touch();
      onClose();
    } catch (e) {
      ctx.onError(e);
    }
  };

  const answer = async (status: Status) => {
    if (!detail) return;
    try {
      setDetail(await ctx.api.respond(detail.id, status));
      ctx.touch();
    } catch (e) {
      ctx.onError(e);
    }
  };

  const addGuest = (picked?: string) => {
    const name = (picked ?? guest).trim().replace(/^@/, "");
    if (name && !form.guests.some((g) => g.toLowerCase() === name.toLowerCase())) set("guests", [...form.guests, name]);
    setGuest("");
  };

  const findTime = async () => {
    const minutes = form.all_day ? 60 : Math.max(15, Math.round((momentOf(`${form.endDate}T${form.endTime}`, form.tz).getTime() - momentOf(`${form.startDate}T${form.startTime}`, form.tz).getTime()) / 60000));
    try {
      setSlots(await ctx.api.findTime(form.guests, minutes, form.startDate, ymd(addDays(fromYmd(form.startDate), 13))));
    } catch (e) {
      ctx.onError(e);
    }
  };

  const pick = (s: Slot, minutes: number) => {
    const start = new Date(s.start);
    const end = addMinutes(start, minutes);
    const a = wallIn(start, form.tz);
    const b = wallIn(end, form.tz);
    setForm({ ...form, all_day: false, startDate: a.slice(0, 10), startTime: a.slice(11, 16), endDate: b.slice(0, 10), endTime: b.slice(11, 16) });
    setSlots(null);
  };

  const zoneNote = form.tz !== browserZone() && !form.all_day;
  const guestView = detail && detail.role === "guest";

  return (
    <Shell onClose={onClose}>
      {guestView && detail && (
        <div className="notice">
          <p>
            <strong>{detail.organizer}</strong> invited you. {detail.my_status === "needs-action" ? "Will you go?" : `You answered ${detail.my_status}.`}
          </p>
          <div className="row">
            {(["accepted", "tentative", "declined"] as Status[]).map((s) => (
              <button key={s} className={detail.my_status === s ? "primary" : ""} onClick={() => void answer(s)}>
                {s === "accepted" ? "Yes" : s === "tentative" ? "Maybe" : "No"}
              </button>
            ))}
          </div>
        </div>
      )}
      <input
        className="title-input"
        placeholder="Add a title"
        value={form.title}
        onChange={(e) => set("title", e.target.value)}
        readOnly={!editable}
        autoFocus={draft.kind === "new"}
        aria-label="Title"
        onKeyDown={(e) => e.key === "Enter" && editable && void save()}
      />
      {occurrence?.recurring && detail && (
        <p className="small muted">
          <Icon name="repeat" /> {detail.repeat ? `Repeats ${detail.repeat}` : "One changed time of a repeating event"}
        </p>
      )}
      <fieldset className="when" disabled={!editable}>
        <label className="check">
          <input type="checkbox" checked={form.all_day} onChange={(e) => set("all_day", e.target.checked)} /> All day
        </label>
        <div className="when-row">
          <input type="date" value={form.startDate} onChange={(e) => setStart(e.target.value, form.startTime)} aria-label="Start date" required />
          {!form.all_day && <input type="time" step={300} value={form.startTime} onChange={(e) => setStart(form.startDate, e.target.value)} aria-label="Start time" />}
          <span className="muted">to</span>
          {!form.all_day && <input type="time" step={300} value={form.endTime} onChange={(e) => set("endTime", e.target.value)} aria-label="End time" />}
          <input type="date" value={form.endDate} onChange={(e) => set("endDate", e.target.value)} aria-label="End date" />
        </div>
        {!form.all_day && (
          <label className="field">
            <span className="small muted">Time zone{zoneNote ? ` (you're in ${browserZone()})` : ""}</span>
            <select value={form.tz} onChange={(e) => set("tz", e.target.value)}>
              {zones.map((z) => (
                <option key={z}>{z}</option>
              ))}
            </select>
          </label>
        )}
        <div className="when-row">
          <select value={REPEATS.some(([v]) => v === form.repeat) ? form.repeat : "custom"} onChange={(e) => set("repeat", e.target.value === "custom" ? form.repeat || "FREQ=WEEKLY" : e.target.value)} aria-label="Repeat">
            {REPEATS.map(([v, label]) => (
              <option key={v} value={v}>
                {label}
              </option>
            ))}
            <option value="custom">Custom rule…</option>
          </select>
          {form.repeat && (
            <label className="inline small muted">
              until <input type="date" value={form.until} onChange={(e) => set("until", e.target.value)} aria-label="Repeat until" />
            </label>
          )}
        </div>
        {form.repeat && !REPEATS.some(([v]) => v === form.repeat) && (
          <label className="field">
            <span className="small muted">Rule (RFC 5545, like FREQ=WEEKLY;BYDAY=MO,WE)</span>
            <input value={form.repeat} onChange={(e) => set("repeat", e.target.value.toUpperCase())} />
          </label>
        )}
      </fieldset>
      {editable && (
        <label className="field">
          <span className="small muted">Calendar</span>
          <select value={form.calendar_id} onChange={(e) => set("calendar_id", e.target.value)}>
            {calendars.map((c) => (
              <option key={c.id} value={c.id}>
                {c.name}
                {c.mine ? "" : ` (${c.owner_name}'s)`}
              </option>
            ))}
          </select>
        </label>
      )}
      <label className="field">
        <span className="small muted">Place</span>
        <input value={form.location} onChange={(e) => set("location", e.target.value)} readOnly={!editable} placeholder="Add a place or link" />
      </label>
      <div className="field">
        <span className="small muted">Guests (suite accounts)</span>
        <div className="chips">
          {form.guests.map((g) => {
            const st = detail?.attendees.find((a) => a.username.toLowerCase() === g.toLowerCase())?.status;
            return (
              <span key={g} className="tag">
                <Icon name="user" size={12} /> {g}
                {st && st !== "needs-action" && <span className={st === "accepted" ? "ok" : "faint"}> · {st}</span>}
                {editable && (
                  <button className="link small" aria-label={`Remove ${g}`} onClick={() => set("guests", form.guests.filter((x) => x !== g))}>
                    <Icon name="close" size={12} />
                  </button>
                )}
              </span>
            );
          })}
        </div>
        {editable && (
          <div className="row">
            <PersonPicker
              search={search}
              value={guest}
              onChange={setGuest}
              onPick={(name) => addGuest(name)}
              exclude={form.guests}
              label="Guest"
              placeholder="Add someone by name or username"
            />
            <button onClick={() => addGuest()} disabled={!guest.trim()}>
              Add
            </button>
            {form.guests.length > 0 && (
              <button onClick={() => void findTime()}>
                <Icon name="search" /> Find a time
              </button>
            )}
          </div>
        )}
        {slots && (
          <div className="slots">
            {slots.length ? (
              slots.map((s) => {
                const minutes = Math.round((momentOf(`${form.endDate}T${form.endTime}`, form.tz).getTime() - momentOf(`${form.startDate}T${form.startTime}`, form.tz).getTime()) / 60000) || 60;
                return (
                  <button key={s.start} className="chip" onClick={() => pick(s, minutes)}>
                    {fmt.day(new Date(s.start))} {fmt.time(new Date(s.start))}
                  </button>
                );
              })
            ) : (
              <span className="small muted">No time when everyone's free in your working hours over the next two weeks.</span>
            )}
          </div>
        )}
      </div>
      <div className="field">
        <span className="small muted">Reminders</span>
        <div className="chips">
          {form.reminders.map((m) => (
            <span key={m} className="tag">
              <Icon name="bell" size={12} /> {reminderText(m)}
              {editable && (
                <button className="link small" aria-label="Remove reminder" onClick={() => set("reminders", form.reminders.filter((x) => x !== m))}>
                  <Icon name="close" size={12} />
                </button>
              )}
            </span>
          ))}
          {editable && form.reminders.length < 5 && (
            <select
              value=""
              aria-label="Add a reminder"
              onChange={(e) => e.target.value && set("reminders", [...form.reminders, Number(e.target.value)].sort((a, b) => a - b))}
            >
              <option value="">Add a reminder…</option>
              {REMINDERS.filter((m) => !form.reminders.includes(m)).map((m) => (
                <option key={m} value={m}>
                  {reminderText(m)}
                </option>
              ))}
            </select>
          )}
        </div>
      </div>
      <label className="field">
        <span className="small muted">Notes</span>
        <textarea rows={4} value={form.description} onChange={(e) => set("description", e.target.value)} readOnly={!editable} />
      </label>
      {editable && (
        <label className="field">
          <span className="small muted">Show me as</span>
          <select value={form.busy ? "busy" : "free"} onChange={(e) => set("busy", e.target.value === "busy")}>
            <option value="busy">Busy</option>
            <option value="free">Free</option>
          </select>
        </label>
      )}
      {detail && (
        <p className="small faint">
          In {detail.calendar}, {detail.organizer}'s · added by {detail.created_by}
        </p>
      )}
      <div className="drawer-actions">
        {editable && (
          <button className="primary" onClick={() => void save()} disabled={busy}>
            <Icon name="check" /> {draft.kind === "new" ? "Add event" : "Save"}
          </button>
        )}
        <button onClick={onClose}>{editable ? "Cancel" : "Close"}</button>
        {notes && (
          <a className="button secondary" href={notes} target="_blank" rel="noreferrer" title="Open this meeting's notes in Docs, or start them">
            <Icon name="doc" /> Meeting notes
          </a>
        )}
        {detail?.can_edit && (
          <button className="link danger" onClick={() => void remove()}>
            <Icon name="trash" /> Delete
          </button>
        )}
      </div>
    </Shell>
  );
}

function Shell({ children, onClose }: { children: React.ReactNode; onClose: () => void }) {
  return (
    <>
      <div className="drawer-scrim" onClick={onClose} />
      <aside className="drawer" role="dialog" aria-label="Event">
        <div className="drawer-head">
          <button className="link" aria-label="Close" onClick={onClose}>
            <Icon name="close" size={20} />
          </button>
        </div>
        <div className="drawer-body">{children}</div>
      </aside>
    </>
  );
}

function ReadOnly({ o, onClose }: { o: Occurrence; onClose: () => void }) {
  const s = spanOf(o);
  const suite = useSuiteTheme();
  const link = taskLink(suite, o);
  return (
    <Shell onClose={onClose}>
      <h2 className={taskClass(o)}>
        {o.title} {o.task && <TaskBits o={o} size={16} />}
      </h2>
      {o.task && <p className="muted">{taskSummary(o)}</p>}
      <p>
        {o.all_day
          ? `${fmt.long(s.start)}${s.end.getTime() - s.start.getTime() > 86400000 ? ` – ${fmt.long(addDays(s.end, -1))}` : ""}, all day`
          : `${fmt.long(s.start)}, ${fmt.time(s.start)} – ${fmt.time(s.end)}`}
      </p>
      {o.location && <p className="muted">{o.location}</p>}
      {o.description && <p className="pre">{o.description}</p>}
      <p className="small faint">
        From {o.calendar}
        {o.task
          ? ", read live from Tasks: tick it off or change it there."
          : o.tasks
            ? ", your Tasks calendar feed: change it in Tasks."
            : ", a subscribed calendar: change it where it comes from."}
      </p>
      <div className="drawer-actions">
        {link && (
          <a className="button primary" href={link} target="_blank" rel="noopener">
            <Icon name="external" /> Open in Tasks
          </a>
        )}
        <button onClick={onClose}>Close</button>
      </div>
    </Shell>
  );
}
