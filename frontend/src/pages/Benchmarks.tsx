import { useState } from "react";
import type { FormEvent } from "react";
import { useBenchmarkList, useCreateBenchmarkAction } from "../api/hooks";
import { Empty, Loading, Notice, Panel, num, secs, when } from "../components/ui";

export function Benchmarks() {
  const { data: benchmarks } = useBenchmarkList();
  const create = useCreateBenchmarkAction();
  const [tasks, setTasks] = useState(8);
  const [points, setPoints] = useState(300_000);
  const [label, setLabel] = useState("измерение");
  const [error, setError] = useState<string | null>(null);

  const items = benchmarks?.items ?? [];
  const maxWall = Math.max(0.001, ...items.map((item) => item.wall_seconds ?? 0));

  function submit(event: FormEvent) {
    event.preventDefault();
    create.mutate(
      {
        data: {
          kind: "monte_carlo.pi",
          tasks,
          payload: { points, seed: 900 },
          label,
          chunk_points: 100_000,
        },
      },
      {
        onError: (err) => {
          const detail = (err as { response?: { data?: { detail?: unknown } } })?.response?.data?.detail;
          setError(typeof detail === "string" ? detail : "не удалось создать серию");
        },
        onSuccess: () => setError(null),
      },
    );
  }

  return (
    <>
      <h1>Исследование производительности</h1>
      <p className="hint" style={{ marginTop: -6 }}>
        Методика: одна серия однотипных задач с фиксированным объёмом. Меняйте число воркеров
        (<span className="mono">just scale 1|2|4</span>) при одном и том же суммарном лимите CPU
        (<span className="mono">WORKER_CPUS</span> в .env) и сравнивайте время серии, ожидание и
        пропускную способность.
      </p>

      <Panel title="Серия однотипных задач" note="Каждая задача получает свой seed, поэтому результаты различаются, а объём одинаков.">
        {error ? <Notice kind="error">{error}</Notice> : null}
        <form onSubmit={submit}>
          <div className="form-grid">
            <label className="field">
              <span className="label">Задач в серии</span>
              <input className="input mono" type="number" min={1} max={200} value={tasks} onChange={(event) => setTasks(Number(event.target.value))} />
            </label>
            <label className="field">
              <span className="label">Точек в задаче</span>
              <input className="input mono" type="number" min={1000} value={points} onChange={(event) => setPoints(Number(event.target.value))} />
            </label>
            <label className="field">
              <span className="label">Подпись серии</span>
              <input className="input" type="text" maxLength={80} value={label} onChange={(event) => setLabel(event.target.value)} />
            </label>
          </div>
          <div className="row" style={{ marginTop: 16 }}>
            <button className="btn btn--solid" type="submit" disabled={create.isPending}>
              {create.isPending ? "создание…" : "Запустить серию"}
            </button>
          </div>
        </form>
      </Panel>

      <Panel title="Результаты серий" note="wall — от постановки первой задачи до завершения последней; rate — задач в секунду.">
        {!items.length ? (
          <Empty text="Серий ещё не было — запустите первую." />
        ) : (
          <>
            <div className="benchmark-chart" role="img" aria-label="Время выполнения серий">
              <div className="benchmark-chart__title">Общее время серии</div>
              {items.slice(0, 6).map((item, index) => {
                const wall = item.wall_seconds ?? 0;
                const width = (wall / maxWall) * 100;
                return (
                  <div className="benchmark-chart__row" key={item.batch_id}>
                    <span className="benchmark-chart__label" title={item.label || item.batch_id}>{item.label || `Серия ${index + 1}`}</span>
                    <div className="benchmark-chart__track"><div className={`benchmark-chart__bar${index % 2 ? " benchmark-chart__bar--alt" : ""}`} style={{ width: `${width}%` }} /></div>
                    <strong className="benchmark-chart__value">{secs(item.wall_seconds)}</strong>
                  </div>
                );
              })}
              <div className="benchmark-chart__scale"><span>0 с</span><span>{secs(maxWall)}</span></div>
            </div>

            <table className="table" style={{ marginTop: 14 }}>
              <thead>
                <tr>
                  <th>Серия</th>
                  <th className="num">Задач</th>
                  <th className="num">Частей</th>
                  <th className="num">Ожидание</th>
                  <th className="num">Выполнение</th>
                  <th className="num">Wall</th>
                  <th className="num">Зад./с</th>
                  <th className="num">Начата</th>
                </tr>
              </thead>
              <tbody>
                {items.map((item) => (
                  <tr key={item.batch_id}>
                    <td>
                      {item.label || "серия"}
                      <div className="hint mono">{item.batch_id.slice(0, 8)}</div>
                    </td>
                    <td className="num">{num(item.tasks)}</td>
                    <td className="num">{num(item.parts_total)}</td>
                    <td className="num">{secs(item.avg_wait_s)}</td>
                    <td className="num">{secs(item.avg_duration_s)}</td>
                    <td className="num">{secs(item.wall_seconds)}</td>
                    <td className="num">{num(item.tasks_per_second ?? 0, 2)}</td>
                    <td className="num">{when(item.created_at)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </>
        )}
      </Panel>

      {create.isSuccess ? <Notice kind="info">Серия поставлена в очередь — смотрите «Пульт».</Notice> : null}
      {!benchmarks && !items.length ? <Loading text="…" /> : null}
    </>
  );
}
