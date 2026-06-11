#!/usr/bin/env bash
# Kiro 账号管理平台 — EC2 一键部署。
#
# 设计：能自动探测的全自动（account/region/IDC/SSO/出口IP/AMI/keypair/bucket/JWT），
# 只有绕不开的（域名、IM 凭证）从 deploy.config 读取。
#
# 用法：
#   cp deploy.config.example deploy.config && vim deploy.config
#   ./deploy.sh
set -euo pipefail

cd "$(dirname "$0")"
ROOT="$(cd .. && pwd)"

# ---------- 0. 加载配置 ----------
[ -f deploy.config ] || { echo "❌ 缺少 deploy.config，请先 cp deploy.config.example deploy.config 并填写"; exit 1; }
# shellcheck disable=SC1091
source deploy.config

need() { command -v "$1" >/dev/null 2>&1 || { echo "❌ 缺少命令: $1"; exit 1; }; }
need aws; need python3; need tar; need curl
command -v npm >/dev/null 2>&1 || echo "⚠️  未找到 npm，将跳过前端构建（仅 API 可用，无 Web 界面）"

[ -n "${DOMAIN_NAME:-}" ] || { echo "❌ deploy.config 必须填 DOMAIN_NAME"; exit 1; }
[ -n "${FEISHU_APP_ID:-}" ] || { echo "❌ deploy.config 必须填 FEISHU_APP_ID"; exit 1; }

# ---------- 1. 自动探测 ----------
echo "==> 探测 AWS 环境…"
ACCOUNT_ID="$(aws sts get-caller-identity --query Account --output text)"
AWS_REGION="${AWS_REGION:-$(aws configure get region || echo us-east-1)}"
export AWS_REGION AWS_DEFAULT_REGION="$AWS_REGION"
STACK_NAME="${STACK_NAME:-kiro-account-bot}"
echo "    Account=$ACCOUNT_ID  Region=$AWS_REGION  Stack=$STACK_NAME"

# 部署者出口 IP（用于 SSH 安全组）
MY_IP="$(curl -s --max-time 10 https://checkip.amazonaws.com || true)"
[ -n "$MY_IP" ] || { echo "❌ 无法探测出口 IP，请检查网络"; exit 1; }
ADMIN_CIDR="${MY_IP}/32"
echo "    出口 IP=$MY_IP（SSH 仅放行此 IP）"

# IDC / SSO（留空则自动探测；探测失败留空，由后端运行时再解析）
if [ -z "${SSO_INSTANCE_ARN:-}" ] || [ -z "${IDENTITY_STORE_ID:-}" ]; then
  echo "==> 探测 IAM Identity Center…"
  SSO_JSON="$(aws sso-admin list-instances --output json 2>/dev/null || echo '{}')"
  SSO_INSTANCE_ARN="${SSO_INSTANCE_ARN:-$(echo "$SSO_JSON" | python3 -c 'import sys,json;d=json.load(sys.stdin);print(d.get("Instances",[{}])[0].get("InstanceArn","")) if d.get("Instances") else print("")' 2>/dev/null || echo "")}"
  IDENTITY_STORE_ID="${IDENTITY_STORE_ID:-$(echo "$SSO_JSON" | python3 -c 'import sys,json;d=json.load(sys.stdin);print(d.get("Instances",[{}])[0].get("IdentityStoreId","")) if d.get("Instances") else print("")' 2>/dev/null || echo "")}"
  echo "    SSO_INSTANCE_ARN=${SSO_INSTANCE_ARN:-(留空，运行时解析)}"
  echo "    IDENTITY_STORE_ID=${IDENTITY_STORE_ID:-(留空，运行时解析)}"
fi

# ---------- 2. Key pair（留空则自动创建）----------
if [ -z "${KEY_PAIR_NAME:-}" ]; then
  KEY_PAIR_NAME="${STACK_NAME}-key"
fi
if ! aws ec2 describe-key-pairs --key-names "$KEY_PAIR_NAME" >/dev/null 2>&1; then
  echo "==> 创建 key pair $KEY_PAIR_NAME → ./${KEY_PAIR_NAME}.pem"
  aws ec2 create-key-pair --key-name "$KEY_PAIR_NAME" \
    --query KeyMaterial --output text > "${KEY_PAIR_NAME}.pem"
  chmod 600 "${KEY_PAIR_NAME}.pem"
else
  echo "==> 复用已有 key pair $KEY_PAIR_NAME"
fi

# ---------- 3. Artifact 桶（留空则自动建）----------
ARTIFACT_BUCKET="${ARTIFACT_BUCKET:-kiro-artifacts-${ACCOUNT_ID}-${AWS_REGION}}"
if ! aws s3api head-bucket --bucket "$ARTIFACT_BUCKET" 2>/dev/null; then
  echo "==> 创建 artifact 桶 $ARTIFACT_BUCKET"
  if [ "$AWS_REGION" = "us-east-1" ]; then
    aws s3api create-bucket --bucket "$ARTIFACT_BUCKET" >/dev/null
  else
    aws s3api create-bucket --bucket "$ARTIFACT_BUCKET" \
      --create-bucket-configuration LocationConstraint="$AWS_REGION" >/dev/null
  fi
  aws s3api put-public-access-block --bucket "$ARTIFACT_BUCKET" \
    --public-access-block-configuration BlockPublicAcls=true,IgnorePublicAcls=true,BlockPublicPolicy=true,RestrictPublicAccess=true >/dev/null
