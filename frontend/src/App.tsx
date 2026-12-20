import { useEffect, useState } from "react";
import { Link, NavLink, Route, Routes } from "react-router-dom";
import { useClusterHealth } from "./api/hooks";
import { Benchmarks } from "./pages/Benchmarks";
import { Dashboard } from "./pages/Dashboard";
import { NewTask } from "./pages/NewTask";
import { TaskDetail } from "./pages/TaskDetail";
import { Tasks } from "./pages/Tasks";

const NAV = [
  { to: "/", label: "Обзор", end: true },
  { to: "/tasks", label: "Очередь задач" },
  { to: "/benchmarks", label: "Исследование" },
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
  const { data, error, isLoading } = useClusterHealth();
  const ok = !error && data?.status === "ok";
  return (
    <div className="rail__health">
      <span className={`dot ${ok ? "dot--on" : "dot--off"}`} />
      <span className="rail__health-text">
        {isLoading ? "Проверка связи…" : ok ? "API отвечает" : "API недоступен"}
      </span>
    </div>
  );
}

export default function App() {
  const [dark, setDark] = useState(() => localStorage.getItem("theme") === "dark");

  useEffect(() => {
    document.documentElement.dataset.theme = dark ? "dark" : "light";
    localStorage.setItem("theme", dark ? "dark" : "light");
  }, [dark]);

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
              <span>{item.label}</span>
            </NavLink>
          ))}
        </nav>
        <Link className="btn btn--solid" to="/tasks/new">Новая задача</Link>
        <button className="theme-toggle" type="button" onClick={() => setDark((value) => !value)} aria-pressed={dark}>
          {dark ? "☀ Светлая тема" : "☾ Тёмная тема"}
        </button>

        <div className="rail__foot">
          <HealthDot />
          <a className="rail__docs" href="http://localhost:18000/docs" target="_blank" rel="noreferrer">
            OpenAPI →
          </a>
        </div>
      </aside>

      <main className="main">
        <Routes>
          <Route path="/" element={<Dashboard />} />
          <Route path="/tasks" element={<Tasks />} />
          <Route path="/tasks/:id" element={<TaskDetail />} />
          <Route path="/tasks/new" element={<NewTask />} />
          <Route path="/benchmarks" element={<Benchmarks />} />
          <Route path="*" element={<Dashboard />} />
        </Routes>
      </main>
    </div>
  );
}
