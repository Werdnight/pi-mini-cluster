-- 001_init.sql — модель данных: воркеры, задачи, части, попытки, результаты.
-- Уровень 3: связи, ограничения, ключи. Значения, заведомо некорректные
-- (отрицательное число точек, нулевой слот), исключаются CHECK-ограничениями.

CREATE EXTENSION IF NOT EXISTS pgcrypto;

-- ---------------------------------------------------------------- воркеры
CREATE TABLE workers (
    id              TEXT PRIMARY KEY,
    host            TEXT NOT NULL,
    pid             INTEGER NOT NULL,
    cpu_slots       INTEGER NOT NULL CHECK (cpu_slots > 0),
    concurrency     INTEGER NOT NULL CHECK (concurrency > 0),
    status          TEXT NOT NULL DEFAULT 'starting'
                    CHECK (status IN ('starting', 'idle', 'busy', 'stopped', 'lost')),
    last_heartbeat  TIMESTAMPTZ NOT NULL DEFAULT now(),
    started_at      TIMESTAMPTZ NOT NULL DEFAULT now(),
    stopped_at      TIMESTAMPTZ
);
COMMENT ON TABLE workers IS 'Обработчики кластера: ёмкость CPU-слотов и heartbeat';

-- ---------------------------------------------------------------- задачи
CREATE TABLE tasks (
    id                  UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    kind                TEXT NOT NULL,
    title               TEXT NOT NULL DEFAULT '',
    payload             JSONB NOT NULL,
    status              TEXT NOT NULL DEFAULT 'queued'
                        CHECK (status IN ('queued', 'running', 'cancelling',
                                          'completed', 'failed', 'canceled')),
    priority            INTEGER NOT NULL DEFAULT 0 CHECK (priority BETWEEN -10 AND 10),
    cpu_slots           INTEGER NOT NULL DEFAULT 1 CHECK (cpu_slots > 0),
    attempt_limit       INTEGER NOT NULL DEFAULT 3 CHECK (attempt_limit > 0),
    part_count          INTEGER NOT NULL DEFAULT 1 CHECK (part_count >= 1),
    chunk_points        INTEGER CHECK (chunk_points IS NULL OR chunk_points > 0),
    split_seed          BIGINT,
    batch_id            UUID,
    total_hits          BIGINT,
    total_points        BIGINT,
    result              JSONB,
    error               TEXT,
    cancel_requested_at TIMESTAMPTZ,
    created_at          TIMESTAMPTZ NOT NULL DEFAULT now(),
    started_at          TIMESTAMPTZ,
    finished_at         TIMESTAMPTZ,
    updated_at          TIMESTAMPTZ NOT NULL DEFAULT now()
);
COMMENT ON TABLE tasks IS 'Задачи кластера (параметры, состояние, итог)';
COMMENT ON COLUMN tasks.split_seed IS 'Базовый seed разбиения — обеспечивает воспроизводимость';
COMMENT ON COLUMN tasks.chunk_points IS 'Параметры разбиения: размер части в точках';

-- ---------------------------------------------------------------- части
-- Уровень 5: большая задача делится на части, итог = сумма metric при
-- суммарном weight. Повторная обработка части не попадает в итог дважды:
-- итоговые агрегаты всегда пересчитываются из task_parts, а не накапливаются.
CREATE TABLE task_parts (
    id           UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    task_id      UUID NOT NULL REFERENCES tasks (id) ON DELETE CASCADE,
    idx          INTEGER NOT NULL CHECK (idx >= 0),
    seed         BIGINT NOT NULL,
    points       BIGINT NOT NULL CHECK (points > 0),
    params       JSONB NOT NULL DEFAULT '{}'::jsonb,
    metric       BIGINT,
    weight       BIGINT CHECK (weight IS NULL OR weight >= 0),
    detail       JSONB,
    status       TEXT NOT NULL DEFAULT 'queued'
                 CHECK (status IN ('queued', 'running', 'done', 'failed', 'canceled')),
    worker_id    TEXT REFERENCES workers (id) ON DELETE SET NULL,
    attempt_id   UUID,
    retries      INTEGER NOT NULL DEFAULT 0 CHECK (retries >= 0),
    cpu_slots    INTEGER NOT NULL DEFAULT 1 CHECK (cpu_slots > 0),
    error        TEXT,
    started_at   TIMESTAMPTZ,
    finished_at  TIMESTAMPTZ,
    UNIQUE (task_id, idx)
);
COMMENT ON TABLE task_parts IS 'Детерминированные части задачи (seed, объём, состояние)';

-- ---------------------------------------------------------------- попытки
-- История попыток: каждая фиксируется со своим исходом (уровень 4).
CREATE TABLE attempts (
    id           UUID PRIMARY KEY,
    task_id      UUID NOT NULL REFERENCES tasks (id) ON DELETE CASCADE,
    part_id      UUID REFERENCES task_parts (id) ON DELETE CASCADE,
    worker_id    TEXT REFERENCES workers (id) ON DELETE SET NULL,
    attempt_no   INTEGER NOT NULL CHECK (attempt_no > 0),
    state        TEXT NOT NULL
                 CHECK (state IN ('running', 'succeeded', 'failed', 'lost', 'stale', 'canceled')),
    error        TEXT,
    started_at   TIMESTAMPTZ NOT NULL DEFAULT now(),
    finished_at  TIMESTAMPTZ,
    duration_ms  INTEGER CHECK (duration_ms IS NULL OR duration_ms >= 0)
);
COMMENT ON TABLE attempts IS 'История попыток выполнения частей и их исходов';

-- ---------------------------------------------------------------- результаты
-- PK по task_id гарантирует: итог у задачи только один (уровень 4:
-- повторная фиксация устаревшей попыткой исключена на уровне БД).
CREATE TABLE results (
    task_id     UUID PRIMARY KEY REFERENCES tasks (id) ON DELETE CASCADE,
    attempt_id  UUID NOT NULL,
    metric      BIGINT NOT NULL,
    weight      BIGINT NOT NULL CHECK (weight > 0),
    value       DOUBLE PRECISION NOT NULL,
    computed_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
COMMENT ON TABLE results IS 'Единственный итоговый результат задачи';
