-- 任务由哪个后端执行：docker（8080）/ dev:<主机名>（局域网测试用的开发版，改代码会自动重启）。
-- 两个后端共用一个数据库，重启时只把自己的进行中任务标成中断（2026-10-02 开发版重启误把 8080 上正在开通的天翼云任务标成中断）
ALTER TABLE tasks ADD COLUMN IF NOT EXISTS runner text NOT NULL DEFAULT '';
