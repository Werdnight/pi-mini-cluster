import { useExplainPlans, useSqlReports } from "../api/hooks";
import { Empty, Loading, Notice, Panel, SectionLabel } from "../components/ui";

function cell(value: unknown): string {
  if (value === null || value === undefined) return "—";
  if (typeof value === "object") return JSON.stringify(value);
  if (typeof value === "number") {
    return Number.isInteger(value) ? String(value) : value.toFixed(3);
  }
  return String(value);
}

export function Stats() {
  const { data: reports, isLoading } = useSqlReports();
  const { data: plans, isLoading: loadingPlans } = useExplainPlans();

  return (
    <>
      <SectionLabel index="03">Обязательные SQL-запросы</SectionLabel>
      <p className="hint" style={{ marginTop: -6 }}>
        Выполняются на сервере (backend → PostgreSQL) и отдаются в JSON: состояние задач, среднее время,
        доля ошибок, распределение по воркерам, история попыток, ожидание в очереди, повторы, ёмкость слотов.
      </p>

      {isLoading ? <Loading text="выполняем запросы…" /> : null}

      {(reports?.reports ?? []).map((report) => (
        <Panel
          key={report.key}
          title={report.title}
          note={`строк: ${report.row_count}`}
          actions={
            <button
              className="btn btn--sm"
              type="button"
              onClick={() => {
                void navigator.clipboard?.writeText(report.sql);
              }}
            >
              копировать SQL
            </button>
          }
        >
          {report.error ? <Notice kind="error">{report.error}</Notice> : null}
          <pre className="code">{report.sql}</pre>
          {report.rows.length ? (
            <div style={{ overflowX: "auto", marginTop: 12 }}>
              <table className="table">
                <thead>
                  <tr>
                    {Object.keys(report.rows[0]).map((column) => (
                      <th key={column}>{column}</th>
                    ))}
                  </tr>
                </thead>
                <tbody>
                  {report.rows.map((row, index) => (
                    <tr key={index}>
                      {Object.keys(report.rows[0]).map((column) => (
                        <td key={column} className="mono">
                          {cell(row[column])}
                        </td>
                      ))}
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          ) : (
            <Empty text="Нет строк — таблицы пусты." />
          )}
        </Panel>
      ))}

      <SectionLabel index="03.1">План запроса очереди: до и после индекса</SectionLabel>
      <Panel
        title="EXPLAIN (ANALYZE, BUFFERS) — выбор следующей части"
        note={plans?.note ?? "Сравнение эквивалентно состоянию «только миграция 001» против «001 + 002»."}
      >
        <pre className="code">{plans?.sql ?? "…"}</pre>
        <div className="grid-2" style={{ marginTop: 14 }}>
          <div>
            <div className="label" style={{ marginBottom: 6 }}>
              до индекса (enable_indexscan = off)
            </div>
            <pre className="code">{loadingPlans ? "…" : (plans?.plans.before ?? []).join("\n") || "—"}</pre>
          </div>
          <div>
            <div className="label" style={{ marginBottom: 6 }}>
              после индекса (enable_indexscan = on)
            </div>
            <pre className="code">{loadingPlans ? "…" : (plans?.plans.after ?? []).join("\n") || "—"}</pre>
          </div>
        </div>
      </Panel>
    </>
  );
}
