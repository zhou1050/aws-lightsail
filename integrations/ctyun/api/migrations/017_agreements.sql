-- 用户协议 / 隐私政策 / 免责声明的同意记录（2026-10-12）：注册、协议改版后重新同意、购买服务器、执行脚本时客户勾选同意，记下谁、哪一版、什么场景、IP
-- 客户最近一次同意的协议版本（注册、重新同意时更新），和 src/types.ts 的 AGREEMENT_VERSION 对不上时控制台要求重新勾选
ALTER TABLE users ADD COLUMN IF NOT EXISTS agreed_version text NOT NULL DEFAULT '';

CREATE TABLE IF NOT EXISTS agreement_records (
  id         bigserial PRIMARY KEY,
  user_id    bigint NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  version    text NOT NULL,
  -- register 注册 / update 协议改版后重新同意 / purchase 购买服务器 / script 执行脚本
  scene      text NOT NULL,
  -- 这次勾选的文件：terms 用户协议、privacy 隐私政策、disclaimer 免责声明，逗号分隔
  docs       text NOT NULL,
  ip         text NOT NULL DEFAULT '',
  user_agent text NOT NULL DEFAULT '',
  created_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS agreement_records_user ON agreement_records (user_id, created_at DESC);
