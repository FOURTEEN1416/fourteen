#!/usr/bin/env bash
# ═══════════════════════════════════════════════════════════
# 唯一的你 — Remote Build & Restart Script
# ═══════════════════════════════════════════════════════════
# Usage (after code is synced to server):
#   ssh "${DEPLOY_USER:-deploy}@${DEPLOY_HOST:?set DEPLOY_HOST}" \
#     "bash ${APP_DIR:-/opt/ai-girlfriend}/deploy/remote_deploy.sh"
# 安全建议:
#   - 使用专用部署用户（如 deploy）而非 root 进行 SSH 登录
#   - 配置 SSH 密钥认证，禁用 root SSH 登录
#   - 公开仓库勿写死真实生产 IP/账号/端口；部署目标用 DEPLOY_HOST/DEPLOY_USER 注入
#   - 若历史版本曾暴露主机 IP 或凭据，请轮换相关凭据并复查暴露面
# ═══════════════════════════════════════════════════════════

set -euo pipefail

APP_DIR="${APP_DIR:-/opt/ai-girlfriend}"
FRONTEND_DIR="${APP_DIR}/frontend"
# 2026-10-22 修：VENV 此前写死 ${APP_DIR}/.venv，生产实为 .venv-cpu（脚本两连失败）。
# 现支持 VENV 环境变量覆盖，缺省自动探测：.venv 存在用之，否则回落 .venv-cpu。
VENV="${VENV:-${APP_DIR}/.venv}"
if [ ! -d "${VENV}" ] && [ -d "${APP_DIR}/.venv-cpu" ]; then
    VENV="${APP_DIR}/.venv-cpu"
fi

log() {
    echo "[$(date '+%Y-%m-%d %H:%M:%S')] $*"
}

log "=== Remote build & restart started ==="

cd "${APP_DIR}"

log "[1/5] Installing / updating Python package..."
source "${VENV}/bin/activate"
pip install -e "${APP_DIR}"

log "[2/5] Installing frontend dependencies..."
cd "${FRONTEND_DIR}"
npm ci

log "[3/5] Building frontend..."
npm run build

# 时间口径 UTC 迁移必须在冷停状态执行一次（脚本内幂等标记，重复部署直接跳过）。
# 失败即阻断发布：带着旧北京墙钟行上线会让 topic next_at/expires_at 偏 8 小时。
log "[4/5] Applying time-caliber UTC migration (cold stop)..."
systemctl stop ai-girlfriend || true
cd "${APP_DIR}"
if [ -f scripts/migrate_time_columns_to_utc.py ]; then
    python scripts/migrate_time_columns_to_utc.py --apply
else
    # 2026-12-11 代码减半批：迁移脚本已归档到 git tag
    # `archive-tests-scripts-20261211`；生产已在该 tag 前完成迁移，
    # 这里只做存在性守卫，避免部署因脚本缺席而失败。
    log "UTC migration script archived; already applied marker is authoritative."
fi

log "[5/5] Restarting services..."
systemctl restart ai-girlfriend

if nginx -t >/dev/null 2>&1; then
    nginx -s reload
    log "Nginx reloaded."
else
    log "WARNING: nginx config test failed, skipping reload."
fi

log "=== Remote build & restart completed ==="