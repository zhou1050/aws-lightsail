-- 服务器指纹变了（多半是客户在云控制台重装了系统）时记下新指纹（2026-10-04，services/ssh.ts withKey）。
-- 非空时平台不用钥匙执行，客户在「运维管理」点「我重装过系统，继续使用」后改认这个指纹（platform-key.ts trustNewHost）
ALTER TABLE server_keys ADD COLUMN IF NOT EXISTS new_host_key text NOT NULL DEFAULT '';
