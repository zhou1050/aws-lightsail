-- 用户与会话
CREATE TABLE users (
  id            bigserial PRIMARY KEY,
  phone         text NOT NULL UNIQUE,
  password_hash text NOT NULL,
  level         text NOT NULL DEFAULT 'VIP1',
  created_at    timestamptz NOT NULL DEFAULT now(),
  last_login_at timestamptz NOT NULL DEFAULT now(),
  -- 修改 / 重置密码时更新，用于让旧会话失效
  password_changed_at timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE sessions (
  -- 存 token 的 sha256，数据库泄露也无法直接冒用会话
  id         text PRIMARY KEY,
  user_id    bigint NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  created_at timestamptz NOT NULL DEFAULT now(),
  expires_at timestamptz NOT NULL,
  ip         text NOT NULL DEFAULT '',
  user_agent text NOT NULL DEFAULT ''
);
CREATE INDEX sessions_user_idx ON sessions(user_id);

CREATE TABLE sms_codes (
  id         bigserial PRIMARY KEY,
  phone      text NOT NULL,
  purpose    text NOT NULL,
  code_hash  text NOT NULL,
  ip         text NOT NULL DEFAULT '',
  attempts   int NOT NULL DEFAULT 0,
  used       boolean NOT NULL DEFAULT false,
  created_at timestamptz NOT NULL DEFAULT now(),
  expires_at timestamptz NOT NULL
);
CREATE INDEX sms_codes_phone_idx ON sms_codes(phone, purpose, created_at DESC);
CREATE INDEX sms_codes_ip_idx ON sms_codes(ip, created_at DESC);

-- 云账号（API 密钥）
CREATE TABLE cloud_accounts (
  id              text PRIMARY KEY,
  user_id         bigint NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  provider        text NOT NULL,
  name            text NOT NULL,
  remark          text NOT NULL DEFAULT '',
  key_masked      text NOT NULL,
  -- AES-256-GCM 加密后的 { accessKeyId, accessKeySecret }
  credentials_enc text NOT NULL,
  status          text NOT NULL DEFAULT 'syncing',
  status_message  text NOT NULL DEFAULT '',
  -- 天翼云没有查询余额的 OpenAPI，为 NULL
  balance         numeric(14, 2),
  cost_server     numeric(14, 2) NOT NULL DEFAULT 0,
  cost_eip        numeric(14, 2) NOT NULL DEFAULT 0,
  cost_disk       numeric(14, 2) NOT NULL DEFAULT 0,
  cost_other      numeric(14, 2) NOT NULL DEFAULT 0,
  created_at      timestamptz NOT NULL DEFAULT now(),
  last_sync_at    timestamptz
);
CREATE INDEX cloud_accounts_user_idx ON cloud_accounts(user_id);

-- 云服务器（同步自云厂商）
CREATE TABLE servers (
  id           text PRIMARY KEY,
  user_id      bigint NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  account_id   text NOT NULL REFERENCES cloud_accounts(id) ON DELETE CASCADE,
  provider     text NOT NULL,
  region       text NOT NULL,
  instance_id  text NOT NULL,
  name         text NOT NULL,
  public_ip    text NOT NULL DEFAULT '',
  private_ip   text NOT NULL DEFAULT '',
  os           text NOT NULL DEFAULT '',
  cpu          int NOT NULL DEFAULT 0,
  memory       numeric(8, 2) NOT NULL DEFAULT 0,
  disk         int NOT NULL DEFAULT 0,
  bandwidth    int NOT NULL DEFAULT 0,
  status       text NOT NULL DEFAULT 'unknown',
  charge_type  text NOT NULL DEFAULT 'postpaid',
  expire_at    timestamptz,
  created_at   timestamptz,
  -- 云助手状态：online / offline / unsupported
  agent_status text NOT NULL DEFAULT 'unsupported',
  -- SSH 兜底登录凭证
  ssh_user     text NOT NULL DEFAULT '',
  ssh_port     int NOT NULL DEFAULT 22,
  -- AES-256-GCM 加密后的 { type: 'password' | 'key', secret, passphrase? }
  ssh_secret_enc text NOT NULL DEFAULT '',
  -- 首次连接记录的主机公钥指纹，之后不一致则拒绝连接
  ssh_host_key text NOT NULL DEFAULT '',
  synced_at    timestamptz NOT NULL DEFAULT now(),
  UNIQUE (account_id, region, instance_id)
);
CREATE INDEX servers_user_idx ON servers(user_id);

-- 脚本执行任务
CREATE TABLE tasks (
  id          text PRIMARY KEY,
  user_id     bigint NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  title       text NOT NULL,
  script_id   text NOT NULL,
  params      jsonb NOT NULL DEFAULT '{}',
  script      text NOT NULL,
  status      text NOT NULL DEFAULT 'running',
  started_at  timestamptz NOT NULL DEFAULT now(),
  finished_at timestamptz
);
CREATE INDEX tasks_user_idx ON tasks(user_id, started_at DESC);

CREATE TABLE task_targets (
  task_id     text NOT NULL REFERENCES tasks(id) ON DELETE CASCADE,
  server_id   text NOT NULL,
  server_name text NOT NULL,
  ip          text NOT NULL,
  status      text NOT NULL DEFAULT 'running',
  via         text NOT NULL DEFAULT 'none',
  exit_code   int,
  logs        text[] NOT NULL DEFAULT '{}',
  position    int NOT NULL DEFAULT 0,
  PRIMARY KEY (task_id, server_id)
);
