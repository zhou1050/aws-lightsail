-- 代理商校验按死规矩（2026-10-18 用户定）：每个云账号每天复查一次是不是蛙蛙云名下的代理商客户，记下最近一次核对完的时间
ALTER TABLE cloud_accounts ADD COLUMN IF NOT EXISTS partner_checked_at timestamptz NOT NULL DEFAULT now();
