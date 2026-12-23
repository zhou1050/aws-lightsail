-- 服务器的全部 IP（主网卡、辅助网卡、虚拟 IP 等）与地域中文名
ALTER TABLE servers ADD COLUMN IF NOT EXISTS region_name text NOT NULL DEFAULT '';
ALTER TABLE servers ADD COLUMN IF NOT EXISTS ips jsonb NOT NULL DEFAULT '[]';
