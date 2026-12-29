#!/usr/bin/env bash
# Sync local AstrBot Pad runtime configuration (data/pad + data/ops/chat-provider.env)
# to the Windows Docker Desktop NAS volume (zhisuan_wechat_bot_data) and deploy/.env.
#
# Usage:
#   NAS_HOST=43.155.204.215 NAS_PORT=7002 NAS_USER=coco ./scripts/sync_nas_config.sh
#
# Never commit credentials or data/ files to Git.
set -euo pipefail

NAS_HOST="${NAS_HOST:?Set NAS_HOST}"
NAS_PORT="${NAS_PORT:-7002}"
NAS_USER="${NAS_USER:?Set NAS_USER}"
VOLUME_NAME="${NAS_VOLUME:-zhisuan_wechat_bot_data}"
CONTAINER_NAME="${NAS_CONTAINER:-wechat-bot}"
REMOTE_APP_DIR="${NAS_REMOTE_APP_DIR:-zhisuan-services/apps/wechat-bot}"

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
SRC_PAD="$REPO_ROOT/data/pad"
SRC_ENV="$REPO_ROOT/data/ops/chat-provider.env"

if [[ ! -d "$SRC_PAD" ]]; then
  echo "Missing local data directory: $SRC_PAD" >&2
  exit 1
fi

TMP_DIR="$(mktemp -d)"
trap 'rm -rf "$TMP_DIR"' EXIT

STAGE_DIR="$TMP_DIR/pad"
mkdir -p "$STAGE_DIR"

# Copy everything except live SQLite files (we snapshot SQLite online below).
rsync -a \
  --exclude='*.db' \
  --exclude='*.db-wal' \
  --exclude='*.db-shm' \
  --exclude='temp/*' \
  "$SRC_PAD/" "$STAGE_DIR/"

# Take consistent online backups of SQLite databases.
python3 - "$SRC_PAD" "$STAGE_DIR" <<'PY'
import sqlite3, sys
from pathlib import Path

src_root, dst_root = Path(sys.argv[1]), Path(sys.argv[2])
for db_path in src_root.rglob("*.db"):
    rel = db_path.relative_to(src_root)
    out = dst_root / rel
    out.parent.mkdir(parents=True, exist_ok=True)
    with sqlite3.connect(f"file:{db_path}?mode=ro", uri=True) as src, sqlite3.connect(out) as dst:
        src.backup(dst)
    print(f"Snapshotted SQLite DB: {rel}")
PY

ARCHIVE="$TMP_DIR/wechat-bot-data.tar.gz"
tar -C "$STAGE_DIR" -czf "$ARCHIVE" .

SSH_OPTS=(-p "$NAS_PORT" -o StrictHostKeyChecking=accept-new -o ConnectTimeout=15)
SCP_OPTS=(-P "$NAS_PORT" -o StrictHostKeyChecking=accept-new -o ConnectTimeout=15)

echo "Uploading data snapshot to ${NAS_USER}@${NAS_HOST}:${NAS_PORT}..."
ssh "${SSH_OPTS[@]}" "${NAS_USER}@${NAS_HOST}" \
  "powershell -NoProfile -Command \"New-Item -ItemType Directory -Force -Path (Join-Path \$env:USERPROFILE '${REMOTE_APP_DIR}/deploy') | Out-Null\""

scp "${SCP_OPTS[@]}" "$ARCHIVE" "${NAS_USER}@${NAS_HOST}:${REMOTE_APP_DIR}/deploy/wechat-bot-data.tar.gz"

if [[ -f "$SRC_ENV" ]]; then
  scp "${SCP_OPTS[@]}" "$SRC_ENV" "${NAS_USER}@${NAS_HOST}:${REMOTE_APP_DIR}/deploy/.env"
fi

echo "Importing snapshot into Docker volume ${VOLUME_NAME} on NAS..."
ssh "${SSH_OPTS[@]}" "${NAS_USER}@${NAS_HOST}" "powershell -NoProfile -Command \"
\$ErrorActionPreference = 'Stop'
\$deployDir = Join-Path \$env:USERPROFILE '${REMOTE_APP_DIR}\\deploy'
\$archive = Join-Path \$deployDir 'wechat-bot-data.tar.gz'
\$wasRunning = \$false
\$inspected = docker.exe container inspect ${CONTAINER_NAME} 2>\$null
if (\$LASTEXITCODE -eq 0 -and \$inspected) {
  \$state = (\$inspected | Out-String | ConvertFrom-Json)[0].State.Running
  if (\$state) { \$wasRunning = \$true; docker.exe stop ${CONTAINER_NAME} | Out-Null }
}
docker.exe volume create ${VOLUME_NAME} | Out-Null
docker.exe run --rm -v ${VOLUME_NAME}:/target -v \${deployDir}:/src:ro alpine:3.20 sh -c 'find /target -mindepth 1 -delete && tar -xzf /src/wechat-bot-data.tar.gz -C /target && chown -R 1000:1000 /target'
Remove-Item -LiteralPath \$archive -Force -ErrorAction SilentlyContinue
if (\$wasRunning) { docker.exe start ${CONTAINER_NAME} | Out-Null }
Write-Host 'NAS config sync complete.'
\""
