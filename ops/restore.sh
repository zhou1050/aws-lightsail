#!/usr/bin/env bash
set -euo pipefail

if [[ $# -lt 1 ]]; then
  echo "用法：$0 app-YYYYMMDDTHHMMSSZ.db [--yes]" >&2
  exit 1
fi

BACKUP_NAME="$(basename "$1")"
if [[ "${BACKUP_NAME}" != "$1" || "${BACKUP_NAME}" != app-*.db ]]; then
  echo "错误：只允许恢复 /backups 下名为 app-*.db 的文件。" >&2
  exit 1
fi

if [[ "${2:-}" != "--yes" ]]; then
  read -r -p "将使用 ${BACKUP_NAME} 覆盖当前数据库。输入 RESTORE 继续：" ANSWER
  [[ "${ANSWER}" == "RESTORE" ]] || exit 1
fi

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_DIR="$(cd "${SCRIPT_DIR}/.." && pwd)"
SOURCE="/backups/${BACKUP_NAME}"
cd "${PROJECT_DIR}"

docker compose exec -T backend python - "${SOURCE}" <<'PY'
import sqlite3
import sys

source = sqlite3.connect(f"file:{sys.argv[1]}?mode=ro", uri=True)
try:
    result = source.execute("PRAGMA integrity_check").fetchone()
    if not result or result[0] != "ok":
        raise RuntimeError(f"备份完整性检查失败: {result}")
finally:
    source.close()
PY

START_AGAIN=0
cleanup() {
  if [[ "${START_AGAIN}" == "1" ]]; then
    docker compose up -d backend frontend >/dev/null
  fi
}
trap cleanup EXIT

docker compose stop frontend backend
START_AGAIN=1
docker compose run --rm --no-deps backend python - "${SOURCE}" <<'PY'
import os
import sqlite3
import sys

source_path = sys.argv[1]
target_path = "/data/app.db"
temp_path = "/data/app.restore.db"
for suffix in ("", "-wal", "-shm"):
    try:
        os.remove(temp_path + suffix)
    except FileNotFoundError:
        pass
source = sqlite3.connect(f"file:{source_path}?mode=ro", uri=True)
target = sqlite3.connect(temp_path)
try:
    source.backup(target)
    result = target.execute("PRAGMA integrity_check").fetchone()
    if not result or result[0] != "ok":
        raise RuntimeError(f"恢复文件完整性检查失败: {result}")
finally:
    target.close()
    source.close()
for suffix in ("-wal", "-shm"):
    try:
        os.remove(target_path + suffix)
    except FileNotFoundError:
        pass
os.replace(temp_path, target_path)
PY

docker compose up -d backend frontend
START_AGAIN=0
trap - EXIT
echo "恢复完成：${BACKUP_NAME}"
