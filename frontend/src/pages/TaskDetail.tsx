import { Link, useParams } from "react-router-dom";
import { useCancelTaskAction, useChangePriorityAction, useTaskDetail } from "../api/hooks";
import {
  Empty,
  Loading,
  Notice,
  Panel,
  ProgressBar,
  SectionLabel,
  StatusBadge,
  Tile,
  duration,
  num,
  when,
} from "../components/ui";

export function TaskDetail() {
  const { id } = useParams();
  const { data, isLoading, error } = useTaskDetail(id);
  const cancel = useCancelTaskAction();
  const reprioritise = useChangePriorityAction();

  if (isLoading) return <Loading text="чтение задачи из PostgreSQL…" />;
  if (error) return <Notice kind="error">Задача не найдена или API недоступен.</Notice>;
  if (!data?.task) return <Empty text="Задача не найдена." />;

  const task = data.task;
  const result = task.result ?? {};
  const value = typeof result.value === "number" ? result.value : null;
  const isActive = task.status === "queued" || task.status === "running" || task.status === "cancelling";

  return (
    <>
      <SectionLabel index="02.2">Карточка задачи</SectionLabel>

      <div className="panel panel--ink">
        <div className="panel__head">
          <div>
            <div className="panel__title">{task.title}</div>
            <p className="panel__note mono">{task.id}</p>
          </div>
          <div className="panel__actions">
            <StatusBadge status={task.status} />
            <button
              className="btn btn--danger"
              type="button"
              disabled={!isActive}
              onClick={() => cancel.mutate({ taskId: task.id })}
            >
              отменить
            </button>
          </div>
        </div>

        {value !== null ? (
          <div className="result">
            <div className="result__value">
              {value.toLocaleString("ru-RU", { maximumFractionDigits: 6 })}
            </div>
            <div className="result__meta">
              <span>
                {String(result.hits ?? result.metric ?? "—")} попаданий / {String(result.points ?? result.weight ?? "—")} точек
              </span>
              {typeof result.abs_error === "number" ? (
                <span>ошибка от π: {result.abs_error.toExponential(2)}</span>
              ) : null}
              <span>частей собрано: {String(result.parts ?? task.part_count)}</span>
            </div>
          </div>
        ) : task.status === "canceled" && result.partial ? (
          <div className="result">
            <div className="result__value" style={{ fontSize: "clamp(24px,4vw,40px)" }}>
              частичный результат
            </div>
            <div className="result__meta">
              <span>
                {String(result.parts_done)}/{String(result.parts_total)} частей
              </span>
              <span>
                metric {String(result.metric)} · weight {String(result.weight)}
              </span>
              <span>в results не записано — задача отменена</span>
            </div>
          </div>
        ) : (
          <div className="result__meta">
            <span>результат ещё не собран</span>
            <span>
              частей готово: {task.parts.filter((part) => part.status === "done").length} / {task.part_count}
            </span>
          </div>
        )}
      </div>

      <div className="band">
        <Tile label="Приоритет" value={task.priority} hint="−10…10" />
        <Tile label="CPU-слоты" value={task.cpu_slots} hint={`лимит попыток ${task.attempt_limit}`} />
        <Tile label="Части" value={task.part_count} hint={`по ${num(task.chunk_points ?? 0)} точек`} />
        <Tile label="Seed" value={String(task.split_seed ?? "—")} hint="детерминированное разбиение" />
        <Tile label="Ожидание" value={duration(task.created_at, task.started_at)} hint={`создана ${when(task.created_at)}`} />
        <Tile label="Выполнение" value={duration(task.started_at, task.finished_at)} hint={task.finished_at ? `завершена ${when(task.finished_at)}` : "не завершена"} />
      </div>

      {task.error ? <Notice kind="error">{task.error}</Notice> : null}

      <SectionLabel index="02.2.1">Параметры и части</SectionLabel>
      <div className="grid-2">
        <Panel title="Параметры" note="payload хранится в JSONB, разбиение — в task_parts.">
          <dl className="kv">
            <div>
              <dt>Вид задачи</dt>
              <dd>{task.kind}</dd>
            </div>
            <div>
              <dt>Попыток всего</dt>
              <dd>{task.attempts.length}</dd>
            </div>
            <div>
              <dt>Готово частей</dt>
              <dd>
                {task.parts.filter((part) => part.status === "done").length} / {task.part_count}
              </dd>
            </div>
            <div>
              <dt>Отмена запрошена</dt>
              <dd>{task.cancel_requested_at ? when(task.cancel_requested_at) : "нет"}</dd>
            </div>
          </dl>
          <pre className="code" style={{ marginTop: 14 }}>
            {JSON.stringify(task.payload, null, 2)}
          </pre>
          <div className="row" style={{ marginTop: 12 }}>
            <span className="label">приоритет</span>
            <button className="btn btn--sm" type="button" disabled={task.priority >= 10} onClick={() => reprioritise.mutate({ data: { priority: task.priority + 1 }, taskId: task.id })}>
              +1
            </button>
            <button className="btn btn--sm" type="button" disabled={task.priority <= -10} onClick={() => reprioritise.mutate({ data: { priority: task.priority - 1 }, taskId: task.id })}>
              −1
            </button>
          </div>
        </Panel>

        <Panel title="Части задачи" note="Каждая часть имеет свой seed — итог пересчитывается суммой, а не накапливается.">
          <div className="parts">
            {task.parts.map((part) => (
              <div className="part" key={part.id}>
                <div className="part__idx">
                  <span>#{part.idx}</span>
                  <StatusBadge status={part.status} />
                </div>
                <div className="part__metric">{part.metric !== null ? num(part.metric) : "—"}</div>
                <div className="part__worker">
                  {part.worker_id ?? "не назначен"} · {num(part.points)} т.
                </div>
                <div className="part__worker">
                  seed {part.seed}
                  {part.retries > 0 ? ` · повторов ${part.retries}` : ""}
                </div>
              </div>
            ))}
          </div>
          <div style={{ marginTop: 14 }}>
            <ProgressBar
              done={task.parts.filter((part) => part.status === "done").length}
              total={task.part_count}
            />
          </div>
        </Panel>
      </div>

      <SectionLabel index="02.2.2">История попыток</SectionLabel>
      <Panel title="Попытки" note="Каждая попытка сохраняется со своим исходом: succeeded, failed, lost, stale, canceled.">
        {!task.attempts.length ? (
          <Empty text="Попыток ещё не было." />
        ) : (
          <ul className="timeline">
            {task.attempts.map((attempt) => (
              <li key={attempt.id}>
                <div>
                  <StatusBadge status={attempt.state} />{" "}
                  <span className="mono">
                    попытка {attempt.attempt_no}/{task.attempt_limit} · часть #{attempt.part_idx ?? "?"} ·{" "}
                    {attempt.worker_id ?? "—"}
                  </span>
                </div>
                <div className="mono">
                  {when(attempt.started_at)} → {attempt.finished_at ? when(attempt.finished_at) : "…"}
                  {attempt.duration_ms !== null ? ` · ${num(attempt.duration_ms)} мс` : ""}
                </div>
                {attempt.error ? <div className="hint">{attempt.error}</div> : null}
              </li>
            ))}
          </ul>
        )}
      </Panel>

      <p className="hint">
        <Link to="/tasks">← к списку задач</Link>
      </p>
    </>
  );
}
