-- 「Network」执行成功后的连接信息（输出里 S5 / L2 那几行，用 MASTER_KEY 加密）：云服务器卡片上「连接信息」能看、能复制，
-- 清空任务不受影响；重装系统（平台重装、云控制台重装后点「我重装过，继续使用」）后清掉（2026-10-14）
ALTER TABLE servers ADD COLUMN IF NOT EXISTS ws_result_enc text;
ALTER TABLE servers ADD COLUMN IF NOT EXISTS ws_result_at timestamptz;
