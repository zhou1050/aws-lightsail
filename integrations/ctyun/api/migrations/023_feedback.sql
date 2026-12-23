-- 问题反馈（2026-10-18）：客户在控制台提交遇到的问题或建议（不带截图），管理后台查看、回复，客户在「问题反馈」页看到回复
CREATE TABLE IF NOT EXISTS feedback (
  id         bigserial PRIMARY KEY,
  user_id    bigint NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  -- bug 问题 / suggestion 建议
  kind       text NOT NULL,
  content    text NOT NULL,
  -- open 待处理 / done 已处理
  status     text NOT NULL DEFAULT 'open',
  reply      text NOT NULL DEFAULT '',
  replied_at timestamptz,
  -- 客户看过回复的时间，replied_at 比它新就算有新回复（菜单上提示）
  reply_read_at timestamptz,
  created_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS feedback_user ON feedback (user_id, created_at DESC);
CREATE INDEX IF NOT EXISTS feedback_created ON feedback (created_at DESC);
