-- 管理后台数字准确（2026-10-18 用户定）
-- 1. 客户在任务中心点「清空」只对客户隐藏，不再删除，后台的任务次数不会因此变少
ALTER TABLE tasks ADD COLUMN IF NOT EXISTS hidden boolean NOT NULL DEFAULT false;

-- 2. 10-18 之前的下单记录没存价格：从同一次开通任务的配置说明里取整单价格（「包年包月 1 个月 · ¥66.21；…」或「按量计费 · 参考 ¥0.35/小时」），
--    平均到这次开通的每一台。以前华为云不管包年包月都记成 hour，这里一起改对
WITH t AS (
  SELECT t.id, t.user_id, t.started_at, coalesce(t.finished_at, t.started_at + interval '1 day') AS ended_at,
    CASE split_part(t.script_id, '-', 1) WHEN 'volc' THEN 'volcengine' ELSE split_part(t.script_id, '-', 1) END AS provider,
    substring(t.script from '包年包月[^·]*· ¥([0-9]+(\.[0-9]+)?)') AS order_total,
    substring(t.script from '按量计费 · 参考 ¥([0-9]+(\.[0-9]+)?)/小时') AS hour_total,
    (SELECT count(*) FROM task_targets x WHERE x.task_id = t.id) AS n
  FROM tasks t WHERE t.script_id LIKE '%-multi-ip'
), m AS (
  SELECT DISTINCT ON (p.id) p.id, t.n, t.order_total, t.hour_total
  FROM purchases p JOIN t ON t.user_id = p.user_id AND t.provider = p.provider
    AND p.created_at BETWEEN t.started_at AND t.ended_at + interval '1 minute'
  WHERE p.price IS NULL AND t.n > 0 AND coalesce(t.order_total, t.hour_total) IS NOT NULL
  ORDER BY p.id, t.started_at DESC
)
UPDATE purchases p
SET price = round(coalesce(m.order_total, m.hour_total)::numeric / m.n, 4),
    unit = CASE WHEN m.order_total IS NOT NULL THEN 'order' ELSE 'hour' END
FROM m WHERE m.id = p.id;
