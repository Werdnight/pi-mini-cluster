import { Link, useSearchParams } from "react-router-dom";
import { useCancelTaskAction, useChangePriorityAction, useHandlerCatalogue, useTaskList } from "../api/hooks";
import type { TaskStatus } from "../api/types";
import { Empty, Loading, Notice, Panel, ProgressBar, STATUS_LABEL, StatusBadge, when } from "../components/ui";

const STATUSES: TaskStatus[] = ["queued", "running", "cancelling", "completed", "failed", "canceled"];

export function Tasks() {
  const [params, setParams] = useSearchParams();
  const status = STATUSES.find(value => value === params.get("status"));
  const kind = params.get("kind") || undefined;
  const { data: handlers } = useHandlerCatalogue();
  const list = useTaskList({ status, kind, limit: 100 });
  const cancel = useCancelTaskAction();
  const priority = useChangePriorityAction();
  function filter(key: string, value: string) {
    const next = new URLSearchParams(params);
    if (value) next.set(key, value);
    else next.delete(key);
    setParams(next);
  }
  return <>
    <h1>Очередь задач</h1>
    <Panel title="Задачи" note="До 100 последних задач с учётом фильтров" actions={<div className="filters">
      <select className="select" aria-label="Состояние" value={status ?? ""} onChange={e => filter("status", e.target.value)}>
        <option value="">Все состояния</option>
        {STATUSES.map(s => <option key={s} value={s}>{STATUS_LABEL[s]}</option>)}
      </select>
      <select className="select" aria-label="Вид задачи" value={kind ?? ""} onChange={e => filter("kind", e.target.value)}>
        <option value="">Все виды задач</option>
        {handlers?.map(h => <option key={h.kind} value={h.kind}>{h.title}</option>)}
      </select>
      {(status || kind) && <button className="btn" onClick={() => setParams({})}>Сбросить</button>}
    </div>}>
      {cancel.error || priority.error ? <Notice kind="error">Не удалось изменить задачу. Проверьте её состояние.</Notice> : null}
      {list.error ? <Notice kind="error">Не удалось загрузить список задач.</Notice> : list.isLoading ? <Loading /> : !list.data?.items.length ? <Empty text="Нет задач по выбранным условиям." /> :
        <table className="table"><thead><tr><th>Состояние</th><th>Задача</th><th className="num">Приоритет</th><th className="num">Слоты</th><th>Части</th><th className="num">Создана</th><th /></tr></thead>
          <tbody>{list.data.items.map(task => {
            const active = task.status === "queued" || task.status === "running";
            return <tr key={task.id}>
              <td><StatusBadge status={task.status} /></td>
              <td><Link to={`/tasks/${task.id}`}>{task.title}</Link><div className="hint">{task.kind}</div></td>
              <td className="num">{task.priority}</td><td className="num">{task.cpu_slots}</td>
              <td><ProgressBar done={task.parts_done} total={task.parts_total} /></td><td className="num">{when(task.created_at)}</td>
              <td className="controls">{active && <>
                {[1, -1].map(delta => <button key={delta} className="btn btn--sm" title={delta > 0 ? "Повысить приоритет" : "Снизить приоритет"}
                  disabled={priority.isPending || Math.abs(task.priority + delta) > 10}
                  onClick={() => priority.mutate({taskId: task.id, data: {priority: task.priority + delta}})}>{delta > 0 ? "+" : "−"}</button>)}
                <button className="btn btn--sm btn--danger" disabled={cancel.isPending} onClick={() => cancel.mutate({taskId: task.id})}>Отменить</button>
              </>}</td>
            </tr>;
          })}</tbody>
        </table>}
    </Panel>
  </>;
}
