-- Первая часть задачи, которую воркер может взять.
--
-- Часть со состоянием `queued`, у которой уже есть активная попытка,
-- повторно взять нельзя: активная попытка означает, что часть занята.
-- Такое расхождение состояний бывает после сбоя, и раньше из-за него
-- воркер падал с `UniqueViolation` вместо того, чтобы взять другую часть.
SELECT p.* FROM parts p
WHERE p.job=%s AND p.state='queued'
AND NOT EXISTS (SELECT FROM attempts a WHERE a.part=p.id AND a.outcome='active')
ORDER BY p.ordinal LIMIT 1
