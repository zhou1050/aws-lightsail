-- 每个资源池上次开通成功用的规格（如天翼云合肥2 → s6.large.2），下次优先用它，售罄了才按顺序换
CREATE TABLE region_flavor (
  provider   text NOT NULL,
  region     text NOT NULL,
  flavor     text NOT NULL,
  updated_at timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY (provider, region)
);
