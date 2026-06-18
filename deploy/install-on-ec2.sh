#!/usr/bin/env bash
# 步骤 2/2：在【你已有的 EC2】上安装并启动应用。
#
# 前提：
#   1) 已跑过 provision-infra.sh，且 InstanceProfile 已绑到本机（应用靠它调 AWS，无 AK/SK）
#   2) 本仓库已 clone 到本机（git clone 你的 fork），并已 cd 到仓库根
#   3) 已 cp deploy/deploy.config.example deploy/deploy.config 并填好（IM 凭证等）
#
# 用法（在 EC2 上，仓库根目录）：
#   sudo bash deploy/install-on-ec2.sh
#
# 应用监听 127.0.0.1:8000（或 0.0.0.0:8000）。HTTPS 由你现有 ALB/网关终结后转发到 8000。
set -euo pipefail

# 定位仓库根（本脚本在 deploy/ 下）
SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
ROOT="$(cd "$SCRIPT_DIR/.." && pwd)"
cd "$ROOT"

[ "$(id -u)" = "0" ] || { echo "❌ 请用 sudo 运行（需装依赖、写 systemd）"; exit 1; }
[ -f deploy/deploy.config ] || { echo "❌ 缺少 deploy/deploy.config，请先 cp deploy/deploy.config.example deploy/deploy.config 并填写"; exit 1; }
# shellcheck disable=SC1091
source deploy/deploy.config

# PUBLIC_BASE_URL = 你自己的域名（不是 ALB 地址）。最终用户访问它；ALB 由 setup-alb.sh 之后建。
[ -n "${PUBLIC_BASE_URL:-}" ] || { echo "❌ deploy.config 必须填 PUBLIC_BASE_URL（你的 https 域名，如 https://your-domain.example.com）"; exit 1; }
case "$PUBLIC_BASE_URL" in
  *kiro.example.com*) echo "❌ PUBLIC_BASE_URL 还是示例占位值，请改成你的真实域名再重跑"; exit 1 ;;
esac

# 飞书 / 企业微信：至少启用一个即可（不强制两者）。占位值视为未填。
FEISHU_ON=false; WECOM_ON=false
case "${FEISHU_APP_ID:-}" in "" | cli_xxxx*) ;; *) FEISHU_ON=true ;; esac
if [ -n "${WECOM_CORP_ID:-}" ] && [ -n "${WECOM_AGENT_ID:-}" ] && [ -n "${WECOM_SECRET:-}" ] \
   && [ -n "${WECOM_TOKEN:-}" ] && [ -n "${WECOM_ENCODING_AES_KEY:-}" ]; then WECOM_ON=true; fi
if ! $FEISHU_ON && ! $WECOM_ON; then
  echo "❌ 飞书和企业微信至少要启用一个："
  echo "   - 飞书：填 FEISHU_APP_ID / FEISHU_APP_SECRET / ADMIN_OPEN_IDS"
  echo "   - 企业微信：填齐 WECOM_CORP_ID/AGENT_ID/SECRET/TOKEN/ENCODING_AES_KEY/ADMIN_USERIDS"
  exit 1
fi
$FEISHU_ON && echo "    渠道：飞书 已启用"
$WECOM_ON  && echo "    渠道：企业微信 已启用"

APP_DIR=/opt/kiro
SVC_USER=kiro

# ---------- 1. 系统依赖 ----------
echo "==> 安装系统依赖（python3.11 / pip / nodejs）…"
if command -v dnf >/dev/null 2>&1; then
  dnf install -y python3.11 python3.11-pip nodejs npm tar gzip >/dev/null
elif command -v apt-get >/dev/null 2>&1; then
  apt-get update -y >/dev/null && apt-get install -y python3 python3-venv python3-pip nodejs npm tar gzip >/dev/null
else
  echo "❌ 未识别的包管理器（非 dnf/apt），请手动装 python3.11 + nodejs"; exit 1
fi
PYTHON="$(command -v python3.11 || command -v python3)"

# ---------- 2. 应用用户 + 目录 ----------
id -u "$SVC_USER" &>/dev/null || useradd -m -s /bin/bash "$SVC_USER"
install -d -o "$SVC_USER" -g "$SVC_USER" "$APP_DIR"

# ---------- 3. 拷贝代码（backend + infra）----------
echo "==> 部署代码到 $APP_DIR …"
rm -rf "$APP_DIR/backend" "$APP_DIR/infra"
cp -r "$ROOT/backend" "$APP_DIR/backend"
cp -r "$ROOT/infra" "$APP_DIR/infra"
find "$APP_DIR" -type d -name __pycache__ -prune -exec rm -rf {} + 2>/dev/null || true
rm -rf "$APP_DIR/backend/tests" "$APP_DIR/backend/.env" 2>/dev/null || true

# ---------- 4. 构建前端 → backend/static ----------
if [ -d "$ROOT/frontend" ] && command -v npm >/dev/null 2>&1; then
  echo "==> 构建前端…"
  ( cd "$ROOT/frontend" && npm install --no-audit --no-fund && npm run build )
  # vite.config 输出到 ../backend/static；拷进部署目录
  [ -d "$ROOT/backend/static" ] && cp -r "$ROOT/backend/static" "$APP_DIR/backend/static"
fi

# ---------- 5. Python venv + 依赖 ----------
echo "==> 安装 Python 依赖…"
"$PYTHON" -m venv "$APP_DIR/venv"
"$APP_DIR/venv/bin/pip" install --upgrade pip >/dev/null
"$APP_DIR/venv/bin/pip" install -r "$APP_DIR/backend/requirements.txt"

