import type { ReactNode } from "react";
import type { AttemptState, PartStatus, TaskStatus } from "../api/types";

/* ------------------------------------------------------------------ формат */
export const nf = new Intl.NumberFormat("ru-RU");

export function num(value: number | null | undefined, digits = 0): string {
  if (value === null || value === undefined || Number.isNaN(value)) return "—";
  return value.toLocaleString("ru-RU", {
    minimumFractionDigits: digits,
    maximumFractionDigits: digits,
  });
}

export function secs(value: number | null | undefined): string {
  if (value === null || value === undefined) return "—";
  if (value < 1) return `${num(value * 1000)} мс`;
  if (value < 60) return `${num(value, 2)} с`;
  return `${num(value / 60, 1)} мин`;
}

export function when(iso: string | null | undefined): string {
  if (!iso) return "—";
  const date = new Date(iso);
  return date.toLocaleTimeString("ru-RU", { hour: "2-digit", minute: "2-digit", second: "2-digit" });
}

export function duration(from: string | null | undefined, to: string | null | undefined): string {
  if (!from || !to) return "—";
  return secs((new Date(to).getTime() - new Date(from).getTime()) / 1000);
}

/* ------------------------------------------------------------------ секции */
export function SectionLabel({ children }: { children: ReactNode }) {
  return <h2 className="section-label">{children}</h2>;
}

export function Panel({
  title,
  note,
  actions,
  children,
  tone = "paper",
}: {
  title: string;
  note?: string;
  actions?: ReactNode;
  children: ReactNode;
  tone?: "paper" | "ink";
}) {
  return (
    <section className={`panel panel--${tone}`}>
      <header className="panel__head">
        <div>
          <h2 className="panel__title">{title}</h2>
          {note ? <p className="panel__note">{note}</p> : null}
        </div>
        {actions ? <div className="panel__actions">{actions}</div> : null}
      </header>
      {children}
    </section>
  );
}

/* ------------------------------------------------------------------ бейджи */
export const STATUS_LABEL: Record<string, string> = {
  idle: "свободен",
  busy: "занят",
  starting: "запускается",
  stopped: "остановлен",
  offline: "нет связи",
  queued: "в очереди",
  running: "выполняется",
  cancelling: "отменяется",
  completed: "готово",
  failed: "ошибка",
  canceled: "отменено",
  done: "готово",
  lost: "потеряна",
  stale: "устарела",
  succeeded: "успех",
};

export function StatusBadge({ status }: { status: TaskStatus | PartStatus | AttemptState | string }) {
  return <span className={`badge badge--${status}`}>{STATUS_LABEL[status] ?? status}</span>;
}

/* ------------------------------------------------------------------- панели */
export function Tile({
  label,
  value,
  unit,
  hint,
}: {
  label: string;
  value: ReactNode;
  unit?: string;
  hint?: string;
}) {
  return (
    <div className="tile">
      <div className="tile__label">{label}</div>
      <div className="tile__value">
        {value}
        {unit ? <span className="tile__unit">{unit}</span> : null}
      </div>
      {hint ? <div className="tile__hint">{hint}</div> : null}
    </div>
  );
}

export function SlotBar({ used, total }: { used: number; total: number }) {
  const capacity = Math.max(total, 1);
  const size = Math.min(capacity, 32);
  const cells = Array.from({ length: size }, (_, i) => i < Math.round(used * size / capacity));
  return (
    <div className="slots" title={`занято ${used} из ${total} слотов`}>
      {cells.map((filled, i) => (
        <span key={i} className={`slots__cell${filled ? " slots__cell--on" : ""}`} />
      ))}
      <span className="slots__text">
        {used}/{total}
      </span>
    </div>
  );
}

export function ProgressBar({ done, total }: { done: number; total: number }) {
  const pct = total > 0 ? Math.round((done / total) * 100) : 0;
  return (
    <div className="progress">
      <div className="progress__fill" style={{ width: `${pct}%` }} />
      <span className="progress__text">
        {done}/{total}
      </span>
    </div>
  );
}

/* ------------------------------------------------------------------ состояния */
export function Notice({ kind, children }: { kind: "error" | "info"; children: ReactNode }) {
  return <div className={`notice notice--${kind}`}>{children}</div>;
}

export function Loading({ text = "загрузка…" }: { text?: string }) {
  return (
    <div className="loading" role="status">
      <span className="loading__dot" />
      {text}
    </div>
  );
}

export function Empty({ text }: { text: string }) {
  return <p className="empty">{text}</p>;
}
