import { useCallback, useEffect, useMemo, useState } from "react";
import { Icon } from "@amy-workspaice/suite/icons";
import type { Ctx } from "../App";
import type { EventInput, Occurrence } from "../api";
import { addDays, browserZone, fmt, sameDay, spanOf, startOfDay, startOfMonth, startOfWeek, wallIn, ymd } from "../dates";
import { TimeGrid } from "./TimeGrid";
import { chooseScope } from "./scope";
import { TaskBits, taskClass } from "./TaskBits";

export type Mode = "day" | "week" | "month" | "agenda";

function range(mode: Mode, date: Date, weekStart: number): Date[] {
  const n = mode === "day" ? 1 : mode === "week" ? 7 : mode === "month" ? 42 : 30;
  const first = mode === "week" ? startOfWeek(date, weekStart) : mode === "month" ? startOfWeek(startOfMonth(date), weekStart) : startOfDay(date);
  return Array.from({ length: n }, (_, i) => addDays(first, i));
}

function title(mode: Mode, date: Date, days: Date[]): string {
  if (mode === "day") return fmt.long(date);
  if (mode === "month") return fmt.month(date);
  const a = days[0];
  const b = days[days.length - 1];
  if (a.getFullYear() !== b.getFullYear()) return `${fmt.short(a)}, ${a.getFullYear()} – ${fmt.short(b)}, ${b.getFullYear()}`;
  return `${fmt.short(a)} – ${fmt.short(b)}, ${b.getFullYear()}`;
}

/** Move or resize an occurrence: asks which occurrences when it repeats, then saves. */
export async function moveOccurrence(ctx: Ctx, o: Occurrence, start: Date, end: Date): Promise<boolean> {
  if (!o.event_id || !o.can_edit) {
    ctx.onError(new Error(o.source === "invite" ? "You're a guest at this event; only the organizer can move it." : `${o.calendar} is read-only here.`));
    return false;
  }
  const patch: EventInput = o.all_day
    ? { all_day: true, start: ymd(start), end: ymd(end) }
    : { start: wallIn(start, o.tz), end: wallIn(end, o.tz) };
  let scope: "one" | "following" | "all" = "all";
  if (o.occurrence) {
    const chosen = await chooseScope("Move a repeating event", "Move");
    if (!chosen) return false;
    scope = chosen;
  }
  try {
    await ctx.api.updateEvent(o.event_id, patch, o.occurrence, scope);
    ctx.touch();
    return true;
  } catch (e) {
    ctx.onError(e);
    return false;
  }
}

