/** Dates in the browser's own time zone, which is where the calendar is drawn. */

export const DAY_MS = 86400000;
export const browserZone = () => Intl.DateTimeFormat().resolvedOptions().timeZone || "UTC";

const pad = (n: number) => String(n).padStart(2, "0");

export const ymd = (d: Date) => `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}`;
export const hm = (d: Date) => `${pad(d.getHours())}:${pad(d.getMinutes())}`;
export const local = (d: Date) => `${ymd(d)}T${hm(d)}`;

export function fromYmd(text: string): Date {
  const [y, m, d] = text.slice(0, 10).split("-").map(Number);
  return new Date(y, m - 1, d);
}

export function startOfDay(d: Date): Date {
  return new Date(d.getFullYear(), d.getMonth(), d.getDate());
}

export function addDays(d: Date, n: number): Date {
  return new Date(d.getFullYear(), d.getMonth(), d.getDate() + n, d.getHours(), d.getMinutes());
}

export function addMinutes(d: Date, n: number): Date {
  return new Date(d.getTime() + n * 60000);
}

export function startOfWeek(d: Date, weekStart: number): Date {
  const day = startOfDay(d);
  return addDays(day, -((day.getDay() - weekStart + 7) % 7));
}

export function startOfMonth(d: Date): Date {
  return new Date(d.getFullYear(), d.getMonth(), 1);
}

export function sameDay(a: Date, b: Date): boolean {
  return a.getFullYear() === b.getFullYear() && a.getMonth() === b.getMonth() && a.getDate() === b.getDate();
}

/** Minutes since local midnight. */
export const minutesOf = (d: Date) => d.getHours() * 60 + d.getMinutes();

/** Wall-clock "YYYY-MM-DDTHH:MM" of a moment in another time zone. */
export function wallIn(moment: Date, zone: string): string {
  const parts = Object.fromEntries(
    new Intl.DateTimeFormat("en-CA", {
      timeZone: zone, year: "numeric", month: "2-digit", day: "2-digit", hour: "2-digit", minute: "2-digit", hourCycle: "h23",
    })
      .formatToParts(moment)
      .map((p) => [p.type, p.value]),
  );
  return `${parts.year}-${parts.month}-${parts.day}T${parts.hour}:${parts.minute}`;
}

/** The moment a wall-clock time in a zone names (searching the zone's offset). */
export function momentOf(wall: string, zone: string): Date {
  const [d, t = "00:00"] = wall.split("T");
  const [y, mo, da] = d.split("-").map(Number);
  const [h, mi] = t.split(":").map(Number);
  const guess = Date.UTC(y, mo - 1, da, h, mi);
  let moment = new Date(guess);
  for (let i = 0; i < 2; i++) {
    const seen = wallIn(moment, zone);
    const [sd, st] = seen.split("T");
    const [sy, smo, sda] = sd.split("-").map(Number);
    const [sh, smi] = st.split(":").map(Number);
    moment = new Date(moment.getTime() + (guess - Date.UTC(sy, smo - 1, sda, sh, smi)));
  }
  return moment;
}

export type Span = { start: Date; end: Date };

/** When an occurrence starts and ends here (all-day ones from local midnight). */
export function spanOf(o: { all_day: boolean; start: string; end: string }): Span {
  if (o.all_day) return { start: fromYmd(o.start), end: fromYmd(o.end) };
  return { start: new Date(o.start), end: new Date(o.end) };
}

export const fmt = {
  time: (d: Date) => d.toLocaleTimeString([], { hour: "numeric", minute: "2-digit" }),
  day: (d: Date) => d.toLocaleDateString([], { weekday: "short", day: "numeric" }),
  long: (d: Date) => d.toLocaleDateString([], { weekday: "long", month: "long", day: "numeric", year: "numeric" }),
  month: (d: Date) => d.toLocaleDateString([], { month: "long", year: "numeric" }),
  short: (d: Date) => d.toLocaleDateString([], { month: "short", day: "numeric" }),
  weekday: (d: Date) => d.toLocaleDateString([], { weekday: "short" }),
};

export function when(ts: number): string {
  const d = new Date(ts * 1000);
  const days = Math.floor((Date.now() - d.getTime()) / DAY_MS);
  if (days < 1) return d.toLocaleTimeString([], { hour: "numeric", minute: "2-digit" });
  if (days < 7) return d.toLocaleDateString([], { weekday: "short" });
  return d.toLocaleDateString();
}

export function reminderText(m: number): string {
  if (m === 0) return "At the start";
  if (m % 1440 === 0) return `${m / 1440} day${m === 1440 ? "" : "s"} before`;
  if (m % 60 === 0) return `${m / 60} hour${m === 60 ? "" : "s"} before`;
  return `${m} minutes before`;
}
