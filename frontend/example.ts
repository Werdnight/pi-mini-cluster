import type { Job, Summary } from "./api";
const submitted = [
  8, 12, 11, 17, 25, 22, 20, 27, 34, 31, 24, 21, 25, 30, 28, 37, 43, 36, 31, 34,
  39, 45, 40, 35, 38,
];
const finished = [
  4, 6, 5, 10, 14, 13, 12, 16, 23, 21, 16, 12, 15, 20, 18, 24, 29, 24, 21, 23,
  27, 32, 28, 24, 26,
];
const running = [
  1, 1, 2, 2, 4, 5, 4, 3, 3, 4, 6, 7, 4, 3, 5, 6, 7, 5, 4, 6, 7, 6, 7, 9, 8,
];
const queued = [
  2, 3, 5, 4, 4, 6, 7, 6, 5, 8, 11, 10, 8, 9, 11, 8, 7, 8, 10, 8, 10, 9, 11, 13,
  12,
];
export function example(minutes: number) {
  const date = (seconds: number) =>
    new Date(Date.now() - seconds * 1000).toISOString();
  const stats: Summary = {
    total: 1248,
    done: 1228,
    running: 8,
    queued: 12,
    failed: 0,
    cancelled: 0,
    duration: 14.67,
    wait: 2.3,
    retries: 4,
    capacity: 4,
    workers: [3, 2, 4].map((used, i) => ({
      id: `worker-0${i + 1}`,
      capacity: 4,
      used,
      heartbeat: date(1),
      online: true,
      completed: [424, 386, 418][i],
    })),
    series: submitted.map((n, i) => ({
      time: date((24 - i) * minutes * 2.5),
      submitted: n,
      finished: finished[i],
      queued: queued[i],
      running: running[i],
    })),
  };
  const rows: Job[] = Array.from({ length: 26 }, (_, i) => {
    const state =
      [
        "running",
        "queued",
        "done",
        "running",
        "done",
        "queued",
        "running",
        "done",
        "done",
        "done",
        "running",
        "queued",
        "running",
        "running",
        "running",
        "running",
      ][i] || "queued";
    const duration = [48, 0, 72, 23, 36, 0, 8, 15, 24, 43][i] || 16;
    return {
      id: 1248 - i,
      kind: "pi",
      state,
      params: { points: [100, 50, 10, 80, 20][i % 5] * 1e6, seed: 42 + i },
      parts: 100,
      completed:
        state === "queued" ? 0 : state === "done" ? 100 : i === 0 ? 68 : 32,
      priority: [2, 1, 1, 0, 1][i % 5],
      slots: 1,
      created: date(55 + i * 50),
      started:
        state === "queued"
          ? null
          : date(duration + (state === "done" ? i * 20 : 0)),
      ended: state === "done" ? date(i * 20) : null,
      result: state === "done" ? { pi: 3.141562 } : null,
    };
  });
  return { stats, rows };
}
