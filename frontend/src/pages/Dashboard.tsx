import { useState } from "react";
import { Link } from "react-router-dom";
import { useClusterMetrics, useStatusCounts, useTaskList } from "../api/hooks";
import { isOnline, type Metrics } from "../api/types";
import { Empty, Loading, Notice, Panel, ProgressBar, SlotBar, StatusBadge, Tile, num, secs, when } from "../components/ui";

function Distribution() {
  const { data, error } = useStatusCounts();
  const [parts, setParts] = useState(false);
  const field = parts ? "parts" : "tasks";
  const rows = data?.items ?? [];
  const total = rows.reduce((sum, row) => sum + row[field], 0);
  return (
    <Panel title="Состояния задач" note={parts ? "Части сгруппированы по статусу родительской задачи" : "Все задачи за всё время"}
      actions={<div className="switch">
        <button aria-pressed={!parts} onClick={() => setParts(false)}>Задачи</button>
        <button aria-pressed={parts} onClick={() => setParts(true)}>Части</button>
      </div>}>
      {error ? <Notice kind="error">Не удалось обновить распределение.</Notice> : !data ? <Loading /> : !total ? <Empty text="Задач пока нет." /> : (
        <>
          <div className="stack" aria-hidden="true">{rows.map(row => <span key={row.status} className={row.status} style={{width: `${100 * row[field] / total}%`}} />)}</div>
          {rows.map(row => <Link className="distribution" key={row.status} to={`/tasks?status=${row.status}`}>
            <StatusBadge status={row.status} /><strong>{num(row[field])}</strong><span>{num(100 * row[field] / total, 1)} %</span>
          </Link>)}
          <div className="distribution">Всего<strong>{num(total)}</strong><span>100 %</span></div>
        </>
      )}
    </Panel>
  );
}

function Overview({ metrics }: { metrics: Metrics }) {
  const { queue, workers, performance, timing } = metrics;
  const online = workers.filter(isOnline);
  const capacity = online.reduce((sum, worker) => sum + worker.cpu_slots, 0);
  const used = online.reduce((sum, worker) => sum + worker.used_slots, 0);
  return <>
    {!online.length && <Notice kind="error">Нет доступных воркеров. Новые задачи будут ждать в очереди.</Notice>}
    <div className="band">
      <Tile label="В очереди" value={num(queue.queued_tasks)} hint={`Частей в ожидании: ${num(queue.queued_parts)}`} />
      <Tile label="Активные задачи" value={num(queue.active_tasks)} hint={`Частей в работе: ${num(queue.running_parts)}`} />
      <Tile label="Занято CPU-слотов" value={capacity ? `${used}/${capacity}` : "—"} hint={`Воркеры в сети: ${online.length} из ${workers.length}`} />
      <Tile label="Доля ошибок" value={num(performance.error_percent, 2)} unit={performance.error_percent == null ? undefined : "%"} hint={`Ошибки: ${num(performance.failed)} из ${num(performance.total)}`} />
    </div>
    <div className="grid-2">
      <Distribution />
      <Panel title="Время и надёжность" note="Время для задач с отметками старта и завершения">
        <table className="table"><thead><tr><th>Этап</th><th className="num">Среднее</th><th className="num">Медиана</th></tr></thead>
          <tbody><tr><td>Ожидание</td><td className="num">{secs(timing.avg_wait_s)}</td><td className="num">{secs(timing.p50_wait_s)}</td></tr>
          <tr><td>Успешный расчёт</td><td className="num">{secs(performance.avg_duration_s)}</td><td className="num">{secs(performance.p50_duration_s)}</td></tr></tbody>
        </table>
        <dl className="readings">
          <dt>Максимальное время работы</dt><dd>{secs(timing.max_duration_s)}</dd>
          <dt>Повторы</dt><dd>{num(queue.total_retries)}</dd>
          <dt>Потерянные и устаревшие попытки</dt><dd>{num(queue.broken_attempts)} из {num(queue.total_attempts)}</dd>
        </dl>
      </Panel>
    </div>
    <Panel title="Загрузка воркеров" note="Занятые слоты и результаты по частям">
      {!workers.length ? <Empty text="Нет зарегистрированных воркеров." /> : <table className="table">
        <thead><tr><th>Воркер</th><th>Статус</th><th>CPU-слоты</th><th className="num">Готово</th><th className="num">Ошибки</th><th className="num">Задач</th><th className="num">Последний сигнал</th></tr></thead>
        <tbody>{workers.map(w => <tr key={w.id}>
          <td className="mono">{w.id}</td><td><StatusBadge status={w.status === "lost" ? "offline" : w.status} /></td>
          <td>{isOnline(w) ? <SlotBar used={w.used_slots} total={w.cpu_slots} /> : "—"}</td>
          <td className="num">{num(w.parts_done)}</td><td className="num">{num(w.parts_failed)}</td><td className="num">{num(w.tasks_done)}</td><td className="num">{secs(w.heartbeat_age_s)} назад</td>
        </tr>)}</tbody>
      </table>}
    </Panel>
  </>;
}

export function Dashboard() {
  const { data, error, isLoading } = useClusterMetrics();
  const recent = useTaskList({limit: 8});
  return <>
    <header className="topbar"><h1>Обзор кластера</h1>{data && <span className="hint">Снимок на {when(data.generated_at)}</span>}</header>
    {error ? <Notice kind="error">Не удалось обновить метрики кластера.</Notice> : isLoading ? <Loading /> : null}
    {data && <Overview metrics={data} />}
    <Panel title="Последние задачи" actions={<Link to="/tasks">Вся очередь</Link>}>
      {recent.error ? <Notice kind="error">Не удалось загрузить задачи.</Notice> : recent.isLoading ? <Loading /> : !recent.data?.items.length ? <Empty text="Пока нет задач." /> :
        <table className="table"><thead><tr><th>Задача</th><th>Статус</th><th>Части</th><th className="num">Создана</th></tr></thead>
          <tbody>{recent.data.items.map(task => <tr key={task.id}>
            <td><Link to={`/tasks/${task.id}`}>{task.title}</Link></td><td><StatusBadge status={task.status} /></td>
            <td><ProgressBar done={task.parts_done} total={task.parts_total} /></td><td className="num">{when(task.created_at)}</td>
          </tr>)}</tbody>
        </table>}
    </Panel>
  </>;
}
