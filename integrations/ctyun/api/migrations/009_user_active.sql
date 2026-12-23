-- 最近活跃时间：后台定时同步只同步最近活跃的客户（last_login_at 只在输入密码 / 验证码时更新，「记住登录」的客户不会变）
ALTER TABLE users ADD COLUMN IF NOT EXISTS last_active_at timestamptz NOT NULL DEFAULT now();
