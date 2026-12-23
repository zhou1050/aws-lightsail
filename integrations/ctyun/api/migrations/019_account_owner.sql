-- 云账号的主账号 ID（各家 identity() 读到的 accountId）：「编辑」里换密钥时比对，换成另一个云账号的密钥就拦下，
-- 不然同步时会把原来那个账号的服务器和平台钥匙从平台里删掉（2026-10-14 用户定）。空字符串 = 还没读到，同步时补
ALTER TABLE cloud_accounts ADD COLUMN IF NOT EXISTS owner_id text NOT NULL DEFAULT '';