export function CalendarView({ ctx, mode, date, onNavigate }: { ctx: Ctx; mode: Mode; date: Date; onNavigate: (mode: Mode, date: Date) => void }) {
  const weekStart = ctx.settings?.week_start ?? 1;
  const days = useMemo(() => range(mode, date, weekStart), [mode, date, weekStart]);
  const [items, setItems] = useState<Occurrence[] | null>(null);
  const [q, setQ] = useState("");
  const { api, onError, changed, hidden } = ctx;

  const load = useCallback(() => {
    api
      .events(ymd(days[0]), ymd(days[days.length - 1]), browserZone(), mode === "agenda" ? q : "")
      .then(setItems)
      .catch(onError);
  }, [api, days, onError, mode, q]);

  useEffect(() => {
    load();
  }, [load, changed]);

  useEffect(() => {
    const t = setInterval(load, 5 * 60000);
    return () => clearInterval(t);
  }, [load]);

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      const t = e.target as HTMLElement;
      if (t.closest("input, textarea, select, dialog, .drawer") || e.metaKey || e.ctrlKey || e.altKey) return;
      const keys: Record<string, () => void> = {
        t: () => onNavigate(mode, new Date()),
        d: () => onNavigate("day", date),
        w: () => onNavigate("week", date),
        m: () => onNavigate("month", date),
        a: () => onNavigate("agenda", date),
        j: () => step(1),
        k: () => step(-1),
        n: () => ctx.create({ kind: "new" }),
      };
      keys[e.key]?.();
    };
    addEventListener("keydown", onKey);
    return () => removeEventListener("keydown", onKey);
  });

  const step = (dir: number) => {
    const next =
      mode === "month" ? new Date(date.getFullYear(), date.getMonth() + dir, 1) : addDays(date, dir * (mode === "day" ? 1 : mode === "week" ? 7 : 30));
    onNavigate(mode, next);
  };

  const shown = (items ?? []).filter((o) => !hidden.has(o.calendar_id) && !(o.source === "invite" && o.my_status === "declined"));

  return (
    <div className="cal-page">
      <div className="cal-toolbar">
        <button onClick={() => onNavigate(mode, new Date())}>Today</button>
        <div className="row tight">
          <button className="icon-button" aria-label="Previous" onClick={() => step(-1)}>
            <Icon name="chevronLeft" />
          </button>
          <button className="icon-button" aria-label="Next" onClick={() => step(1)}>
            <Icon name="chevronRight" />
          </button>
        </div>
        <h1 className="cal-title">{title(mode, date, days)}</h1>
        {mode === "agenda" && (
          <input type="search" placeholder="Search events…" value={q} onChange={(e) => setQ(e.target.value)} aria-label="Search events" />
        )}
        <div className="segmented" role="tablist" aria-label="View">
          {(["day", "week", "month", "agenda"] as Mode[]).map((m) => (
            <button key={m} role="tab" aria-selected={m === mode} className={m === mode ? "active" : ""} onClick={() => onNavigate(m, date)}>
              {m[0].toUpperCase() + m.slice(1)}
            </button>
          ))}
        </div>
      </div>
      {items === null && <p className="muted cal-loading">Loading…</p>}
      {items !== null && (mode === "day" || mode === "week") && (
        <TimeGrid
          ctx={ctx}
          days={days}
          items={shown}
          onDay={(d) => onNavigate("day", d)}
          onMove={(o, s, e) => void moveOccurrence(ctx, o, s, e)}
          onCreate={(start, end, allDay) => ctx.create({ kind: "new", start, end, allDay })}
        />
      )}
      {items !== null && mode === "month" && <MonthGrid ctx={ctx} days={days} month={date.getMonth()} items={shown} onDay={(d) => onNavigate("day", d)} />}
      {items !== null && mode === "agenda" && <Agenda ctx={ctx} days={days} items={shown} />}
    </div>
  );
}

function onDays(items: Occurrence[], day: Date): Occurrence[] {
  const lo = startOfDay(day).getTime();
  const hi = addDays(startOfDay(day), 1).getTime();
  return items.filter((o) => {
    const s = spanOf(o);
    const end = s.end.getTime() === s.start.getTime() ? s.end.getTime() + 1 : s.end.getTime();
    return s.start.getTime() < hi && end > lo;
  });
}

export function Chip({ o, onOpen, draggable = false }: { o: Occurrence; onOpen: (o: Occurrence) => void; draggable?: boolean }) {
  const s = spanOf(o);
  return (
    <button
      className={`chip-event c-${o.color} ${o.all_day ? "all-day" : ""} ${o.source === "invite" && o.my_status !== "accepted" ? "pending" : ""} ${taskClass(o)}`}
      draggable={draggable && o.can_edit}
      onDragStart={(e) => {
        e.dataTransfer.setData("text/x-occurrence", o.id);
        e.dataTransfer.effectAllowed = "move";
      }}
      onClick={(e) => {
        e.stopPropagation();
        onOpen(o);
      }}
      title={o.title}
    >
      {!o.all_day && <span className="chip-time">{fmt.time(s.start)}</span>}
      <span className="clamp1">{o.title}</span>
      {o.recurring && <Icon name="repeat" label="Repeats" size={12} />}
      {o.tasks && <TaskBits o={o} />}
    </button>
  );
}

