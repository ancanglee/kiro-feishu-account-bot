#!/usr/bin/env bash
# Kiro 账号管理平台 — 清理 / 回滚。
#
# 默认：删 CloudFormation 栈 + 清空 artifact 桶。
#       DynamoDB 两张表 DeletionPolicy=Retain，删栈不会删表（保数据）。
#
# 选项：
#   --purge-data   连同 DynamoDB 数据表一并删除（不可恢复！）
#   --delete-key   删除自动创建的 key pair 及本地 .pem
#   --yes          跳过确认
#
# 用法：./teardown.sh [--purge-data] [--delete-key] [--yes]
set -euo pipefail
cd "$(dirname "$0")"

[ -f deploy.config ] && { source deploy.config; } || true
STACK_NAME="${STACK_NAME:-kiro-account-bot}"
AWS_REGION="${AWS_REGION:-$(aws configure get region || echo us-east-1)}"
export AWS_REGION AWS_DEFAULT_REGION="$AWS_REGION"
ACCOUNT_ID="$(aws sts get-caller-identity --query Account --output text)"
ARTIFACT_BUCKET="${ARTIFACT_BUCKET:-kiro-artifacts-${ACCOUNT_ID}-${AWS_REGION}}"

PURGE_DATA=false; DELETE_KEY=false; ASSUME_YES=false
for a in "$@"; do
  case "$a" in
    --purge-data) PURGE_DATA=true ;;
    --delete-key) DELETE_KEY=true ;;
    --yes) ASSUME_YES=true ;;
    *) echo "未知参数: $a"; exit 1 ;;
  esac
done

echo "将清理 栈=$STACK_NAME  区域=$AWS_REGION  artifact桶=$ARTIFACT_BUCKET"
$PURGE_DATA && echo "⚠️  --purge-data：DynamoDB 数据表将被删除（不可恢复）"
$DELETE_KEY && echo "⚠️  --delete-key：key pair ${KEY_PAIR_NAME:-${STACK_NAME}-key} 将被删除"
if ! $ASSUME_YES; then
  read -r -p "确认继续？输入 yes 继续: " ans
  [ "$ans" = "yes" ] || { echo "已取消"; exit 0; }
fi

# 1. 清空 artifact 桶（桶非栈管理，需先空才能删；这里清空内容，桶保留可复用）
if aws s3api head-bucket --bucket "$ARTIFACT_BUCKET" 2>/dev/null; then
  echo "==> 清空 artifact 桶内容…"
  aws s3 rm "s3://$ARTIFACT_BUCKET" --recursive >/dev/null || true
fi

# 2. 删栈（EC2/ALB/VPC/IAM/证书随栈删；DynamoDB 因 Retain 保留）
echo "==> 删除 CloudFormation 栈 $STACK_NAME …"
aws cloudformation delete-stack --stack-name "$STACK_NAME"
echo "    等待删除完成…"
aws cloudformation wait stack-delete-complete --stack-name "$STACK_NAME" || \
  echo "⚠️  等待超时/失败，请到 CloudFormation 控制台查看（可能有 Retain 资源残留提示，属正常）"

# 3. 可选：删数据表
if $PURGE_DATA; then
  for t in kiro-account-mapping kiro-account-mapping-requests; do
    if aws dynamodb describe-table --table-name "$t" >/dev/null 2>&1; then
      echo "==> 删除数据表 $t …"
      aws dynamodb delete-table --table-name "$t" >/dev/null
    fi
  done
fi

# 4. 可选：删 key pair
if $DELETE_KEY; then
  KP="${KEY_PAIR_NAME:-${STACK_NAME}-key}"
  echo "==> 删除 key pair $KP …"
  aws ec2 delete-key-pair --key-name "$KP" >/dev/null 2>&1 || true
  rm -f "${KP}.pem"
fi

echo ""
echo "✅ 清理完成。"
$PURGE_DATA || echo "ℹ️  DynamoDB 数据表已保留。如需彻底删除：./teardown.sh --purge-data --yes"
