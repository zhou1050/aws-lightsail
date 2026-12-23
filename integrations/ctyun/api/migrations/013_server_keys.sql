-- 平台钥匙（2026-10-02 用户采纳，见「平台钥匙方案.md」）：每台服务器一把平台专用 SSH 密钥，平台用它执行运维脚本。
-- 平台不保存客户的任何密码；私钥用 MASTER_KEY 加密。按云账号 + 地域 + 实例 ID 关联（开通时服务器还没同步到 servers 表）
CREATE TABLE IF NOT EXISTS server_keys (
  account_id      text NOT NULL REFERENCES cloud_accounts(id) ON DELETE CASCADE,
  region          text NOT NULL,
  instance_id     text NOT NULL,
  private_key_enc text NOT NULL,
  public_key      text NOT NULL,
  -- keep 保存 / once 用完即删（执行完删除服务器上的公钥和平台私钥）
  mode            text NOT NULL DEFAULT 'keep',
  -- 平台连接的 SSH 端口：开通时放的钥匙走平台专用端口，客户输入密码建立的钥匙走客户登录用的端口
  port            int NOT NULL DEFAULT 22,
  -- 首次连接记下的服务器主机公钥指纹（SHA256），之后对不上就拒绝连接
  host_key        text NOT NULL DEFAULT '',
  created_at      timestamptz NOT NULL DEFAULT now(),
  last_used_at    timestamptz,
  PRIMARY KEY (account_id, region, instance_id)
);
