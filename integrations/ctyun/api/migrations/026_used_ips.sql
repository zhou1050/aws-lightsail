-- 旧 IP 库（2026-10-20 用户定：客户每次更换都要换到这个云账号没用过的公网 IP）。
-- 按云主账号记（cloud_accounts.owner_id，没读到时用 acc:<平台云账号 ID>），客户删了密钥再加回来也还在。
-- 同步看到的、开通拿到的、更换换下来的和换上去的公网 IP 都记进来，永久保存
CREATE TABLE IF NOT EXISTS used_ips (
  provider   text NOT NULL,
  owner      text NOT NULL,
  ip         text NOT NULL,
  region     text NOT NULL DEFAULT '',
  first_seen timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY (provider, owner, ip)
);

-- 现有服务器上的公网 IP
INSERT INTO used_ips (provider, owner, ip, region)
SELECT a.provider, COALESCE(NULLIF(a.owner_id, ''), 'acc:' || a.id), x->>'publicIp', s.region
FROM servers s
JOIN cloud_accounts a ON a.id = s.account_id
CROSS JOIN LATERAL jsonb_array_elements(COALESCE(s.ips, '[]'::jsonb)) x
WHERE COALESCE(x->>'publicIp', '') <> ''
ON CONFLICT DO NOTHING;

INSERT INTO used_ips (provider, owner, ip, region)
SELECT a.provider, COALESCE(NULLIF(a.owner_id, ''), 'acc:' || a.id), s.public_ip, s.region
FROM servers s JOIN cloud_accounts a ON a.id = s.account_id
WHERE s.public_ip ~ '^\d+\.\d+\.\d+\.\d+$'
ON CONFLICT DO NOTHING;

-- 以前在平台上更换 / 释放过的（任务日志「已更换：A → B」「已释放：A」，服务器还在的才知道是哪个账号）
INSERT INTO used_ips (provider, owner, ip, region, first_seen)
SELECT a.provider, COALESCE(NULLIF(a.owner_id, ''), 'acc:' || a.id), m.ip, s.region, t.started_at
FROM task_targets tt
JOIN tasks t ON t.id = tt.task_id
JOIN servers s ON s.id = tt.server_id
JOIN cloud_accounts a ON a.id = s.account_id
CROSS JOIN LATERAL unnest(tt.logs) l(line)
CROSS JOIN LATERAL (
  SELECT (regexp_matches(l.line, '(\d{1,3}(?:\.\d{1,3}){3})', 'g'))[1] AS ip
) m
WHERE t.script_id IN ('ip-replace', 'ip-release', 'ip-add') AND l.line ~ '已(更换|释放|添加)：'
ON CONFLICT DO NOTHING;
