-- 管理后台（2026-10-18）：登录记录 + 客户最近一次访问的 IP，后台按 IP 查大概位置（services/ip-location.ts，离线库不联网）
CREATE TABLE IF NOT EXISTS login_logs (
  id         bigserial PRIMARY KEY,
  user_id    bigint NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  -- register 注册 / login 密码登录
  kind       text NOT NULL,
  ip         text NOT NULL DEFAULT '',
  user_agent text NOT NULL DEFAULT '',
  created_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS login_logs_user ON login_logs (user_id, created_at DESC);

ALTER TABLE users ADD COLUMN IF NOT EXISTS last_ip text NOT NULL DEFAULT '';

-- 下单记录开始记每台价格：按量是每小时价格，要 4 位小数（和购买页一样）
ALTER TABLE purchases ALTER COLUMN price TYPE numeric(14, 4);

-- 以前没有登录记录：用注册时同意协议的记录和还没过期的会话补上
INSERT INTO login_logs (user_id, kind, ip, user_agent, created_at)
SELECT user_id, 'register', ip, user_agent, created_at FROM agreement_records r
WHERE scene = 'register' AND NOT EXISTS (SELECT 1 FROM login_logs l WHERE l.user_id = r.user_id AND l.kind = 'register');
INSERT INTO login_logs (user_id, kind, ip, user_agent, created_at)
SELECT user_id, 'login', ip, user_agent, created_at FROM sessions
WHERE NOT EXISTS (SELECT 1 FROM login_logs l WHERE l.user_id = sessions.user_id AND l.created_at = sessions.created_at);
UPDATE users u SET last_ip = l.ip
FROM (SELECT DISTINCT ON (user_id) user_id, ip FROM login_logs WHERE ip <> '' ORDER BY user_id, created_at DESC) l
WHERE l.user_id = u.id;
