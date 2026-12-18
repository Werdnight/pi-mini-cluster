import { NavLink, Route, Routes } from "react-router-dom";
import { useClusterHealth } from "./api/hooks";
import { Benchmarks } from "./pages/Benchmarks";
import { Dashboard } from "./pages/Dashboard";
import { Stats } from "./pages/Stats";
import { TaskDetail } from "./pages/TaskDetail";
import { Tasks } from "./pages/Tasks";

const NAV = [
  { to: "/", index: "01", label: "Пульт", end: true },
  { to: "/tasks", index: "02", label: "Очередь задач" },
  { to: "/stats", index: "03", label: "SQL и планы" },
  { to: "/benchmarks", index: "04", label: "Исследование" },
];

/** Знак проекта: миллиметровка и рассыпанные точки Монте-Карло. */
function Mark() {
  return (
    <svg viewBox="0 0 32 32" className="mark" aria-hidden="true">
      <rect x="1.5" y="1.5" width="29" height="29" fill="none" stroke="currentColor" strokeWidth="1.4" />
      <path d="M1.5 11.5h29M1.5 21.5h29M11.5 1.5v29M21.5 1.5v29" stroke="currentColor" strokeWidth="0.5" opacity="0.45" />
      <circle cx="7" cy="8" r="2.1" fill="#D6412B" />
      <circle cx="17" cy="6" r="1.5" fill="#D6412B" />
      <circle cx="25" cy="13" r="2.4" fill="#D6412B" />
      <circle cx="10" cy="18" r="1.7" fill="#D6412B" />
      <circle cx="21" cy="24" r="2.2" fill="#D6412B" />
      <circle cx="6" cy="26" r="1.4" fill="#1F3A5F" />
      <circle cx="16" cy="15" r="1.9" fill="#1F3A5F" />
    </svg>
  );
}

function HealthDot() {
  const { data } = useClusterHealth();
  const ok = data?.status === "ok";
  return (
    <div className="rail__health">
      <span className={`dot ${ok ? "dot--on" : "dot--off"}`} />
      <span className="rail__health-text">
        {ok ? "API отвечает" : "API недоступен"}
        {ok ? ` · миграций ${data?.migrations ?? 0}` : ""}
      </span>
    </div>
  );
}

export default function App() {
  return (
    <div className="shell">
      <aside className="rail">
        <div className="rail__brand">
          <Mark />
          <div>
            <div className="rail__title">Мини-кластер</div>
            <div className="rail__sub">вычислительных задач</div>
          </div>
        </div>

        <nav className="rail__nav">
          {NAV.map((item) => (
            <NavLink
              key={item.to}
              to={item.to}
              end={item.end}
              className={({ isActive }) => `rail__link${isActive ? " is-active" : ""}`}
            >
              <span className="rail__index">§ {item.index}</span>
              <span>{item.label}</span>
            </NavLink>
          ))}
        </nav>

        <div className="rail__foot">
          <HealthDot />
          <a className="rail__docs" href="/api/docs" target="_blank" rel="noreferrer">
            OpenAPI →
          </a>
          <p className="rail__note">
            Уровень 5: разбиение задач на части, приоритеты, отмена, ёмкость CPU-слотов и метрики.
          </p>
        </div>
      </aside>

      <main className="main">
        <header className="topbar">
          <div>
            <div className="topbar__kicker">лабораторная работа · администрирование суперкомпьютерных систем</div>
            <h1 className="topbar__title">Очередь, диспетчер и воркеры</h1>
          </div>
          <div className="topbar__meta mono">
            PostgreSQL → FastAPI → React
          </div>
        </header>

        <Routes>
          <Route path="/" element={<Dashboard />} />
          <Route path="/tasks" element={<Tasks />} />
          <Route path="/tasks/:id" element={<TaskDetail />} />
          <Route path="/stats" element={<Stats />} />
          <Route path="/benchmarks" element={<Benchmarks />} />
          <Route path="*" element={<Dashboard />} />
        </Routes>
      </main>
    </div>
  );
}
