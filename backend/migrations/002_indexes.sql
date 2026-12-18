-- 002_indexes.sql — индексы для конкурентного доступа и выборки следующей задачи.
-- «До» (только 001) / «после» (001 + 002) планы запроса получения следующей
-- части можно посмотреть через GET /api/stats/explain.

-- Ключевой индекс очереди: отбор кандидатов на захват по состоянию части
-- и порядке задач. Частичный (WHERE status = 'queued') — индекс мал и
-- обновляется только для реально ожидающих частей.
CREATE INDEX IF NOT EXISTS idx_parts_claim_queue
    ON task_parts (status, task_id, idx)
    WHERE status = 'queued';

-- Порядок задач в очереди: приоритет (с учётом старения), затем время создания.
CREATE INDEX IF NOT EXISTS idx_tasks_claim_order
    ON tasks (status, priority DESC, created_at ASC);

-- История попыток по задаче и по воркеру (отчёты, разбор инцидента).
CREATE INDEX IF NOT EXISTS idx_attempts_task_started
    ON attempts (task_id, started_at DESC);
CREATE INDEX IF NOT EXISTS idx_attempts_worker_state
    ON attempts (worker_id, state);

-- Отбор частей, закреплённых за воркером (проверка ёмкости CPU-слотов).
CREATE INDEX IF NOT EXISTS idx_parts_worker_running
    ON task_parts (worker_id)
    WHERE status = 'running';

-- Статистические запросы: состояние задач, активность воркеров.
CREATE INDEX IF NOT EXISTS idx_tasks_status_created
    ON tasks (status, created_at DESC);
CREATE INDEX IF NOT EXISTS idx_tasks_kind
    ON tasks (kind);
CREATE INDEX IF NOT EXISTS idx_tasks_batch
    ON tasks (batch_id)
    WHERE batch_id IS NOT NULL;

-- Восстановление после отказа: поиск «зависших» попыток.
CREATE INDEX IF NOT EXISTS idx_attempts_running
    ON attempts (started_at)
    WHERE state = 'running';

ANALYZE tasks;
ANALYZE task_parts;
ANALYZE attempts;
