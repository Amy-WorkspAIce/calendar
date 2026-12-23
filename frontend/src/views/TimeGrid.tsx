import { useEffect, useRef, useState } from "react";
import { Icon } from "@amy-workspaice/suite/icons";
import type { Ctx } from "../App";
import type { Occurrence } from "../api";
import { addDays, addMinutes, fmt, minutesOf, sameDay, spanOf, startOfDay, ymd } from "../dates";
import { Chip } from "./CalendarView";
import { TaskBits, taskClass } from "./TaskBits";

const HOUR = 48;
const SNAP = 15;
const PX_PER_MIN = HOUR / 60;

type Segment = { o: Occurrence; top: number; height: number; col: number; cols: number; startsHere: boolean; endsHere: boolean };
type Drag = { id: string; mode: "move" | "resize"; x0: number; y0: number; day0: number; moved: boolean; o: Occurrence };
type Preview = { id: string; dayDelta: number; minDelta: number; mode: "move" | "resize" };
type Creating = { day: number; a: number; b: number };

const snap = (m: number) => Math.round(m / SNAP) * SNAP;

/** Timed occurrences on one day, clipped to it and laid out side by side where they overlap. */
function layout(items: Occurrence[], day: Date): Segment[] {
  const lo = startOfDay(day);
  const hi = addDays(lo, 1);
  const segs = items
    .filter((o) => !o.all_day)
    .map((o) => ({ o, s: spanOf(o) }))
    .filter(({ s }) => s.start < hi && (s.end > lo || (s.end.getTime() === s.start.getTime() && s.start >= lo)))
    .map(({ o, s }) => {
      const start = s.start < lo ? lo : s.start;
      const end = s.end > hi ? hi : s.end;
      const top = ((start.getTime() - lo.getTime()) / 60000) * PX_PER_MIN;
      const height = Math.max(((end.getTime() - start.getTime()) / 60000) * PX_PER_MIN, 18);
      return { o, top, height, col: 0, cols: 1, startsHere: s.start >= lo, endsHere: s.end <= hi };
    })
    .sort((a, b) => a.top - b.top || b.height - a.height);
  let cluster: Segment[] = [];
  let clusterEnd = -1;
  const finish = () => {
    const n = Math.max(1, ...cluster.map((s) => s.col + 1));
    cluster.forEach((s) => (s.cols = n));
  };
  for (const seg of segs) {
    if (seg.top >= clusterEnd && cluster.length) {
      finish();
      cluster = [];
    }
    const used = new Set(cluster.filter((s) => s.top + s.height > seg.top).map((s) => s.col));
    let col = 0;
    while (used.has(col)) col++;
    seg.col = col;
    cluster.push(seg);
    clusterEnd = Math.max(clusterEnd, seg.top + seg.height);
  }
  if (cluster.length) finish();
  return segs;
}

