#!/bin/bash
set -euo pipefail
cd "$(dirname "$0")/../.."
home=/root/nodekeeper-preview
install -d -m 700 "$home"
if [ ! -e "$home/preview.env" ]; then
  (umask 077
   python3 - <<'PY' > "$home/preview.env"
import secrets
print("SECRET_KEY="+secrets.token_hex(48))
print("ADMIN_USERNAME=preview")
print("ADMIN_PASSWORD="+secrets.token_urlsafe(20))
print("ENCRYPTION_KEY="+secrets.token_urlsafe(32)+"=")
print("TASK_WORKER_ENABLED=false")
PY
  )
fi
test -s frontend/dist/index.html
stage=$(mktemp -d "$home/build.XXXXXX")
mkdir "$stage/api" "$stage/web"
cp -r backend/app ops/preview/preview.py "$stage/api/"
cp -r frontend/dist "$stage/web/"
sed -i 's|<body>|<body><div style="background:#fff1b8;text-align:center;font:14px/24px sans-serif">8081 独立测试 · 模拟资产 · 外联及任务执行已停用 · 请勿录入真实凭证 · <a href="/assets">体验资产与线路</a></div>|' "$stage/web/dist/index.html"
sed -e 's@http://backend:8000/api/@http://unix:/run/nk/api.sock:/api/@' -e 's/access_log .* timed;/access_log off;/' frontend/nginx.conf > "$stage/web/default.conf"
printf 'FROM aws-lightsail-backend:latest\nCOPY app /app/app\nCOPY preview.py /app/\n' > "$stage/api/Dockerfile"
printf 'FROM aws-lightsail-frontend:latest\nRUN rm -rf /usr/share/nginx/html\nCOPY dist /usr/share/nginx/html\nCOPY default.conf /etc/nginx/conf.d/\n' > "$stage/web/Dockerfile"
docker build --network none -q -t nodekeeper-preview-api:local "$stage/api"
docker build --network none -q -t nodekeeper-preview-web:local "$stage/web"
docker compose -p nodekeeper-preview -f ops/preview/compose.yaml up -d

curl -fsS --retry 12 --retry-delay 1 --retry-all-errors --max-time 3 http://192.168.88.104:8081/api/health
