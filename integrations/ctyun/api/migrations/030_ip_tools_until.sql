-- 单独开的功能加到期时间（2026-10-31 用户要：先给客户开 30 天，和承诺书的期限一致）。
-- NULL = 不过期；过了这个时间 hasIpTools / 登录信息都当没开（services/used-ips.ts activeFeatures），后台可以再续
ALTER TABLE users ADD COLUMN IF NOT EXISTS ip_tools_until timestamptz;
-- 已经开了的（19972733178、13019672099）都是 10-31 开的：到 11-30 当天结束
UPDATE users SET ip_tools_until = '2026-11-30 23:59:59+08' WHERE 'ip-tools' = ANY(features) AND ip_tools_until IS NULL;
