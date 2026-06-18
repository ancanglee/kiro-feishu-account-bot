#!/usr/bin/env bash
# 步骤 1/2：创建基础设施（IAM Role + InstanceProfile + DynamoDB 两表），
# 并把 InstanceProfile 绑到你已有的 EC2。在【任意有 aws cli + 凭证】的机器上跑（本机即可）。
#
# 用法：
#   ./provision-infra.sh i-0123456789abcdef0       # 传你的 EC2 实例 ID
#   ./provision-infra.sh                            # 不传则只建栈，最后提示你手动绑
set -euo pipefail
cd "$(dirname "$0")"

STACK_NAME="${STACK_NAME:-kiro-account-bot-infra}"
PROJECT="${PROJECT:-kiro-account-bot}"
AWS_REGION="${AWS_REGION:-$(aws configure get region || echo us-west-2)}"
export AWS_REGION AWS_DEFAULT_REGION="$AWS_REGION"
INSTANCE_ID="${1:-}"

command -v aws >/dev/null || { echo "❌ 需要 aws cli"; exit 1; }
aws sts get-caller-identity >/dev/null 2>&1 || {
  echo "❌ 未检测到 AWS 凭证。本脚本要在【你本机/有凭证处】跑，不是在目标 EC2 上跑。"
  echo "   先 aws configure（或 aws sso login）配好凭证再试。"; exit 1; }

# 传了实例 ID：校验它在当前区域，避免把 DynamoDB 表建错区域（表必须与 EC2 同区域）
if [ -n "$INSTANCE_ID" ]; then
  if ! aws ec2 describe-instances --instance-ids "$INSTANCE_ID" >/dev/null 2>&1; then
    echo "❌ 在区域 ${AWS_REGION} 找不到实例 ${INSTANCE_ID}。"
    echo "   若你的 EC2 在别的区域，请显式指定：AWS_REGION=us-west-2 ./provision-infra.sh ${INSTANCE_ID}"
    exit 1
  fi
fi

echo "==> 部署基础设施栈 ${STACK_NAME}（IAM + DynamoDB，区域 ${AWS_REGION}）…"
aws cloudformation deploy \
  --stack-name "$STACK_NAME" \
  --template-file iam-and-tables.yaml \
  --capabilities CAPABILITY_NAMED_IAM \
  --parameter-overrides ProjectName="$PROJECT"

PROFILE_NAME="$(aws cloudformation describe-stacks --stack-name "$STACK_NAME" \
  --query "Stacks[0].Outputs[?OutputKey=='InstanceProfileName'].OutputValue" --output text)"
echo "    InstanceProfile = $PROFILE_NAME"

if [ -n "$INSTANCE_ID" ]; then
  # 已绑了同名 profile 则跳过；绑了别的 profile 则提示（避免覆盖你的现有 role）
  EXISTING="$(aws ec2 describe-iam-instance-profile-associations \
    --filters "Name=instance-id,Values=$INSTANCE_ID" \
    --query 'IamInstanceProfileAssociations[?State==`associated`].IamInstanceProfile.Arn' \
    --output text 2>/dev/null || true)"
  if [ -n "$EXISTING" ] && [ "$EXISTING" != "None" ]; then
    echo "⚠️  实例 $INSTANCE_ID 已关联 InstanceProfile：$EXISTING"
    echo "    为避免覆盖你现有权限，未自动改绑。若确认要替换，先解绑再重跑，或手动把"
    echo "    本栈策略合并进现有 role。"
  else
    echo "==> 绑定 InstanceProfile 到实例 $INSTANCE_ID …"
    aws ec2 associate-iam-instance-profile \
      --instance-id "$INSTANCE_ID" \
      --iam-instance-profile Name="$PROFILE_NAME" >/dev/null
    echo "    绑定完成（凭证生效可能需 ~1 分钟）。"
  fi
else
  echo ""
  echo "ℹ️  未传实例 ID。请手动把 InstanceProfile 绑到你的 EC2："
  echo "    aws ec2 associate-iam-instance-profile --instance-id <你的实例ID> \\"
  echo "      --iam-instance-profile Name=$PROFILE_NAME"
fi

echo ""
echo "✅ 基础设施就绪。下一步：登录你的 EC2，跑 install-on-ec2.sh（见 docs/EC2-DEPLOY.md）。"
