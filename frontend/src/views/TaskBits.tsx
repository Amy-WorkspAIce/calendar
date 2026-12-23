import { Icon } from "@amy-workspaice/suite/icons";
import { appLink } from "@amy-workspaice/suite/people";
import type { SuiteTheme } from "@amy-workspaice/suite/theme";
import type { Occurrence } from "../api";

export function taskClass(o: Occurrence): string {
  const t = o.task;
  if (!t) return "";
  return ["from-tasks", t.done ? "task-done" : "", t.overdue && !t.done ? "task-overdue" : ""].filter(Boolean).join(" ");
}

export function TaskBits({ o, size = 12 }: { o: Occurrence; size?: number }) {
  const t = o.task;
  if (!t) return o.tasks ? <Icon name="task" size={size} label="From Tasks" /> : null;
  return (
    <span className="task-bits">
      {t.done ? (
        <Icon name="check" size={size} label="Done" />
      ) : t.milestone ? (
        <Icon name="diamond" size={size} label="Milestone" />
      ) : t.kind === "block" ? (
        <Icon name="timer" size={size} label="Time block" />
      ) : (
        <Icon name="task" size={size} label="Task" />
      )}
      {t.overdue && !t.done && <span className="task-flag">overdue</span>}
      {t.blocked && !t.done && <Icon name="block" size={size} label="Blocked" />}
      {t.progress && !t.done && (
        <span className="task-progress" title={`${t.progress.done} of ${t.progress.total} subtasks done`}>
          {t.progress.done}/{t.progress.total}
        </span>
      )}
    </span>
  );
}

export function taskLink(suite: SuiteTheme | null, o: Occurrence): string | null {
  return o.task ? appLink(suite, "tasks", o.task.path) : null;
}

export function taskSummary(o: Occurrence): string {
  const t = o.task;
  if (!t) return "";
  const bits = [
    t.key,
    t.kind === "block" ? "time block" : t.milestone ? "milestone" : t.starts_only ? "starts" : "",
    t.done ? "done" : t.status.replace(/_/g, " "),
    t.overdue && !t.done ? "overdue" : "",
    t.blocked && !t.done ? "blocked" : "",
    t.progress ? `${t.progress.done} of ${t.progress.total} subtasks done` : "",
    t.why === "watching" ? "you watch it" : t.why === "projects" ? "in your project" : "",
  ];
  return bits.filter(Boolean).join(" · ");
}