fi

# ---------- 4. 构建前端 + 打包后端 ----------
echo "==> 构建前端…"
# vite.config 已配 outDir=../backend/static（emptyOutDir），build 直接产出到 backend/static。
if command -v npm >/dev/null 2>&1; then
  ( cd "$ROOT/frontend" && npm install --no-audit --no-fund && npm run build )
  [ -f "$ROOT/backend/static/index.html" ] || echo "⚠️  前端构建产物未出现在 backend/static，请检查 npm run build 输出"
fi

echo "==> 打包应用（backend + infra）…"
WORK="$(mktemp -d)"
mkdir -p "$WORK/pkg"
cp -r "$ROOT/backend" "$WORK/pkg/backend"
cp -r "$ROOT/infra" "$WORK/pkg/infra"
# 不打包测试/缓存/虚拟环境
find "$WORK/pkg" -type d -name __pycache__ -prune -exec rm -rf {} + 2>/dev/null || true
rm -rf "$WORK/pkg/backend/tests" "$WORK/pkg/backend/.venv" "$WORK/pkg/backend/.env" 2>/dev/null || true
tar -czf "$WORK/app.tar.gz" -C "$WORK/pkg" .

# ---------- 5. 生成运行配置 app.env ----------
echo "==> 生成运行配置…"
JWT_SECRET="$(python3 -c 'import secrets;print(secrets.token_urlsafe(48))')"
cat > "$WORK/app.env" <<ENV
AWS_REGION=${AWS_REGION}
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
FEISHU_REDIRECT_URI=https://${DOMAIN_NAME}/api/auth/feishu/callback
ADMIN_OPEN_IDS=${ADMIN_OPEN_IDS:-}
WECOM_CORP_ID=${WECOM_CORP_ID:-}
WECOM_AGENT_ID=${WECOM_AGENT_ID:-}
WECOM_SECRET=${WECOM_SECRET:-}
WECOM_TOKEN=${WECOM_TOKEN:-}
WECOM_ENCODING_AES_KEY=${WECOM_ENCODING_AES_KEY:-}
WECOM_REDIRECT_URI=https://${DOMAIN_NAME}/api/auth/wecom/callback
WECOM_ADMIN_USERIDS=${WECOM_ADMIN_USERIDS:-}
JWT_SECRET=${JWT_SECRET}
FRONTEND_URL=https://${DOMAIN_NAME}
ATHENA_DATABASE=${ATHENA_DATABASE:-}
ATHENA_OUTPUT_BUCKET=${ATHENA_OUTPUT_BUCKET:-}
GLUE_TABLE_NAME=${GLUE_TABLE_NAME:-}
ENV

# ---------- 6. 上传产物 ----------
echo "==> 上传产物到 s3://$ARTIFACT_BUCKET …"
aws s3 cp "$WORK/app.tar.gz" "s3://$ARTIFACT_BUCKET/artifacts/app.tar.gz" >/dev/null
aws s3 cp "$WORK/app.env" "s3://$ARTIFACT_BUCKET/artifacts/app.env" >/dev/null
rm -rf "$WORK"

# ---------- 7. 部署 CloudFormation ----------
echo "==> 部署 CloudFormation 栈 $STACK_NAME（首次约 5-8 分钟，含证书校验）…"
aws cloudformation deploy \
  --stack-name "$STACK_NAME" \
  --template-file cloudformation.yaml \
  --capabilities CAPABILITY_NAMED_IAM \
  --parameter-overrides \
    ProjectName="$STACK_NAME" \
    InstanceType="${INSTANCE_TYPE:-t3.small}" \
    KeyPairName="$KEY_PAIR_NAME" \
    AdminCidr="$ADMIN_CIDR" \
    DomainName="$DOMAIN_NAME" \
    HostedZoneId="${HOSTED_ZONE_ID:-}" \
    ArtifactBucket="$ARTIFACT_BUCKET"

# ---------- 8. 输出 ----------
echo ""
echo "============================================================"
echo "✅ 部署完成。关键信息（也可 aws cloudformation describe-stacks 查看）："
aws cloudformation describe-stacks --stack-name "$STACK_NAME" \
  --query 'Stacks[0].Outputs[].[OutputKey,OutputValue]' --output table

if [ -z "${HOSTED_ZONE_ID:-}" ]; then
  echo ""
  echo "⚠️  域名不在 Route53（HOSTED_ZONE_ID 留空）：你需要手动两步——"
  echo "   1) 证书 DNS 校验：到 ACM 控制台复制 CNAME 校验记录，加到你的 DNS 解析商"
  echo "   2) 把 ${DOMAIN_NAME} CNAME 到上表的 AlbDnsName"
  echo "   （证书未校验前 HTTPS 不可用，栈可能停在 CREATE_IN_PROGRESS 等待校验）"
fi
echo ""
echo "下一步：把上表的 FeishuRedirectUri / WecomCallbackUrl 填到对应 IM 后台。"
echo "详见 docs/EC2-DEPLOY.md。"
echo "============================================================"
