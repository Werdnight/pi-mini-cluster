import { Link } from "react-router-dom";
import { useClusterMetrics, useStatusCounts, useTaskList } from "../api/hooks";
import {
  Empty,
  Loading,
  Notice,
  Panel,
  ProgressBar,
  SectionLabel,
  SlotBar,
  StatusBadge,
  Tile,
  num,
  secs,
  when,
} from "../components/ui";

const STATUS_ORDER = ["queued", "running", "cancelling", "completed", "failed", "canceled"];

export function Dashboard() {
  const { data: metrics, isLoading, error } = useClusterMetrics();
  const { data: counts } = useStatusCounts();
  const { data: recent } = useTaskList({ limit: 8 });

  const queue = metrics?.queue;
  const timing = metrics?.timing;
  const performance = metrics?.performance;
  const maxTasks = Math.max(1, ...(counts?.items ?? []).map((item) => item.tasks));

  return (
    <>
      <SectionLabel index="01">Состояние кластера</SectionLabel>

      {error ? <Notice kind="error">Не удалось получить метрики: обратитесь к API /api/metrics.</Notice> : null}
      {isLoading && !metrics ? <Loading /> : null}

      <div className="band">
        <Tile
          label="Очередь"
          value={num(queue?.queued_tasks ?? 0)}
          unit="зад."
          hint={`${num(queue?.queued_parts ?? 0)} частей ждут слота`}
        />
        <Tile label="Активные" value={num(queue?.active_tasks ?? 0)} hint={`${num(queue?.running_parts ?? 0)} частей считаются`} />
        <Tile label="Ожидание" value={secs(timing?.avg_wait_s ?? null)} hint={`медиана ${secs(timing?.p50_wait_s ?? null)}`} />
        <Tile label="Выполнение" value={secs(timing?.avg_duration_s ?? null)} hint={`максимум ${secs(timing?.max_duration_s ?? null)}`} />
        <Tile label="Повторы" value={num(queue?.total_retries ?? 0)} hint={`${num(queue?.total_attempts ?? 0)} попыток всего`} />
        <Tile
          label="Ошибок"
          value={num(performance?.error_percent ?? 0, 1)}
          unit="%"
          hint={`${num(queue?.broken_attempts ?? 0)} потерянных/устаревших`}
        />
      </div>

      <SectionLabel index="01.1">Воркеры и ёмкость CPU-слотов</SectionLabel>
      <Panel
        title="Стойка обработчиков"
        note="Диспетчер не допускает превышения суммарной ёмкости: сумма слотов выполняющихся частей воркера не может превысить WORKER_CPU_SLOTS."
      >
        {!metrics?.workers?.length ? (
          <Empty text="Воркеры ещё не регистрировались — запустите just up." />
        ) : (
          <table className="table">
            <thead>
              <tr>
                <th>Воркер</th>
                <th>Состояние</th>
                <th>CPU-слоты</th>
                <th className="num">Частей</th>
                <th className="num">Задач</th>
                <th className="num">Heartbeat</th>
              </tr>
            </thead>
            <tbody>
              {metrics.workers.map((worker) => (
                <tr key={worker.id}>
                  <td className="mono">{worker.id}</td>
                  <td>
                    <StatusBadge status={worker.status === "lost" ? "lost" : worker.status === "busy" ? "running" : "queued"} />
                  </td>
                  <td>
                    <SlotBar used={worker.used_slots} total={worker.cpu_slots} />
                  </td>
                  <td className="num">{num(worker.parts_done)}</td>
                  <td className="num">{num(worker.tasks_done)}</td>
                  <td className="num">{num(worker.heartbeat_age_s, 1)} с</td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </Panel>

      <div className="grid-2">
        <Panel title="Задачи по состояниям" note="SQL: SELECT status, count(*) FROM tasks GROUP BY status">
          {!counts?.items?.length ? (
            <Empty text="Задач пока нет." />
          ) : (
            <ul style={{ listStyle: "none", margin: 0, padding: 0, display: "grid", gap: 10 }}>
              {STATUS_ORDER.map((status) => {
                const row = counts.items.find((item) => item.status === status);
                if (!row) return null;
                return (
                  <li key={status} style={{ display: "grid", gridTemplateColumns: "110px 1fr 54px", gap: 10, alignItems: "center" }}>
                    <StatusBadge status={status} />
                    <span
                      style={{
                        display: "block",
                        height: 14,
                        width: `${(row.tasks / maxTasks) * 100}%`,
                        background: status === "failed" ? "#D6412B" : status === "completed" ? "#1F3A5F" : "#5A574E",
                      }}
                    />
                    <span className="mono" style={{ textAlign: "right" }}>
                      {num(row.tasks)}
                    </span>
                  </li>
                );
              })}
            </ul>
          )}
        </Panel>

        <Panel title="Последние задачи" actions={<Link to="/tasks">все →</Link>}>
          {!recent?.items?.length ? (
            <Empty text="Очередь пуста." />
          ) : (
            <table className="table">
              <thead>
                <tr>
                  <th>Статус</th>
                  <th>Задача</th>
                  <th className="num">Части</th>
                  <th className="num">Создана</th>
                </tr>
              </thead>
              <tbody>
                {recent.items.map((task) => (
                  <tr key={task.id}>
                    <td>
                      <StatusBadge status={task.status} />
                    </td>
                    <td>
                      <Link to={`/tasks/${task.id}`}>{task.title}</Link>
                    </td>
                    <td className="num">
                      <ProgressBar done={task.parts_done} total={task.parts_total} />
                    </td>
                    <td className="num">{when(task.created_at)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          )}
        </Panel>
      </div>
    </>
  );
}
