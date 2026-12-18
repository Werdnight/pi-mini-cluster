-- Следы сценария протокола воркера: его воркеры и их попытки.
--
-- Сценарий проверяет протокол на живом стенде, поэтому в базе остаются
-- строки с идентификаторами `work-test-*`. Для снимка загрузки они лишние:
-- это не воркеры стенда. Попытки удаляются первыми — на них ссылается
-- внешний ключ.
DELETE FROM attempts WHERE worker LIKE 'work-test-%';
DELETE FROM workers WHERE id LIKE 'work-test-%';

-- Воркеры, которых на стенде уже нет: контейнеры пересоздавались, а строки
-- в базе остались. Пульс старше десяти минут — воркера нет: он не может
-- ни взять работу, ни продлить аренду. Попытки удаляются раньше строк, а
-- живая попытка (её ещё можно продлить) оставляет воркера на месте.
DELETE FROM attempts
WHERE outcome <> 'active'
  AND worker IN (SELECT id FROM workers WHERE seen < now() - interval '10 minutes');
DELETE FROM workers
WHERE seen < now() - interval '10 minutes'
  AND NOT EXISTS (SELECT 1 FROM attempts a WHERE a.worker = workers.id);
