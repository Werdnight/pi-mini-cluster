import { useEffect, useState } from "react";
import type { FormEvent } from "react";
import { Link } from "react-router-dom";
import {
  useCancelTaskAction,
  useChangePriorityAction,
  useCreateTaskAction,
  useHandlerCatalogue,
  useTaskList,
} from "../api/hooks";
import type { CreateTaskIn } from "../api/hooks";
import type { TaskStatus } from "../api/types";
import {
  Empty,
  Loading,
  Notice,
  Panel,
  ProgressBar,
  SectionLabel,
  StatusBadge,
  num,
  when,
} from "../components/ui";

const STATUSES: Array<TaskStatus | ""> = [
  "",
  "queued",
  "running",
  "cancelling",
  "completed",
  "failed",
  "canceled",
];

function detailOf(error: unknown): string {
  const err = error as { response?: { data?: { detail?: unknown } }; message?: string };
  const detail = err?.response?.data?.detail;
  if (typeof detail === "string") return detail;
  if (Array.isArray(detail)) {
    return detail
      .map((item: { loc?: string[]; msg?: string }) => `${(item.loc ?? []).join(".")}: ${item.msg ?? ""}`)
      .join("; ");
  }
  return err?.message ?? "неизвестная ошибка";
}

export function Tasks() {
  const { data: handlers, isLoading: loadingHandlers } = useHandlerCatalogue();
  const [kind, setKind] = useState("monte_carlo.pi");
  const [values, setValues] = useState<Record<string, string>>({});
  const [priority, setPriority] = useState(0);
  const [cpuSlots, setCpuSlots] = useState(1);
  const [chunk, setChunk] = useState("");
  const [formError, setFormError] = useState<string | null>(null);

  const [statusFilter, setStatusFilter] = useState<TaskStatus | "">("");
  const [kindFilter, setKindFilter] = useState("");

  const handler = handlers?.find((item) => item.kind === kind) ?? handlers?.[0];

  useEffect(() => {
    if (!handler?.schema.properties) return;
    const initial: Record<string, string> = {};
    for (const [key, prop] of Object.entries(handler.schema.properties)) {
      initial[key] = prop.default !== undefined ? String(prop.default) : "";
    }
    setValues(initial);
  }, [handler?.kind, handler?.schema.properties]);

  const create = useCreateTaskAction({ onSuccess: () => setFormError(null) });
  const cancel = useCancelTaskAction();
  const reprioritise = useChangePriorityAction();

  const list = useTaskList({
    ...(statusFilter ? { status: statusFilter } : {}),
    ...(kindFilter ? { kind: kindFilter } : {}),
    limit: 100,
  });

  function submit(event: FormEvent) {
    event.preventDefault();
    if (!handler) return;
    const payload: Record<string, number> = {};
    for (const [key, raw] of Object.entries(values)) {
      payload[key] = Number(raw);
    }
    const body: CreateTaskIn = {
      kind: handler.kind,
      payload,
      priority,
      cpu_slots: cpuSlots,
      ...(chunk ? { chunk_points: Number(chunk) } : {}),
    };
    create.mutate(
      { data: body },
      {
        onError: (error) => setFormError(detailOf(error)),
      },
    );
  }

  return (
    <>
      <SectionLabel index="02">Параметры задачи</SectionLabel>

      <Panel
        title="Поставить задачу в очередь"
        note="Параметры проверяются pydantic на стороне приложения; разбиение на части и seed'ы считает диспетчер."
      >
        {formError ? <Notice kind="error">{formError}</Notice> : null}
        {loadingHandlers ? <Loading text="каталог обработчиков…" /> : null}

        <form onSubmit={submit}>
          <div className="form-grid">
            <label className="field">
              <span className="label">Вид задачи</span>
              <select className="select" value={handler?.kind ?? kind} onChange={(event) => setKind(event.target.value)}>
                {(handlers ?? []).map((item) => (
                  <option key={item.kind} value={item.kind}>
                    {item.title}
                  </option>
                ))}
              </select>
              <span className="hint mono">{handler?.kind ?? "—"}</span>
            </label>

            {Object.entries(handler?.schema.properties ?? {}).map(([key, prop]) => (
              <label className="field" key={key}>
                <span className="label">{prop.description ?? key}</span>
                <input
                  className="input mono"
                  type="number"
                  required
                  step={1}
                  min={prop.minimum}
                  max={prop.maximum}
                  value={values[key] ?? ""}
                  onChange={(event) => setValues((prev) => ({ ...prev, [key]: event.target.value }))}
                />
                <span className="hint mono">
                  {key}
                  {prop.minimum !== undefined ? ` ≥ ${prop.minimum}` : ""}
                  {prop.maximum !== undefined ? ` ≤ ${prop.maximum}` : ""}
                </span>
              </label>
            ))}

            <label className="field">
              <span className="label">Приоритет</span>
              <input
                className="input mono"
                type="number"
                min={-10}
                max={10}
                value={priority}
                onChange={(event) => setPriority(Number(event.target.value))}
              />
              <span className="hint">−10…10, больше — раньше</span>
            </label>

            <label className="field">
              <span className="label">CPU-слоты</span>
              <input
                className="input mono"
                type="number"
                min={1}
                max={64}
                value={cpuSlots}
                onChange={(event) => setCpuSlots(Number(event.target.value))}
              />
              <span className="hint">диспетчер не даст превысить ёмкость</span>
            </label>

            <label className="field">
              <span className="label">Размер части, точек</span>
              <input
                className="input mono"
                type="number"
                min={1000}
                placeholder="по умолчанию из .env"
                value={chunk}
                onChange={(event) => setChunk(event.target.value)}
              />
              <span className="hint">пусто = DEFAULT_CHUNK_POINTS</span>
            </label>
          </div>

          <div className="row" style={{ marginTop: 16 }}>
            <button className="btn btn--solid" type="submit" disabled={create.isPending}>
              {create.isPending ? "создание…" : "Поставить в очередь"}
            </button>
            <span className="hint">
              {handler ? handler.description : ""}
            </span>
          </div>
        </form>
      </Panel>

      <SectionLabel index="02.1">Очередь</SectionLabel>
      <Panel
        title="Задачи"
        note="Сортировка приоритета учитывает старение: 1 балл приоритета добавляется за PRIORITY_AGING_SECONDS ожидания — низкоприоритетные задачи не голодают вечно."
        actions={
          <div className="row">
            <select className="select" style={{ width: 170 }} value={statusFilter} onChange={(event) => setStatusFilter(event.target.value as TaskStatus | "")}>
              {STATUSES.map((status) => (
                <option key={status || "all"} value={status}>
                  {status || "все состояния"}
                </option>
              ))}
            </select>
            <select className="select" style={{ width: 230 }} value={kindFilter} onChange={(event) => setKindFilter(event.target.value)}>
              <option value="">все виды задач</option>
              {(handlers ?? []).map((item) => (
                <option key={item.kind} value={item.kind}>
                  {item.kind}
                </option>
              ))}
            </select>
          </div>
        }
      >
        {list.isLoading ? <Loading /> : null}
        {list.error ? <Notice kind="error">Не удалось загрузить список задач.</Notice> : null}
        {!list.isLoading && !list.data?.items?.length ? <Empty text="По фильтру ничего не найдено." /> : null}

        {list.data?.items?.length ? (
          <table className="table">
            <thead>
              <tr>
                <th>Состояние</th>
                <th>Задача</th>
                <th className="num">Приор.</th>
                <th className="num">Слоты</th>
                <th>Части</th>
                <th className="num">Создана</th>
                <th />
              </tr>
            </thead>
            <tbody>
              {list.data.items.map((task) => (
                <tr key={task.id}>
                  <td>
                    <StatusBadge status={task.status} />
                  </td>
                  <td>
                    <Link to={`/tasks/${task.id}`}>{task.title}</Link>
                    <div className="hint mono">{task.kind}</div>
                  </td>
                  <td className="num">{task.priority}</td>
                  <td className="num">{task.cpu_slots}</td>
                  <td>
                    <ProgressBar done={task.parts_done} total={task.parts_total} />
                  </td>
                  <td className="num">{when(task.created_at)}</td>
                  <td style={{ whiteSpace: "nowrap", textAlign: "right" }}>
                    <button
                      className="btn btn--sm"
                      type="button"
                      title="поднять приоритет"
                      disabled={task.priority >= 10}
                      onClick={() => reprioritise.mutate({ data: { priority: task.priority + 1 }, taskId: task.id })}
                    >
                      +
                    </button>{" "}
                    <button
                      className="btn btn--sm"
                      type="button"
                      title="понизить приоритет"
                      disabled={task.priority <= -10}
                      onClick={() => reprioritise.mutate({ data: { priority: task.priority - 1 }, taskId: task.id })}
                    >
                      −
                    </button>{" "}
                    <button
                      className="btn btn--sm btn--danger"
                      type="button"
                      disabled={task.status === "completed" || task.status === "failed" || task.status === "canceled"}
                      onClick={() => cancel.mutate({ taskId: task.id })}
                    >
                      отменить
                    </button>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        ) : null}

        <p className="hint" style={{ marginTop: 10 }}>
          Показано {num(list.data?.count ?? 0)} из 100 последних.
        </p>
      </Panel>
    </>
  );
}