function MonthGrid({ ctx, days, month, items, onDay }: { ctx: Ctx; days: Date[]; month: number; items: Occurrence[]; onDay: (d: Date) => void }) {
  const today = new Date();
  const [over, setOver] = useState<string | null>(null);
  const drop = (e: React.DragEvent, day: Date) => {
    e.preventDefault();
    setOver(null);
    const id = e.dataTransfer.getData("text/x-occurrence");
    const o = items.find((x) => x.id === id);
    if (!o) return;
    const s = spanOf(o);
    const shift = Math.round((startOfDay(day).getTime() - startOfDay(s.start).getTime()) / 86400000);
    if (!shift) return;
    void moveOccurrence(ctx, o, addDays(s.start, shift), addDays(s.end, shift));
  };
  return (
    <div className="month">
      <div className="month-head">
        {days.slice(0, 7).map((d) => (
          <div key={d.getDay()} className="label">
            {fmt.weekday(d)}
          </div>
        ))}
      </div>
      <div className="month-grid">
        {days.map((d) => {
          const list = onDays(items, d);
          const key = ymd(d);
          return (
            <div
              key={key}
              className={`month-cell ${d.getMonth() !== month ? "other" : ""} ${sameDay(d, today) ? "today" : ""} ${over === key ? "over" : ""}`}
              onClick={() => ctx.create({ kind: "new", start: d, end: addDays(d, 1), allDay: true })}
              onDragOver={(e) => {
                e.preventDefault();
                setOver(key);
              }}
              onDragLeave={() => setOver((o) => (o === key ? null : o))}
              onDrop={(e) => drop(e, d)}
            >
              <button
                className="day-number"
                onClick={(e) => {
                  e.stopPropagation();
                  onDay(d);
                }}
                aria-label={fmt.long(d)}
              >
                {d.getDate()}
              </button>
              {list.slice(0, 3).map((o) => (
                <Chip key={o.id} o={o} onOpen={ctx.open} draggable />
              ))}
              {list.length > 3 && (
                <button
                  className="link small more"
                  onClick={(e) => {
                    e.stopPropagation();
                    onDay(d);
                  }}
                >
                  {list.length - 3} more
                </button>
              )}
            </div>
          );
        })}
      </div>
    </div>
  );
}

function Agenda({ ctx, days, items }: { ctx: Ctx; days: Date[]; items: Occurrence[] }) {
  const groups = days.map((d) => ({ day: d, list: onDays(items, d) })).filter((g) => g.list.length);
  if (!groups.length)
    return (
      <div className="page">
        <div className="empty">
          <p>Nothing in the next 30 days.</p>
          <button className="primary" onClick={() => ctx.create({ kind: "new" })}>
            <Icon name="plus" /> New event
          </button>
        </div>
      </div>
    );
  return (
    <div className="page agenda">
      {groups.map(({ day, list }) => (
        <section key={ymd(day)}>
          <h2 className={sameDay(day, new Date()) ? "today" : ""}>{fmt.long(day)}</h2>
          <ul className="agenda-list">
            {list.map((o) => {
              const s = spanOf(o);
              return (
                <li key={o.id}>
                  <button className={`agenda-row ${taskClass(o)}`} onClick={() => ctx.open(o)}>
                    <span className={`swatch c-${o.color}`} aria-hidden />
                    <span className="agenda-time">{o.all_day ? "All day" : `${fmt.time(s.start)} – ${fmt.time(s.end)}`}</span>
                    <span className="grow-text">
                      <span className="name">{o.title}</span>
                      <span className="small muted clamp1">
                        {[o.calendar, o.location, o.repeat && `repeats ${o.repeat}`, o.source === "invite" ? `invited · ${o.my_status}` : ""].filter(Boolean).join(" · ")}
                      </span>
                    </span>
                    {o.tasks && <TaskBits o={o} size={16} />}
                  </button>
                </li>
              );
            })}
          </ul>
        </section>
      ))}
    </div>
  );
}