# ---------- 6. 生成运行配置 app.env ----------
echo "==> 生成运行配置…"
JWT_SECRET="$("$PYTHON" -c 'import secrets;print(secrets.token_urlsafe(48))')"
# region 解析：① deploy.config 的 AWS_REGION ② IMDSv2 元数据（先取 token，兼容默认 IMDSv2）
#              ③ EC2 上 aws cli 配置 ④ 兜底 us-west-2。绝不留空（空会导致 dynamodb..amazonaws.com）。
detect_region() {
  if [ -n "${AWS_REGION:-}" ]; then printf '%s' "$AWS_REGION"; return; fi
  local tok r
  tok="$(curl -s --max-time 3 -X PUT http://169.254.169.254/latest/api/token \
        -H 'X-aws-ec2-metadata-token-ttl-seconds: 300' 2>/dev/null || true)"
  if [ -n "$tok" ]; then
    r="$(curl -s --max-time 3 -H "X-aws-ec2-metadata-token: $tok" \
        http://169.254.169.254/latest/meta-data/placement/region 2>/dev/null || true)"
  fi
  [ -n "${r:-}" ] || r="$(aws configure get region 2>/dev/null || true)"
  [ -n "$r" ] || r="us-west-2"
  printf '%s' "$r"
}
REGION="$(detect_region)"
echo "    AWS_REGION=${REGION}"
cat > "$APP_DIR/app.env" <<ENV
AWS_REGION=${REGION}
IDENTITY_STORE_ID=${IDENTITY_STORE_ID:-}
SSO_INSTANCE_ARN=${SSO_INSTANCE_ARN:-}
KIRO_SIGN_IN_URL=${KIRO_SIGN_IN_URL:-}
KIRO_GROUP_NAME=${KIRO_GROUP_NAME:-Q}
MAPPING_TABLE_NAME=kiro-account-mapping
MAPPING_GSI_NAME=feishu_open_id-index
MAPPING_PLATFORM_GSI_NAME=platform_user_id-index
DEFAULT_ACCOUNT_QUOTA=${DEFAULT_ACCOUNT_QUOTA:-2}
FEISHU_APP_ID=${FEISHU_APP_ID}
FEISHU_APP_SECRET=${FEISHU_APP_SECRET}
FEISHU_REDIRECT_URI=${PUBLIC_BASE_URL}/api/auth/feishu/callback
ADMIN_OPEN_IDS=${ADMIN_OPEN_IDS:-}
WECOM_CORP_ID=${WECOM_CORP_ID:-}
WECOM_AGENT_ID=${WECOM_AGENT_ID:-}
WECOM_SECRET=${WECOM_SECRET:-}
WECOM_TOKEN=${WECOM_TOKEN:-}
WECOM_ENCODING_AES_KEY=${WECOM_ENCODING_AES_KEY:-}
WECOM_REDIRECT_URI=${PUBLIC_BASE_URL}/api/auth/wecom/callback
WECOM_ADMIN_USERIDS=${WECOM_ADMIN_USERIDS:-}
JWT_SECRET=${JWT_SECRET}
FRONTEND_URL=${PUBLIC_BASE_URL}
ATHENA_DATABASE=${ATHENA_DATABASE:-}
ATHENA_OUTPUT_BUCKET=${ATHENA_OUTPUT_BUCKET:-}
GLUE_TABLE_NAME=${GLUE_TABLE_NAME:-}
ENV
chmod 600 "$APP_DIR/app.env"
chown -R "$SVC_USER:$SVC_USER" "$APP_DIR"

# ---------- 7. 建 DynamoDB 表（幂等；表已由栈建好则跳过）----------
echo "==> 确保 DynamoDB 表存在…"
sudo -u "$SVC_USER" env $(grep -v '^#' "$APP_DIR/app.env" | xargs) \
  "$APP_DIR/venv/bin/python" "$APP_DIR/infra/create_table.py" || \
  echo "    （表已存在或由 CFN 管理，跳过）"

# ---------- 8. systemd 服务 ----------
echo "==> 配置 systemd 服务…"
cat >/etc/systemd/system/kiro.service <<UNIT
[Unit]
Description=Kiro Account Bot
After=network-online.target
Wants=network-online.target
[Service]
User=${SVC_USER}
WorkingDirectory=${APP_DIR}/backend
EnvironmentFile=${APP_DIR}/app.env
ExecStart=${APP_DIR}/venv/bin/uvicorn app.main:app --host 0.0.0.0 --port 8000
Restart=always
RestartSec=5
[Install]
WantedBy=multi-user.target
UNIT

systemctl daemon-reload
systemctl enable --now kiro.service
sleep 2
systemctl --no-pager status kiro.service | head -6 || true

echo ""
echo "============================================================"
echo "✅ 安装完成。应用监听 0.0.0.0:8000。"
echo "   本机自检： curl -s localhost:8000/api/health"
echo ""
echo "   把你的 ALB/网关 HTTPS(443) 转发到 本实例:8000（目标组健康检查路径 /api/health）。"
echo "   回填 IM 后台的回调 URL（基于 PUBLIC_BASE_URL=${PUBLIC_BASE_URL}）："
echo "     飞书重定向： ${PUBLIC_BASE_URL}/api/auth/feishu/callback"
echo "     企业微信回调：${PUBLIC_BASE_URL}/api/wecom/callback"
echo "     企业微信OAuth：${PUBLIC_BASE_URL}/api/auth/wecom/callback"
echo "   日志： journalctl -u kiro -f"
echo "============================================================"
