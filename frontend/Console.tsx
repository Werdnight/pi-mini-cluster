"use client";
import {
  useState,
  useEffect,
  useCallback,
  useRef,
  FormEvent,
  ReactNode,
} from "react";
import {
  LayoutDashboard,
  ListChecks,
  Server,
  ChartNoAxesCombined,
  Settings,
  Plus,
  RefreshCw,
  ArrowRight,
  ChevronRight,
  ChevronLeft,
  Search,
  X,
  Pi,
  Menu,
  Play,
} from "lucide-react";
import { Cards, Graph, format } from "./Charts";
import { example } from "./example";
import {
  summary,
  jobs,
  cancel,
  detail,
  submit,
  type Job,
  type Summary,
  type Detail,
  type Worker,
} from "./api";
const nav = [
  ["Обзор", LayoutDashboard],
  ["Задачи", ListChecks],
  ["Воркеры", Server],
  ["Метрики", ChartNoAxesCombined],
] as const;
const statuses: Record<string, string> = {
  running: "Выполняется",
  queued: "В очереди",
  done: "Завершена",
  cancelled: "Отменена",
  failed: "Ошибка",
  expired: "Аренда истекла",
};
const priorities = ["Низкий", "Обычный", "Высокий"];
const pad = (x: number) => String(x).padStart(2, "0");
const duration = (j: Job) => {
  if (!j.started) return "—";
  const t =
    (Date.parse(j.ended || new Date().toISOString()) - Date.parse(j.started)) /
    1000;
  return t < 1
    ? `${Math.round(t * 1000)} мс`
    : [Math.floor(t / 3600), Math.floor(t / 60) % 60, Math.floor(t) % 60]
        .map(pad)
        .join(":");
};
function Logo() {
  return (
    <span className="logo">
      <svg width="35" height="36" viewBox="0 0 36 36" fill="#714af3">
        <path d="M16 2Q18 1 20 2L34 9Q36 10 34 11.5L20 19Q18 20 16 19L2 11.5Q0 10 2 9Z" />
        <path
          d="M5 15L16 21Q18 22 20 21L31 15L34 17Q36 18 34 19.5L20 27Q18 28 16 27L2 19.5Q0 18 2 17Z"
          opacity=".75"
        />
        <path
          d="M5 23L16 29Q18 30 20 29L31 23L34 25Q36 26 34 27.5L20 35Q18 36 16 35L2 27.5Q0 26 2 25Z"
          opacity=".48"
        />
      </svg>
      ClusterFlow
    </span>
  );
}
function Status({ state }: { state: string }) {
  return (
    <span className={"status " + state}>
      <i />
      {statuses[state]}
    </span>
  );
}
function Workers({ list, more }: { list: Worker[]; more?: () => void }) {
  return (
    <article className="workers">
      <div className="section">
        <h2>
          {more ? "Воркеры" : "Состояние воркеров"}{" "}
          <small>{list.filter((x) => x.online).length}</small>
        </h2>
        {more && (
          <button className="link" onClick={more}>
            Все <ArrowRight />
          </button>
        )}
      </div>
      <div className="workerList">
        {(more ? list.slice(0, 3) : list).map((w) => (
          <div className="worker" key={w.id}>
            <div className="server">
              <Server size={21} />
              <i className={w.online ? "online" : ""} />
            </div>
            <div className="grow">
              <b>{w.id}</b>
              <div className="muted">{w.online ? "Онлайн" : "Не в сети"}</div>
            </div>
            {!more && (
              <div className="extra">
                Частей: {format(w.completed)}
                <div className="muted">
                  {new Date(w.heartbeat).toLocaleString("ru")}
                </div>
              </div>
            )}
            <div className="usage">
              <div>
                CPU-слоты{" "}
                <b>
                  {w.used} / {w.capacity}
                </b>
              </div>
              <div className="slots">
                {Array.from({ length: w.capacity }, (_, i) => (
                  <i key={i} className={w.online && i < w.used ? "busy" : ""} />
                ))}
              </div>
            </div>
          </div>
        ))}
        {!list.length && <p>Нет подключённых воркеров</p>}
      </div>
    </article>
  );
}
function Modal({
  title,
  close,
  children,
}: {
  title: string;
  close: () => void;
  children: ReactNode;
}) {
  return (
    <div
      className="shade"
      onMouseDown={(e) => {
        if (e.target === e.currentTarget) close();
      }}
    >
      <article
        role="dialog"
        aria-modal="true"
        aria-label={title}
        className="modal"
      >
        <div className="section">
          <h2>{title}</h2>
          <button aria-label="Закрыть" onClick={close}>
            <X />
          </button>
        </div>
        {children}
      </article>
    </div>
  );
}
function Table({ rows, open }: { rows: Job[]; open: (id: number) => void }) {
  return (
    <div className="scroll">
      <table>
        <thead>
          <tr>
            {[
              "ID",
              "Задача",
              "Статус",
              "Прогресс",
              "Приоритет",
              "Время",
              "",
            ].map((t) => (
              <th key={t}>{t}</th>
            ))}
          </tr>
        </thead>
        <tbody>
          {rows.map((j) => {
            const p = Math.floor((100 * j.completed) / j.parts);
            return (
              <tr
                key={j.id}
                tabIndex={0}
                onKeyDown={(e) => {
                  if (e.key === "Enter") open(j.id);
                }}
                onClick={() => open(j.id)}
              >
                <td>#{j.id}</td>
                <td>
                  <div className="name">
                    <span>
                      <Pi size={16} />
                    </span>
                    {j.kind === "pi" ? "Монте-Карло (π)" : j.kind}
                  </div>
                </td>
                <td>
                  <Status state={j.state} />
                </td>
                <td>
                  <div className="progress">
                    <div>
                      <i className={j.state} style={{ width: p + "%" }} />
                    </div>
                    {p}%
                  </div>
                </td>
                <td>
                  <div className="priority">
                    <span className={"p" + j.priority}>
                      <i />
                      <i />
                      <i />
                    </span>
                    {priorities[j.priority]}
                  </div>
                </td>
                <td>{duration(j)}</td>
                <td>
                  <ChevronRight size={16} />
                </td>
              </tr>
            );
          })}
        </tbody>
      </table>
      {!rows.length && <p>Задач не найдено</p>}
    </div>
  );
}
export default function Console({ preview }: { preview: boolean }) {
  const [tab, setTab] = useState(0),
    [modal, show] = useState(""),
    [minutes, setMinutes] = useState(60),
    [live, setLive] = useState<Summary>(),
    [list, setList] = useState<Job[]>([]),
    [total, setTotal] = useState(0),
    [query, search] = useState(""),
    [filter, select] = useState(""),
    [page, setPage] = useState(0),
    [id, pick] = useState(0),
    [info, setInfo] = useState<Detail>(),
    [examples, toggle] = useState(preview),
    [auto, setAuto] = useState(true),
    [error, fail] = useState(""),
    [spin, rotate] = useState(false),
    [busy, send] = useState(false),
    [offline, disconnect] = useState(false),
    [menu, expand] = useState(false);
  const version = useRef(0);
  const demo = examples && !live?.total;
  const sample = example(minutes),
    s = demo ? sample.stats : live;
  const visible = demo
    ? sample.rows.filter(
        (x) =>
          (!filter || x.state === filter) &&
          String(x.id).includes(query.replace("#", "")),
      )
    : list;
  const count = demo ? visible.length : total;
  const rows =
    tab === 0
      ? visible.slice(0, 5)
      : demo
        ? visible.slice(page * 20, page * 20 + 20)
        : list;
  const current = demo
    ? sample.rows.find((j) => j.id === id)
    : info?.job.id === id
      ? info.job
      : null;
  const load = useCallback(async () => {
    const v = ++version.current;
    try {
      const [r, l, d] = await Promise.all([
        summary({ minutes }),
        jobs({
          state: filter,
          q: query.replace("#", ""),
          offset: page * 20,
          limit: tab === 0 ? 5 : 20,
        }),
        id && !demo ? detail(id) : null,
      ]);
      if (v !== version.current) return;
      if (r.status !== 200 || l.status !== 200) throw Error();
      setLive(r.data);
      setList(l.data.jobs);
      setTotal(l.data.total);
      if (d?.status === 200) setInfo(d.data);
      disconnect(false);
    } catch {
      if (v === version.current) disconnect(true);
    }
  }, [minutes, filter, query, page, tab, id, demo]);
  useEffect(() => {
    // eslint-disable-next-line react-hooks/set-state-in-effect
    load();
    if (auto) {
      const timer = setInterval(load, 3000);
      return () => clearInterval(timer);
    }
  }, [load, auto]);
  const close = () => {
    show("");
    pick(0);
    fail("");
  };
  useEffect(() => {
    const fn = (e: KeyboardEvent) => {
      if (e.key === "Escape") close();
    };
    window.addEventListener("keydown", fn);
    return () => window.removeEventListener("keydown", fn);
  }, []);
  function go(n: number) {
    setTab(n);
    search("");
    select("");
    setPage(0);
    expand(false);
    close();
  }
  function open(j: number) {
    pick(j);
    show("detail");
  }
  async function create(e: FormEvent<HTMLFormElement>) {
    e.preventDefault();
    const data = new FormData(e.currentTarget);
    const n = (key: string) => Number(data.get(key));
    fail("");
    if (n("parts") > n("points"))
      return fail("Число частей не должно превышать число точек");
    send(true);
    try {
      const r = await submit({
        kind: "pi",
        params: { points: n("points"), seed: n("seed") },
        parts: n("parts"),
        slots: n("slots"),
        priority: n("priority"),
      });
      if (r.status !== 200) throw Error();
      toggle(false);
      go(1);
      open(r.data);
      await load();
    } catch {
      fail("Не удалось создать задачу. Проверьте параметры и подключение.");
    } finally {
      send(false);
    }
  }
  async function stop() {
    if (!current) return;
    send(true);
    try {
      const r = await cancel(current.id);
      if (r.status !== 200) throw Error();
      await load();
    } catch {
      fail("Задача уже завершена или сервер недоступен.");
    } finally {
      send(false);
    }
  }
  const online = live?.workers.some((w) => w.online);
  return (
    <>
      <header>
        <div className="wrap top">
          <button onClick={() => go(0)}>
            <Logo />
          </button>
          <nav className={menu ? "expanded" : ""}>
            {nav.map(([text, Icon], i) => (
              <button
                key={text}
                onClick={() => go(i)}
                className={i === tab ? "active" : ""}
              >
                <Icon />
                {text}
              </button>
            ))}
          </nav>
          <div className="tools">
            <span className="health">
              <i
                className={
                  !offline && (online || (!live && demo)) ? "online" : ""
                }
              />
              {offline
                ? "Нет связи"
                : online || (!live && demo)
                  ? "Кластер онлайн"
                  : "Нет воркеров"}
            </span>
            <button
              aria-label="Настройки"
              title="Настройки"
              onClick={() => show("settings")}
            >
              <Settings />
            </button>
            <button className="avatar" onClick={() => show("settings")}>
              АД
            </button>
            <button
              className="mobile"
              onClick={() => expand(!menu)}
              aria-label="Меню"
            >
              <Menu />
            </button>
          </div>
        </div>
      </header>
      <main className="wrap">
        <div className="heading">
          <h1>{["Обзор кластера", "Задачи", "Воркеры", "Метрики"][tab]}</h1>
          {demo && (
            <button
              className="demo"
              onClick={() => show("settings")}
              title="Демонстрационные данные"
            >
              Демо
            </button>
          )}
          <div className="actions">
            <button
              aria-label="Обновить"
              title="Обновить"
              className="refresh"
              onClick={async () => {
                rotate(true);
                await load();
                setTimeout(() => rotate(false), 500);
              }}
            >
              <RefreshCw className={spin ? "spin" : ""} />
            </button>
            <button className="primary" onClick={() => show("create")}>
              <Plus size={20} />
              Новая задача
            </button>
          </div>
        </div>
        {offline && (
          <div className="error">
            Нет соединения с API. Повторите обновление.
          </div>
        )}
        {s && (
          <>
            {tab === 0 && (
              <>
                <Cards s={s} />
                <div className="middle">
                  <Graph s={s} minutes={minutes} setMinutes={setMinutes} />
                  <Workers list={s.workers} more={() => go(2)} />
                </div>
              </>
            )}
            {tab === 2 && <Workers list={s.workers} />}
            {tab === 3 && (
              <>
                <Cards s={s} />
                <div className="middle">
                  <Graph s={s} minutes={minutes} setMinutes={setMinutes} />
                  <article>
                    <div className="section">
                      <h2>За всё время</h2>
                    </div>
                    <div className="facts">
                      <div>
                        Среднее ожидание <b>{s.wait.toFixed(3)} с</b>
                      </div>
                      <div>
                        Среднее выполнение <b>{s.duration.toFixed(3)} с</b>
                      </div>
                      <div>
                        Повторные попытки <b>{s.retries}</b>
                      </div>
                      <div>
                        Ошибки <b>{s.failed}</b>
                      </div>
                      <div>
                        Отменено <b>{s.cancelled}</b>
                      </div>
                    </div>
                  </article>
                </div>
              </>
            )}
            {(tab === 0 || tab === 1) && (
              <article className="tasks">
                <div className="section">
                  {tab === 0 ? (
                    <>
                      <h2>Последние задачи</h2>
                      <button className="link" onClick={() => go(1)}>
                        Все задачи <ArrowRight />
                      </button>
                    </>
                  ) : (
                    <>
                      <label className="search">
                        <Search size={18} />
                        <input
                          placeholder="Поиск по ID"
                          value={query}
                          onChange={(e) => {
                            search(e.target.value);
                            setPage(0);
                          }}
                        />
                      </label>
                      <select
                        aria-label="Статус"
                        value={filter}
                        onChange={(e) => {
                          select(e.target.value);
                          setPage(0);
                        }}
                      >
                        <option value="">Все статусы</option>
                        {Object.keys(statuses)
                          .slice(0, 5)
                          .map((key) => (
                            <option value={key} key={key}>
                              {statuses[key]}
                            </option>
                          ))}
                      </select>
                    </>
                  )}
                </div>
                <Table rows={rows} open={open} />
                {tab === 1 && (
                  <div className="pages">
                    {count
                      ? `${page * 20 + 1}–${Math.min(count, page * 20 + 20)} из ${count}`
                      : "0 задач"}
                    <button disabled={!page} onClick={() => setPage(page - 1)}>
                      <ChevronLeft />
                    </button>
                    <button
                      disabled={(page + 1) * 20 >= count}
                      onClick={() => setPage(page + 1)}
                    >
                      <ChevronRight />
                    </button>
                  </div>
                )}
              </article>
            )}
          </>
        )}
        {!s && !offline && <p>Подключение к кластеру…</p>}
      </main>
      {modal === "settings" && (
        <Modal title="Настройки" close={close}>
          <div className="facts">
            <div>
              Администратор <span className="avatar">АД</span>
            </div>
            <label>
              Обновлять каждые 3 секунды
              <input
                type="checkbox"
                checked={auto}
                onChange={() => setAuto(!auto)}
              />
            </label>
            {preview && !live?.total && (
              <label>
                Показывать демоданные
                <input
                  type="checkbox"
                  checked={examples}
                  onChange={() => {
                    toggle(!examples);
                    go(0);
                  }}
                />
              </label>
            )}
            <div>
              Воркеры в сети{" "}
              <b>{live?.workers.filter((w) => w.online).length ?? "—"}</b>
            </div>
            <div>
              Слотов на воркер <b>{live?.capacity ?? "—"}</b>
            </div>
          </div>
          {demo && (
            <p>
              Открыт пример панели. После создания первой задачи будут показаны
              только данные вашего кластера.
            </p>
          )}
        </Modal>
      )}
      {modal === "create" && (
        <Modal title="Новая задача" close={close}>
          <form onSubmit={create}>
            <label className="full">
              Тип задачи
              <select>
                <option>Вычисление π · Монте-Карло</option>
              </select>
            </label>
            {(
              [
                [
                  "points",
                  "Количество точек",
                  1,
                  100000000000,
                  Number(current?.params.points ?? 100000000),
                ],
                [
                  "seed",
                  "Seed",
                  0,
                  4294967295,
                  Number(current?.params.seed ?? 42),
                ],
                ["parts", "Количество частей", 1, 1000, current?.parts ?? 24],
                [
                  "slots",
                  "CPU-слотов на часть",
                  1,
                  live?.capacity ?? 4,
                  current?.slots ?? 1,
                ],
              ] as const
            ).map(([key, label, min, max, value]) => (
              <label key={key}>
                {label}
                <input
                  required
                  name={key}
                  type="number"
                  min={min}
                  max={max}
                  defaultValue={value}
                />
              </label>
            ))}
            <label className="full">
              Приоритет
              <select name="priority" defaultValue={current?.priority ?? 1}>
                {priorities.map((x, i) => (
                  <option key={x} value={i}>
                    {x}
                  </option>
                ))}
              </select>
            </label>
            {demo && (
              <div className="full muted">
                Создание задачи переключит панель с демоданных на реальный
                кластер.
              </div>
            )}
            {error && <div className="full error">{error}</div>}
            <button className="primary full" disabled={busy}>
              <Play size={17} />
              Запустить задачу
            </button>
          </form>
        </Modal>
      )}
      {modal === "detail" && (
        <Modal title={`Задача #${id}${demo ? " · Демо" : ""}`} close={close}>
          {current ? (
            <>
              <div className="facts">
                <div>
                  Монте-Карло (π)
                  <Status state={current.state} />
                </div>
                <div>
                  Точек <b>{format(Number(current.params.points))}</b>
                </div>
                <div>
                  Seed <b>{String(current.params.seed)}</b>
                </div>
                <div>
                  Завершено частей{" "}
                  <b>
                    {current.completed} / {current.parts}
                  </b>
                </div>
                <div>
                  Приоритет · CPU-слоты{" "}
                  <b>
                    {priorities[current.priority]} · {current.slots}
                  </b>
                </div>
                <div>
                  Создана{" "}
                  <b>{new Date(current.created).toLocaleString("ru")}</b>
                </div>
                <div>
                  Время выполнения <b>{duration(current)}</b>
                </div>
                {current.result && (
                  <div>
                    Результат <strong>π ≈ {String(current.result.pi)}</strong>
                  </div>
                )}
                {current.result?.hits != null && (
                  <div>
                    Попаданий <b>{format(Number(current.result.hits))}</b>
                  </div>
                )}
              </div>
              <div className="buttons">
                <button className="refresh" onClick={() => show("create")}>
                  {demo ? "Создать по образцу" : "Повторить"}
                </button>
                {!demo && !current.ended && (
                  <button className="danger" disabled={busy} onClick={stop}>
                    Отменить задачу
                  </button>
                )}
              </div>
              {error && <p className="error">{error}</p>}
              {!demo && info && (
                <>
                  <h3>История попыток · {info.attempts.length}</h3>
                  <div className="history">
                    {info.attempts.map((a) => (
                      <div key={`${a.idx}-${a.token}`}>
                        Часть {Number(a.idx) + 1} · №{String(a.token)} ·{" "}
                        {String(a.worker)} <Status state={String(a.outcome)} />
                        {String(a.error || "")}
                      </div>
                    ))}
                  </div>
                  <details>
                    <summary>Параметры и результаты частей</summary>
                    <pre>{JSON.stringify(info.pieces, null, 2)}</pre>
                  </details>
                </>
              )}
            </>
          ) : (
            <p>Загрузка…</p>
          )}
        </Modal>
      )}
    </>
  );
}
