-- 代理商校验（2026-10-03，services/partner.ts）：添加 / 更换密钥时核对云账号是否绑定了本平台为代理商。
-- ok 名下客户；pending 校验服务暂时不可用，先放行、同步时补查；rejected 补查不通过，不能购买和管理服务器。
-- 已有账号按 ok 处理（用户定：只在添加 / 更换密钥时查）
ALTER TABLE cloud_accounts ADD COLUMN IF NOT EXISTS partner_status text NOT NULL DEFAULT 'ok';
