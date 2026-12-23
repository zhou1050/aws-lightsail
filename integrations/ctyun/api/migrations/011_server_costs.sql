-- 每台服务器本月费用拆分（服务器 / 公网 IP / 硬盘 / 其他），同步时按资源账单归属到服务器；厂商拿不到资源级账单时为 NULL
ALTER TABLE servers ADD COLUMN IF NOT EXISTS month_costs jsonb;
