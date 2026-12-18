-- Reconstruct reservations from attempt intervals. Releases precede acquisitions on ties.
WITH events AS (
 SELECT worker,started AS t,slots AS delta FROM attempts
 UNION ALL SELECT worker,ended,-slots FROM attempts WHERE ended IS NOT NULL
), usage AS (
 SELECT worker,sum(delta) OVER(PARTITION BY worker ORDER BY t,delta ROWS UNBOUNDED PRECEDING) used FROM events
) SELECT w.id, w.capacity,max(used) AS peak, max(used)<=w.capacity AS within_capacity
FROM workers w JOIN usage u ON u.worker=w.id GROUP BY w.id,w.capacity ORDER BY w.id;
