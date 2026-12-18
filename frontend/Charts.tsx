"use client";
import {
  AreaChart,
  Area,
  CartesianGrid,
  XAxis,
  YAxis,
  Tooltip,
  ResponsiveContainer,
} from "recharts";
import {
  Layers3,
  Activity,
  Clock3,
  CircleCheck,
  ChevronDown,
} from "lucide-react";
import type { Summary } from "./api";
export const format = (x: number) => x.toLocaleString("ru-RU");
const cards = [
  ["Всего задач", "total", "submitted", Layers3, "#7554ed"],
  ["Выполняются", "running", "running", Activity, "#3485f9"],
  ["В очереди", "queued", "queued", Clock3, "#f39a23"],
  ["Завершены", "done", "finished", CircleCheck, "#12b582"],
] as const;
function Fill({ name, color }: { name: string; color: string }) {
  return (
    <defs>
      <linearGradient id={name} x1="0" x2="0" y1="0" y2="1">
        <stop offset="0%" stopColor={color} stopOpacity=".2" />
        <stop offset="100%" stopColor={color} stopOpacity=".015" />
      </linearGradient>
    </defs>
  );
}
export function Cards({ s }: { s: Summary }) {
  return (
    <div className="cards">
      {cards.map(([title, key, series, Icon, color]) => (
        <article className="card" key={key}>
          <div className="label">
            <span style={{ color, backgroundColor: color + "17" }}>
              <Icon size={20} />
            </span>
            {title}
          </div>
          <strong>{format(s[key])}</strong>
          <div className="spark">
            <ResponsiveContainer width="100%" height="100%" minWidth={1}>
              <AreaChart
                data={s.series.slice(-16)}
                margin={{ left: 1, right: 1, bottom: 0, top: 4 }}
              >
                <Fill name={key} color={color} />
                <YAxis hide domain={["dataMin", "dataMax"]} />
                <Area
                  type="monotone"
                  dataKey={series}
                  isAnimationActive={false}
                  strokeWidth={2.25}
                  stroke={color}
                  fill={`url(#${key})`}
                  fillOpacity={1}
                />
              </AreaChart>
            </ResponsiveContainer>
          </div>
        </article>
      ))}
    </div>
  );
}
export function Graph({
  s,
  minutes,
  setMinutes,
}: {
  s: Summary;
  minutes: number;
  setMinutes: (x: number) => void;
}) {
  const data = s.series.map((p) => ({
    ...p,
    tick: new Date(p.time).toLocaleTimeString("ru", {
      hour: "2-digit",
      minute: "2-digit",
    }),
  }));
  return (
    <article className="graph">
      <div className="section">
        <h2>Активность задач</h2>
        <div className="period">
          <select
            aria-label="Период"
            value={minutes}
            onChange={(e) => setMinutes(+e.target.value)}
          >
            <option value={60}>Последний час</option>
            <option value={360}>За 6 часов</option>
            <option value={1440}>За 24 часа</option>
          </select>
          <ChevronDown size={15} />
        </div>
      </div>
      <div className="legend">
        <i />
        Создано
        <i />
        Завершено
      </div>
      <div className="plot">
        <ResponsiveContainer width="100%" height="100%" minWidth={1}>
          <AreaChart
            data={data}
            margin={{ top: 8, right: 22, left: -22, bottom: 0 }}
          >
            <Fill name="purple" color="#7953fa" />
            <Fill name="mint" color="#16c190" />
            <CartesianGrid
              vertical={false}
              stroke="#e6e8f0"
              strokeDasharray="4 4"
            />
            <XAxis
              dataKey="tick"
              tickLine={false}
              axisLine={false}
              tickMargin={12}
              interval="equidistantPreserveStart"
              minTickGap={32}
              tick={{ fontSize: 11, fill: "#858ca0" }}
            />
            <YAxis
              allowDecimals={false}
              axisLine={false}
              tickLine={false}
              tickMargin={10}
              tick={{ fontSize: 11, fill: "#858ca0" }}
              width={52}
            />
            <Tooltip
              contentStyle={{
                borderRadius: 12,
                border: "1px solid #eee",
                fontSize: 13,
              }}
            />
            <Area
              type="monotone"
              name="Создано"
              dataKey="submitted"
              stroke="#7955f6"
              strokeWidth={2.7}
              fill="url(#purple)"
              fillOpacity={1}
              isAnimationActive={false}
            />
            <Area
              type="monotone"
              name="Завершено"
              dataKey="finished"
              stroke="#18b78a"
              strokeWidth={2.5}
              fill="url(#mint)"
              fillOpacity={1}
              isAnimationActive={false}
            />
          </AreaChart>
        </ResponsiveContainer>
      </div>
    </article>
  );
}
