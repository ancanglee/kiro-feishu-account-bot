#!/usr/bin/env bash
# 清理基础设施。在有 aws cli 的机器上跑。
#   - ALB 栈（kiro-account-bot-alb）：删 ALB/目标组/监听器/ALB-SG，并移除 EC2-SG 上的 8000 放行规则
#   - infra 栈（kiro-account-bot-infra）：删 IAM Role + InstanceProfile；DynamoDB 两表 Retain（保数据）
# 注意：应用进程（systemd kiro）在 EC2 上，需另在 EC2 上停（见末尾提示）。
#       ACM 证书由 setup-alb.sh 用 CLI 申请（不在栈内），默认保留；如需删见末尾提示。
#
# 选项：
#   --instance-id i-xxxx   先从该 EC2 解绑 InstanceProfile（删 infra 栈前置）
#   --purge-data           连同 DynamoDB 数据表一并删除（不可恢复！）
#   --yes                  跳过确认
#
# 用法：./teardown.sh [--instance-id i-xxxx] [--purge-data] [--yes]
set -euo pipefail
cd "$(dirname "$0")"

[ -f deploy.config ] && source deploy.config || true
STACK_NAME="${STACK_NAME:-kiro-account-bot-infra}"
ALB_STACK_NAME="${ALB_STACK_NAME:-kiro-account-bot-alb}"
PROJECT="${PROJECT:-kiro-account-bot}"
AWS_REGION="${AWS_REGION:-$(aws configure get region || echo us-west-2)}"
export AWS_REGION AWS_DEFAULT_REGION="$AWS_REGION"

PURGE_DATA=false; ASSUME_YES=false; INSTANCE_ID=""
while [ $# -gt 0 ]; do
  case "$1" in
    --instance-id) INSTANCE_ID="$2"; shift 2 ;;
    --purge-data) PURGE_DATA=true; shift ;;
    --yes) ASSUME_YES=true; shift ;;
    *) echo "未知参数: $1"; exit 1 ;;
  esac
done

echo "将清理 栈=$STACK_NAME  区域=$AWS_REGION"
$PURGE_DATA && echo "⚠️  --purge-data：DynamoDB 数据表将被删除（不可恢复）"
if ! $ASSUME_YES; then
  read -r -p "确认继续？输入 yes 继续: " ans
  [ "$ans" = "yes" ] || { echo "已取消"; exit 0; }
fi

# 1. 先删 ALB 栈（移除 ALB + EC2-SG 上的 8000 放行规则）
if aws cloudformation describe-stacks --stack-name "$ALB_STACK_NAME" >/dev/null 2>&1; then
  echo "==> 删除 ALB 栈 $ALB_STACK_NAME …"
  aws cloudformation delete-stack --stack-name "$ALB_STACK_NAME"
  aws cloudformation wait stack-delete-complete --stack-name "$ALB_STACK_NAME" || \
    echo "⚠️  ALB 栈删除等待超时/失败，请到控制台查看"
fi

# 2. 解绑 InstanceProfile（若指定了实例）——否则删 infra 栈会因 profile 在用而失败
if [ -n "$INSTANCE_ID" ]; then
  ASSOC="$(aws ec2 describe-iam-instance-profile-associations \
    --filters "Name=instance-id,Values=$INSTANCE_ID" \
    --query 'IamInstanceProfileAssociations[?State==`associated`].AssociationId' \
    --output text 2>/dev/null || true)"
  if [ -n "$ASSOC" ] && [ "$ASSOC" != "None" ]; then
    echo "==> 从实例 ${INSTANCE_ID} 解绑 InstanceProfile（${ASSOC}）…"
    aws ec2 disassociate-iam-instance-profile --association-id "$ASSOC" >/dev/null || true
  fi
fi

# 3. 删 infra 栈（IAM + Profile 随栈删；DynamoDB 因 Retain 保留）
echo "==> 删除基础设施栈 $STACK_NAME …"
aws cloudformation delete-stack --stack-name "$STACK_NAME"
aws cloudformation wait stack-delete-complete --stack-name "$STACK_NAME" || \
  echo "⚠️  等待超时/失败，请到 CloudFormation 控制台查看（Retain 资源属正常残留）"

# 4. 可选：删数据表
if $PURGE_DATA; then
  for t in kiro-account-mapping kiro-account-mapping-requests; do
    if aws dynamodb describe-table --table-name "$t" >/dev/null 2>&1; then
      echo "==> 删除数据表 $t …"
      aws dynamodb delete-table --table-name "$t" >/dev/null
    fi
  done
fi

echo ""
echo "✅ 基础设施清理完成。"
$PURGE_DATA || echo "ℹ️  DynamoDB 数据表已保留。彻底删除：./teardown.sh --purge-data --yes"
echo "ℹ️  应用进程在 EC2 上，如需停掉，在该 EC2 执行："
echo "     sudo systemctl disable --now kiro && sudo rm -f /etc/systemd/system/kiro.service && sudo rm -rf /opt/kiro"
echo "ℹ️  ACM 证书未删（不在栈内）。如需删：aws acm list-certificates 找到 ARN 后 aws acm delete-certificate --certificate-arn <ARN>"
echo "ℹ️  你在供应商加的 DNS 记录（校验 CNAME / 业务域名 CNAME）请自行清理。"
