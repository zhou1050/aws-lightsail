-- 账号实际享受的折扣（同步时通过询价接口算出）：NULL 未查到 / 不支持，10 表示没有折扣
ALTER TABLE cloud_accounts ADD COLUMN discount_rate numeric(4, 2);
ALTER TABLE cloud_accounts ADD COLUMN discount_name text NOT NULL DEFAULT '';
