-- 价格库：同样的配置询过一次就记下来，之后直接用，不再每次调用云厂商询价接口
CREATE TABLE price_book (
  key        text PRIMARY KEY,
  quote      jsonb NOT NULL,
  updated_at timestamptz NOT NULL DEFAULT now()
);
