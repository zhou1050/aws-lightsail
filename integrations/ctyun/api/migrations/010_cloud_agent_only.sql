-- 执行脚本只走云助手（2026-09-30 用户决定）：去掉 SSH 登录凭证，平台不再保存服务器密码
ALTER TABLE servers DROP COLUMN IF EXISTS ssh_user;
ALTER TABLE servers DROP COLUMN IF EXISTS ssh_port;
ALTER TABLE servers DROP COLUMN IF EXISTS ssh_secret_enc;
ALTER TABLE servers DROP COLUMN IF EXISTS ssh_host_key;

-- 云助手需要的授权是否已开通（华为云要开通云运维中心 COC）；未开通时每次同步重试
ALTER TABLE cloud_accounts ADD COLUMN IF NOT EXISTS agent_ready boolean NOT NULL DEFAULT false;
