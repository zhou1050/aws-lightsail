-- 服务器备注：只存在平台里，同步不会覆盖
ALTER TABLE servers ADD COLUMN IF NOT EXISTS remark text NOT NULL DEFAULT '';
