-- 刚换上的公网 IP（2026-10-20 用户要：更换后的 IP 前面标 NEW，1 小时后消失）：{"公网 IP": 换上的时间（毫秒）}。
-- IP 管理更换成功后写（services/server-ips.ts），同步不动这一列；页面只在 1 小时内显示
ALTER TABLE servers ADD COLUMN IF NOT EXISTS new_ips jsonb NOT NULL DEFAULT '{}'::jsonb;
