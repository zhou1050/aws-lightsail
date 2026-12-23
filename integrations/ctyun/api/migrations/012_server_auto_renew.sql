-- 包年包月服务器是否开了到期自动续费；按量计费或查不到时为 NULL
ALTER TABLE servers ADD COLUMN IF NOT EXISTS auto_renew boolean;
