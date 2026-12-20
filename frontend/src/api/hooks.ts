/**
 * Тонкие обёртки над сгенерированным orval-клиентом (./generated).
 * Здесь только настройки react-query: авто-обновление, инвалидация кэша.
 */
import { useQueryClient } from "@tanstack/react-query";
import {
  useCancelTask,
  useChangePriority,
  useCreateBenchmark,
  useCreateTask,
  useGetTask,
  useHandlers,
  useHealth,
  useListBenchmarks,
  useListTasks,
  useMetricsJson,
  useStatsPerWorker,
  useStatsPerformance,
  useStatsStatuses,
} from "./generated";
import type { BenchmarkIn, CreateTaskIn, ListTasksParams, PriorityIn } from "./model";
import type { BenchmarkRow, HandlerInfo, Metrics, StatusCount, Task, TaskListItem, WorkerRow } from "./types";

const REFRESH = 3000;

export interface HealthPayload {
  status: string;
  version?: string;
  database?: string;
  migrations?: number;
  handlers?: string[];
}

export function useClusterHealth() {
  return useHealth({ query: { refetchInterval: 10_000, retry: 1 } }) as unknown as {
    data: HealthPayload | undefined;
    error: unknown;
    isLoading: boolean;
  };
}

export function useClusterMetrics() {
  return useMetricsJson({ query: { refetchInterval: REFRESH } }) as unknown as {
    data: Metrics | undefined;
    isLoading: boolean;
    error: unknown;
  };
}

export function useTaskList(params?: ListTasksParams) {
  return useListTasks(params, { query: { refetchInterval: REFRESH } }) as unknown as {
    data: { items: TaskListItem[]; count: number } | undefined;
    isLoading: boolean;
    error: unknown;
  };
}

export function useTaskDetail(taskId: string | undefined) {
  return useGetTask(taskId ?? "", {
    query: { enabled: Boolean(taskId), refetchInterval: REFRESH },
  }) as unknown as { data: { task: Task } | undefined; isLoading: boolean; error: unknown };
}

export function useStatusCounts() {
  return useStatsStatuses({ query: { refetchInterval: REFRESH } }) as unknown as {
    data: { items: StatusCount[] } | undefined;
    error: unknown;
  };
}

export function useWorkers() {
  return useStatsPerWorker({ query: { refetchInterval: REFRESH } }) as unknown as {
    data: { items: WorkerRow[] } | undefined;
  };
}

export function usePerformance() {
  return useStatsPerformance({ query: { refetchInterval: REFRESH } }) as unknown as {
    data: { performance: Metrics["performance"] } | undefined;
  };
}

export function useHandlerCatalogue() {
  return useHandlers({ query: { staleTime: 60_000, refetchInterval: false } }) as unknown as {
    data: HandlerInfo[] | undefined;
    error: unknown;
    isLoading: boolean;
  };
}

export function useBenchmarkList() {
  return useListBenchmarks({ query: { refetchInterval: REFRESH } }) as unknown as {
    data: { items: BenchmarkRow[] } | undefined;
  };
}

/** Создание задачи с автоматической инвалидацией списков. */
export function useCreateTaskAction(options?: { onSuccess?: (data: unknown) => void }) {
  const client = useQueryClient();
  return useCreateTask({
    mutation: {
      onSuccess: (data) => {
        void client.invalidateQueries();
        options?.onSuccess?.(data);
      },
    },
  });
}

export function useCancelTaskAction() {
  const client = useQueryClient();
  return useCancelTask({
    mutation: {
      onSuccess: () => {
        void client.invalidateQueries();
      },
    },
  });
}

export function useChangePriorityAction() {
  const client = useQueryClient();
  return useChangePriority({
    mutation: {
      onSuccess: () => {
        void client.invalidateQueries({ queryKey: ["/api/tasks"] });
      },
    },
  });
}

export function useCreateBenchmarkAction() {
  const client = useQueryClient();
  return useCreateBenchmark({
    mutation: {
      onSuccess: () => {
        void client.invalidateQueries({ queryKey: ["getListBenchmarks"] });
      },
    },
  });
}

export type { BenchmarkIn, CreateTaskIn, PriorityIn };
