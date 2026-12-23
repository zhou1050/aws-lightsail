-- 管理后台任务失败提醒 + 按云厂商筛选（2026-10-18 用户要）
-- 1. 每台目标记下云厂商：服务器被删了以后也能按云厂商筛出以前的任务
ALTER TABLE task_targets ADD COLUMN IF NOT EXISTS provider text NOT NULL DEFAULT '';
UPDATE task_targets x SET provider = s.provider FROM servers s WHERE s.id = x.server_id AND x.provider = '';
-- 开通服务器（huawei-multi-ip 等）、「Network」（l2tp-socks5-huawei 等）从任务类型看得出是哪家
UPDATE task_targets x SET provider = CASE
    WHEN t.script_id LIKE 'volc%' OR t.script_id LIKE '%-volcengine' THEN 'volcengine'
    WHEN t.script_id LIKE 'huawei%' OR t.script_id LIKE '%-huawei' THEN 'huawei'
    WHEN t.script_id LIKE 'ctyun%' OR t.script_id LIKE '%-ctyun' THEN 'ctyun'
    WHEN t.script_id LIKE 'tencent%' OR t.script_id LIKE '%-tencent' THEN 'tencent'
    ELSE '' END
FROM tasks t WHERE t.id = x.task_id AND x.provider = '';
CREATE INDEX IF NOT EXISTS task_targets_provider ON task_targets (provider, task_id);

-- 2. 失败的任务管理员点过「已知道」就不再提醒；今天之前失败的算已经知道了，免得一上线就提醒一大堆旧的
ALTER TABLE tasks ADD COLUMN IF NOT EXISTS fail_ack boolean NOT NULL DEFAULT false;
UPDATE tasks SET fail_ack = true
WHERE status = 'failed' AND started_at < (date_trunc('day', now() AT TIME ZONE 'Asia/Shanghai') AT TIME ZONE 'Asia/Shanghai');
CREATE INDEX IF NOT EXISTS tasks_failed_unack ON tasks (started_at DESC) WHERE status = 'failed' AND NOT fail_ack;
