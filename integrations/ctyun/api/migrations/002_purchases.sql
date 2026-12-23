-- 购买服务器的下单记录（不含登录密码），用于对账和排查
CREATE TABLE purchases (
  id           text PRIMARY KEY,
  user_id      bigint NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  account_id   text REFERENCES cloud_accounts(id) ON DELETE SET NULL,
  provider     text NOT NULL,
  spec         jsonb NOT NULL,
  price        numeric(14, 2),
  unit         text NOT NULL DEFAULT 'order',
  status       text NOT NULL,
  instance_ids text[] NOT NULL DEFAULT '{}',
  order_id     text NOT NULL DEFAULT '',
  error        text NOT NULL DEFAULT '',
  created_at   timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX purchases_user_idx ON purchases(user_id, created_at DESC);
