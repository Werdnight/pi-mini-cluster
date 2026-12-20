import { useState, type FormEvent } from "react";
import { useNavigate } from "react-router-dom";
import { useClusterMetrics, useCreateTaskAction, useHandlerCatalogue } from "../api/hooks";
import { isOnline, type HandlerInfo } from "../api/types";
import { Empty, Loading, Notice, Panel, num } from "../components/ui";

function detailOf(error: unknown) {
  const detail = (error as { response?: { data?: { detail?: unknown } } })?.response?.data?.detail;
  if (typeof detail === "string") return detail;
  if (Array.isArray(detail)) return detail.map(item => item.msg).join("; ");
  return "Не удалось подтвердить создание. Проверьте очередь перед повторной отправкой.";
}

export function NewTask() {
  const { data, isLoading, error } = useHandlerCatalogue();
  const [kind, setKind] = useState("monte_carlo.pi");
  const handler = data?.find(item => item.kind === kind) ?? data?.[0];
  const create = useCreateTaskAction();
  return <>
    <h1>Новая задача</h1>
    {isLoading ? <Loading /> : error ? <Notice kind="error">Не удалось загрузить каталог задач.</Notice> : !handler ? <Empty text="Нет доступных видов задач." /> : <>
      <div className="choices">{data?.map(item => (
        <button key={item.kind} disabled={create.isPending} aria-pressed={handler.kind === item.kind}
          onClick={() => setKind(item.kind)}>{item.title}</button>
      ))}</div>
      <TaskForm key={handler.kind} handler={handler} create={create} />
    </>}
  </>;
}

function TaskForm({ handler, create }: { handler: HandlerInfo; create: ReturnType<typeof useCreateTaskAction> }) {
  const navigate = useNavigate();
  const metrics = useClusterMetrics();
  const properties = Object.entries(handler.schema.properties ?? {});
  const [values, setValues] = useState<Record<string, string>>(() =>
    Object.fromEntries(properties.map(([key, prop]) => [key, String(prop.default ?? "")])));
  const [title, setTitle] = useState("");
  const [priority, setPriority] = useState("0");
  const [slots, setSlots] = useState("1");
  const [chunk, setChunk] = useState("");
  const [attempts, setAttempts] = useState("");
  const [error, setError] = useState("");
  const range = handler.kind === "arithmetic.sum_squares";
  const volume = range
    ? values.start && values.end ? Number(values.end) - Number(values.start) + 1 : 0
    : Number(values.points);
  const invalidRange = range && Boolean(values.start && values.end) && volume <= 0;
  const size = Number(chunk);
  const parts = volume > 0 && Number.isInteger(size) && size >= 1000 && size <= 50_000_000
    ? Math.ceil(volume / size) : null;
  const online = metrics.data?.workers.filter(isOnline);
  const suitable = online?.filter(w => w.cpu_slots >= Number(slots));

  function submit(event: FormEvent) {
    event.preventDefault();
    if (invalidRange || create.isPending) return;
    setError("");
    create.mutate({ data: {
      kind: handler.kind, title: title.trim(), priority: Number(priority), cpu_slots: Number(slots),
      payload: Object.fromEntries(properties.map(([key]) => [key, Number(values[key])])),
      ...(chunk && {chunk_points: Number(chunk)}),
      ...(attempts && {attempt_limit: Number(attempts)}),
    }}, {
      onSuccess: response => {
        const { task } = response as unknown as {task: {id: string}};
        navigate(task?.id ? `/tasks/${task.id}` : "/tasks");
      },
      onError: reason => setError(detailOf(reason)),
    });
  }

  return <form className="composer" onSubmit={submit}>
    <fieldset disabled={create.isPending}>
      <Panel title="Параметры расчёта" note={handler.description}>
        <label className="field">Название задачи
          <input className="input" maxLength={200} placeholder={handler.title} value={title} onChange={e => setTitle(e.target.value)} />
        </label>
        <div className="form-grid">{properties.map(([key, prop]) => (
          <label key={key} className="field">{prop.description ?? key}
            <input className="input" type="number" required min={prop.minimum} max={Math.min(prop.maximum ?? Infinity, Number.MAX_SAFE_INTEGER)}
              value={values[key]} onChange={e => setValues({...values, [key]: e.target.value})} />
          </label>
        ))}</div>
        {invalidRange && <Notice kind="error">Конец диапазона должен быть не меньше начала.</Notice>}
      </Panel>
      <Panel title="Ресурсы и очередь">
        <div className="form-grid">
          <label className="field">Приоритет
            <input className="input" type="number" required min={-10} max={10} value={priority} onChange={e => setPriority(e.target.value)} />
            <span className="hint">От −10 до 10. Больше — раньше.</span>
          </label>
          <label className="field">CPU-слоты на часть
            <input className="input" type="number" required min={1} max={64} value={slots} onChange={e => setSlots(e.target.value)} />
            <span className="hint">От 1 до 64 на одном воркере</span>
          </label>
          <label className="field">Размер части
            <input className="input" type="number" min={1000} max={50000000} placeholder="Автоматически" value={chunk} onChange={e => setChunk(e.target.value)} />
            <span className="hint">От 1 000 до 50 000 000 {range ? "чисел" : "точек"}</span>
          </label>
          <label className="field">Лимит попыток
            <input className="input" type="number" min={1} max={20} placeholder="По умолчанию" value={attempts} onChange={e => setAttempts(e.target.value)} />
            <span className="hint">От 1 до 20 на каждую часть</span>
          </label>
        </div>
      </Panel>
    </fieldset>
    <Panel title="Проверка перед запуском">
      <strong>{title.trim() || handler.title}</strong>
      <dl className="readings">
        <dt>{range ? "Чисел" : "Точек"}</dt><dd>{volume > 0 ? num(volume) : "—"}</dd>
        <dt>Частей</dt><dd>{chunk ? num(parts) : "Авто"}</dd>
        <dt>Приоритет</dt><dd>{priority || "—"}</dd>
        <dt>Слотов на часть</dt><dd>{slots || "—"}</dd>
      </dl>
      {metrics.error ? <Notice kind="info">Загрузка воркеров неизвестна.</Notice> : !suitable ? <Loading /> : !suitable.length ?
        <Notice kind="info">Нет воркера нужной ёмкости. Задача будет ждать в очереди.</Notice> :
        <p>Подходящих воркеров: {suitable.length}. Со свободными слотами: {suitable.filter(w => w.cpu_slots - w.used_slots >= Number(slots)).length}.</p>}
      {error && <Notice kind="error">{error}</Notice>}
      <button className="btn btn--solid" type="submit" disabled={create.isPending || invalidRange}>{create.isPending ? "Создание…" : "Поставить в очередь"}</button>
    </Panel>
  </form>;
}
