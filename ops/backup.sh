#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_DIR="$(cd "${SCRIPT_DIR}/.." && pwd)"
RETENTION_DAYS="${LIGHTSAIL_BACKUP_RETENTION_DAYS:-14}"
STAMP="$(date -u +%Y%m%dT%H%M%SZ)"
TARGET="/backups/app-${STAMP}.db"

cd "${PROJECT_DIR}"

docker compose exec -T backend test -d /backups || {
  echo "错误：backend 容器未挂载 /backups。请先配置 docker-compose.override.yml。" >&2
  exit 1
}

docker compose exec -T backend python - "${TARGET}" <<'PY'
import sqlite3
import sys

target = sys.argv[1]
source_db = sqlite3.connect("/data/app.db")
backup_db = sqlite3.connect(target)
try:
    source_db.backup(backup_db)
    result = backup_db.execute("PRAGMA integrity_check").fetchone()
    if not result or result[0] != "ok":
        raise RuntimeError(f"备份完整性检查失败: {result}")
finally:
    backup_db.close()
    source_db.close()
print(target)
PY

docker compose exec -T backend find /backups -maxdepth 1 -type f -name 'app-*.db' -mtime "+${RETENTION_DAYS}" -delete
echo "备份完成：${TARGET}（保留 ${RETENTION_DAYS} 天）"
