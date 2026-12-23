-- 单独给某个客户开的功能（2026-10-31 用户要）：管理后台客户详情里开关。目前只有 'ip-tools'（批量更换服务器 IP + IP 黑名单），管理员不用开也能用
ALTER TABLE users ADD COLUMN IF NOT EXISTS features text[] NOT NULL DEFAULT '{}';

-- IP 黑名单（按平台客户记，不分云账号）：在平台上更换下来的原公网 IP（source = 'replace'）、释放掉的（'release'）自动进来，
-- 客户也可以自己加（'manual'）；进来 30 天后自动移出（services/used-ips.ts BLACKLIST_DAYS，按 created_at 算，同一个 IP 再进来重新计时）。
-- 开了 ip-tools 的客户更换 IP 时避开这里的 IP。provider 为 '' 的手动条目四家都避开
CREATE TABLE IF NOT EXISTS ip_blacklist (
  user_id     bigint NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  ip          text NOT NULL,
  provider    text NOT NULL DEFAULT '',
  region      text NOT NULL DEFAULT '',
  source      text NOT NULL DEFAULT 'replace',
  -- 原来在哪台服务器上（「云厂商-地区」+ 名称），换成了哪个 IP
  server_name text NOT NULL DEFAULT '',
  new_ip      text NOT NULL DEFAULT '',
  note        text NOT NULL DEFAULT '',
  created_at  timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY (user_id, ip)
);

-- 补最近 30 天在平台上更换 / 释放的（任务日志「已更换：A → B」「已释放：A」）
INSERT INTO ip_blacklist (user_id, ip, provider, region, source, server_name, new_ip, created_at)
SELECT DISTINCT ON (t.user_id, m[1]) t.user_id, m[1], tt.provider, COALESCE(s.region, ''),
  CASE WHEN l.line ~ '已更换：' THEN 'replace' ELSE 'release' END, tt.server_name, COALESCE(m[2], ''), COALESCE(t.finished_at, t.started_at)
FROM task_targets tt
JOIN tasks t ON t.id = tt.task_id
LEFT JOIN servers s ON s.id = tt.server_id
CROSS JOIN LATERAL unnest(tt.logs) l(line)
CROSS JOIN LATERAL regexp_match(l.line, '已(?:更换|释放)：(\d{1,3}(?:\.\d{1,3}){3})(?: → (\d{1,3}(?:\.\d{1,3}){3}))?') m
WHERE t.script_id IN ('ip-replace', 'ip-release') AND t.started_at > now() - interval '30 days' AND m IS NOT NULL
ORDER BY t.user_id, m[1], t.started_at DESC
ON CONFLICT DO NOTHING;
