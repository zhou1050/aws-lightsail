-- 资源池库存（有货 / 售罄 / 没有这类规格），与账号无关，所有客户共用；超过 24 小时自动重新查
CREATE TABLE region_stock (
  provider   text NOT NULL,
  region     text NOT NULL,
  status     text NOT NULL,
  flavor     text NOT NULL DEFAULT '',
  updated_at timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY (provider, region)
);
