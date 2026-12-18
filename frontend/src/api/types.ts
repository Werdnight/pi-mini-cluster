/** Доменные типы API. Сгенерированный orval клиент — в ./generated. */

export type TaskStatus =
  | "queued"
  | "running"
  | "cancelling"
  | "completed"
  | "failed"
  | "canceled";

export type PartStatus = "queued" | "running" | "done" | "failed" | "canceled";
export type AttemptState = "running" | "succeeded" | "failed" | "lost" | "stale" | "canceled";

export interface TaskListItem {
  id: string;
  kind: string;
  title: string;
  status: TaskStatus;
  priority: number;
  cpu_slots: number;
  part_count: number;
  chunk_points: number | null;
  created_at: string;
  started_at: string | null;
  finished_at: string | null;
  error: string | null;
  batch_id: string | null;
  parts_done: number;
  parts_running: number;
  parts_total: number;
  attempts: number;
}

export interface TaskPart {
  id: string;
  idx: number;
  seed: number;
  points: number;
  metric: number | null;
  weight: number | null;
  status: PartStatus;
  worker_id: string | null;
  attempt_id: string | null;
  retries: number;
  cpu_slots: number;
  error: string | null;
  started_at: string | null;
  finished_at: string | null;
  detail: Record<string, unknown> | null;
}

export interface Attempt {
  id: string;
  part_id: string | null;
  worker_id: string | null;
  attempt_no: number;
  state: AttemptState;
  error: string | null;
  started_at: string;
  finished_at: string | null;
  duration_ms: number | null;
  part_idx: number | null;
}

export interface Task {
  id: string;
  kind: string;
  title: string;
  payload: Record<string, unknown>;
  status: TaskStatus;
  priority: number;
  cpu_slots: number;
  attempt_limit: number;
  part_count: number;
  chunk_points: number | null;
  split_seed: number | null;
  batch_id: string | null;
  total_hits: number | null;
  total_points: number | null;
  result: Record<string, unknown> | null;
  error: string | null;
  cancel_requested_at: string | null;
  created_at: string;
  started_at: string | null;
  finished_at: string | null;
  parts: TaskPart[];
  attempts: Attempt[];
  result_row: Record<string, unknown> | null;
}

export interface WorkerRow {
  id: string;
  host: string;
  status: "starting" | "idle" | "busy" | "stopped" | "lost";
  cpu_slots: number;
  concurrency: number;
  last_heartbeat: string;
  heartbeat_age_s: number;
  used_slots: number;
  parts_done: number;
  parts_failed: number;
  tasks_done: number;
}

export interface Metrics {
  generated_at: string;
  queue: {
    queued_tasks: number;
    active_tasks: number;
    queued_parts: number;
    running_parts: number;
    used_slots: number;
    cluster_slots: number;
    total_retries: number;
    total_attempts: number;
    broken_attempts: number;
  };
  performance: {
    total: number;
    completed: number;
    failed: number;
    canceled: number;
    avg_duration_s: number | null;
    p50_duration_s: number | null;
    avg_wait_s: number | null;
    error_percent: number | null;
  };
  timing: {
    avg_wait_s: number | null;
    p50_wait_s: number | null;
    avg_duration_s: number | null;
    max_duration_s: number | null;
  };
  workers: WorkerRow[];
}

export interface StatusCount {
  status: TaskStatus;
  tasks: number;
  parts: number;
}

export interface SqlReport {
  key: string;
  title: string;
  sql: string;
  rows: Record<string, unknown>[];
  row_count: number;
  error?: string;
}

export interface ExplainPlans {
  sql: string;
  note: string;
  plans: { before: string[]; after: string[] };
}

export interface JsonSchema {
  title?: string;
  type?: string;
  description?: string;
  properties?: Record<
    string,
    {
      type?: string;
      description?: string;
      default?: number | string;
      minimum?: number;
      maximum?: number;
      allOf?: Array<{ const?: number | string }>;
    }
  >;
  required?: string[];
}

export interface HandlerInfo {
  kind: string;
  title: string;
  description: string;
  schema: JsonSchema;
}

export interface BenchmarkRow {
  batch_id: string;
  tasks: number;
  label: string | null;
  created_at: string;
  finished_at: string | null;
  avg_wait_s: number | null;
  avg_duration_s: number | null;
  wall_seconds: number | null;
  tasks_per_second: number | null;
  parts_total: number;
}