export function TimeGrid({ ctx, days, items, onDay, onMove, onCreate }: {
  ctx: Ctx;
  days: Date[];
  items: Occurrence[];
  onDay: (d: Date) => void;
  onMove: (o: Occurrence, start: Date, end: Date) => void;
  onCreate: (start: Date, end: Date, allDay: boolean) => void;
}) {
  const scroller = useRef<HTMLDivElement>(null);
  const cols = useRef<(HTMLDivElement | null)[]>([]);
  const drag = useRef<Drag | null>(null);
  const [preview, setPreviewState] = useState<Preview | null>(null);
  const [creating, setCreatingState] = useState<Creating | null>(null);
  const previewRef = useRef<Preview | null>(null);
  const creatingRef = useRef<Creating | null>(null);
  const setPreview = (p: Preview | null) => {
    previewRef.current = p;
    setPreviewState(p);
  };
  const setCreating = (c: Creating | null) => {
    creatingRef.current = c;
    setCreatingState(c);
  };
  const [now, setNow] = useState(new Date());
  const workStart = ctx.settings?.work_start ?? 8 * 60;

  useEffect(() => {
    if (scroller.current) scroller.current.scrollTop = Math.max(0, (workStart - 60) * PX_PER_MIN);
  }, [workStart]);

  useEffect(() => {
    const t = setInterval(() => setNow(new Date()), 60000);
    return () => clearInterval(t);
  }, []);

  const dayAt = (x: number) => {
    const i = cols.current.findIndex((el) => {
      const r = el?.getBoundingClientRect();
      return r && x >= r.left && x < r.right;
    });
    return i;
  };

  const minuteAt = (day: number, y: number) => {
    const r = cols.current[day]!.getBoundingClientRect();
    return Math.max(0, Math.min(24 * 60, snap((y - r.top) / PX_PER_MIN)));
  };

  const startDrag = (e: React.PointerEvent, o: Occurrence, mode: "move" | "resize", day: number) => {
    if (e.button !== 0) return;
    e.stopPropagation();
    (e.currentTarget as Element).setPointerCapture(e.pointerId);
    drag.current = { id: o.id, mode, x0: e.clientX, y0: e.clientY, day0: day, moved: false, o };
  };

  const moveDrag = (e: React.PointerEvent) => {
    const d = drag.current;
    if (!d) return;
    const minDelta = snap((e.clientY - d.y0) / PX_PER_MIN);
    const at = dayAt(e.clientX);
    const dayDelta = d.mode === "move" && at >= 0 ? at - d.day0 : 0;
    if (!d.moved && Math.abs(e.clientY - d.y0) < 4 && Math.abs(e.clientX - d.x0) < 4) return;
    if (!d.o.can_edit) return;
    d.moved = true;
    setPreview({ id: d.id, dayDelta, minDelta, mode: d.mode });
  };

  const endDrag = () => {
    const d = drag.current;
    drag.current = null;
    const p = previewRef.current;
    setPreview(null);
    if (!d) return;
    if (!d.moved || !p) return ctx.open(d.o);
    const s = spanOf(d.o);
    if (p.mode === "move") {
      if (!p.dayDelta && !p.minDelta) return;
      onMove(d.o, addMinutes(addDays(s.start, p.dayDelta), p.minDelta), addMinutes(addDays(s.end, p.dayDelta), p.minDelta));
    } else {
      const end = addMinutes(s.end, p.minDelta);
      if (!p.minDelta) return;
      onMove(d.o, s.start, end <= s.start ? addMinutes(s.start, SNAP) : end);
    }
  };

  const startCreate = (e: React.PointerEvent, day: number) => {
    if (e.button !== 0 || e.target !== e.currentTarget) return;
    (e.currentTarget as Element).setPointerCapture(e.pointerId);
    const m = minuteAt(day, e.clientY);
    setCreating({ day, a: m, b: m });
  };

  const endCreate = () => {
    const c = creatingRef.current;
    setCreating(null);
    if (!c) return;
    const lo = Math.min(c.a, c.b);
    const hi = Math.max(c.a, c.b);
    const start = addMinutes(startOfDay(days[c.day]), lo);
    const end = addMinutes(startOfDay(days[c.day]), hi - lo < SNAP ? lo + 60 : hi);
    onCreate(start, end, false);
  };

  const allDay = days.map((d) => {
    const lo = startOfDay(d);
    const hi = addDays(lo, 1);
    return items.filter((o) => o.all_day && spanOf(o).start < hi && spanOf(o).end > lo);
  });
  const today = new Date();

  return (
    <div className="timegrid" style={{ ["--days" as string]: days.length }}>
      <div className="tg-head">
        <div className="tg-gutter" />
        {days.map((d) => (
          <button key={ymd(d)} className={`tg-day ${sameDay(d, today) ? "today" : ""}`} onClick={() => onDay(d)}>
            <span className="label">{fmt.weekday(d)}</span>
            <span className="tg-date">{d.getDate()}</span>
          </button>
        ))}
      </div>
      <div className="tg-allday">
        <div className="tg-gutter label">All day</div>
        {days.map((d, i) => (
          <div key={ymd(d)} className="tg-allday-cell" onClick={() => onCreate(d, addDays(d, 1), true)}>
            {allDay[i].map((o) => (
              <Chip key={o.id} o={o} onOpen={ctx.open} />
            ))}
          </div>
        ))}
      </div>
      <div className="tg-scroll" ref={scroller}>
        <div className="tg-body" style={{ height: 24 * HOUR }}>
          <div className="tg-gutter tg-hours">
            {Array.from({ length: 24 }, (_, h) => (
              <span key={h} style={{ top: h * HOUR }}>
                {h ? new Date(2000, 0, 1, h).toLocaleTimeString([], { hour: "numeric" }) : ""}
              </span>
            ))}
          </div>
          {days.map((d, i) => (
            <div
              key={ymd(d)}
              ref={(el) => {
                cols.current[i] = el;
              }}
              className={`tg-col ${sameDay(d, today) ? "today" : ""}`}
              onPointerDown={(e) => startCreate(e, i)}
              onPointerMove={(e) => creatingRef.current && setCreating({ ...creatingRef.current, b: minuteAt(creatingRef.current.day, e.clientY) })}
              onPointerUp={endCreate}
            >
              {layout(items, d).map((seg) => {
                const p = preview && preview.id === seg.o.id ? preview : null;
                const dayShift = p?.mode === "move" ? p.dayDelta : 0;
                if (p && dayShift && !seg.startsHere) return null;
                const top = seg.top + (p?.mode === "move" ? p.minDelta * PX_PER_MIN : 0);
                const height = Math.max(18, seg.height + (p?.mode === "resize" ? p.minDelta * PX_PER_MIN : 0));
                const s = spanOf(seg.o);
                return (
                  <div
                    key={seg.o.id}
                    className={`tg-event c-${seg.o.color} ${p ? "dragging" : ""} ${seg.o.can_edit ? "editable" : ""} ${seg.o.source === "invite" && seg.o.my_status !== "accepted" ? "pending" : ""} ${height < 36 ? "short" : ""} ${taskClass(seg.o)}`}
                    style={{
                      top,
                      height,
                      left: `calc(${(seg.col / seg.cols) * 100}% + ${dayShift * 100}%)`,
                      width: `calc(${100 / seg.cols}% - 2px)`,
                    }}
                    onPointerDown={(e) => startDrag(e, seg.o, "move", i)}
                    onPointerMove={moveDrag}
                    onPointerUp={endDrag}
                    onPointerCancel={() => {
                      drag.current = null;
                      setPreview(null);
                    }}
                    role="button"
                    tabIndex={0}
                    onKeyDown={(e) => e.key === "Enter" && ctx.open(seg.o)}
                    title={`${seg.o.title}\n${fmt.time(s.start)} – ${fmt.time(s.end)}`}
                  >
                    <span className="tg-event-title">
                      {seg.o.title}
                      {seg.o.recurring && <Icon name="repeat" size={12} label="Repeats" />}
                      {seg.o.tasks && <TaskBits o={seg.o} />}
                    </span>
                    <span className="tg-event-time">
                      {fmt.time(s.start)} – {fmt.time(s.end)}
                      {seg.o.location ? ` · ${seg.o.location}` : ""}
                    </span>
                    {seg.o.can_edit && seg.endsHere && (
                      <span className="tg-resize" aria-hidden onPointerDown={(e) => startDrag(e, seg.o, "resize", i)} onPointerMove={moveDrag} onPointerUp={endDrag} />
                    )}
                  </div>
                );
              })}
              {creating && creating.day === i && (
                <div
                  className="tg-event creating"
                  style={{ top: Math.min(creating.a, creating.b) * PX_PER_MIN, height: Math.max(SNAP, Math.abs(creating.b - creating.a)) * PX_PER_MIN }}
                />
              )}
              {sameDay(d, now) && <div className="tg-now" style={{ top: minutesOf(now) * PX_PER_MIN }} aria-hidden />}
            </div>
          ))}
        </div>
      </div>
    </div>
  );
}
