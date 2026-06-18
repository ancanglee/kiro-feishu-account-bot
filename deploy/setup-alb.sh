#!/usr/bin/env bash
# 为「你已有的 EC2」自动搭建 ALB(HTTPS)。DNS 在你的供应商（非 Route53），
# 故证书校验记录与最终域名指向由你在供应商后台手动加（脚本会把记录原文打印给你）。
#
# 流程：探测 EC2 网络 → 申请 ACM 证书(DNS 校验) → 打印校验 CNAME → 等你加记录并校验通过
#       → 部署 ALB 栈(绑 EC2:8000) → 打印 ALB 域名(你再把业务域名 CNAME 过去)
#
# 用法（在有 aws cli 的机器上跑，本机即可）：
#   ./setup-alb.sh i-0123456789abcdef0 your-domain.example.com
#   或：先在 deploy.config 填 PUBLIC_BASE_URL，再 ./setup-alb.sh i-xxxx
set -euo pipefail
cd "$(dirname "$0")"

INSTANCE_ID="${1:-}"
DOMAIN="${2:-}"
STACK_NAME="${ALB_STACK_NAME:-kiro-account-bot-alb}"
PROJECT="${PROJECT:-kiro-account-bot}"

[ -n "$INSTANCE_ID" ] || { echo "❌ 用法：./setup-alb.sh <实例ID> [域名]"; exit 1; }

# 域名：参数优先，否则从 deploy.config 的 PUBLIC_BASE_URL 解析
if [ -z "$DOMAIN" ] && [ -f deploy.config ]; then
  # shellcheck disable=SC1091
  source deploy.config
  DOMAIN="$(printf '%s' "${PUBLIC_BASE_URL:-}" | sed -E 's#^https?://##; s#/.*$##')"
fi
[ -n "$DOMAIN" ] || { echo "❌ 未提供域名（参数或 deploy.config 的 PUBLIC_BASE_URL）"; exit 1; }

command -v aws >/dev/null || { echo "❌ 需要 aws cli"; exit 1; }
aws sts get-caller-identity >/dev/null 2>&1 || {
  echo "❌ 未检测到 AWS 凭证。本脚本要在【你本机/有凭证处】跑，不是在目标 EC2 上跑。"
  echo "   先 aws configure（或 aws sso login）配好凭证再试。"; exit 1; }

# 若本机默认区域与 EC2 不同，先用 AWS_REGION 指定（找不到实例会提示）
[ -n "${AWS_REGION:-}" ] && export AWS_DEFAULT_REGION="$AWS_REGION"

# ---------- 1. 探测 EC2 网络 ----------
echo "==> 探测 EC2 $INSTANCE_ID 网络…"
aws ec2 describe-instances --instance-ids "$INSTANCE_ID" >/dev/null 2>&1 || {
  echo "❌ 当前区域找不到实例 ${INSTANCE_ID}。若 EC2 在别的区域，显式指定："
  echo "   AWS_REGION=us-west-2 ./setup-alb.sh ${INSTANCE_ID} ${DOMAIN}"; exit 1; }
read -r VPC_ID EC2_AZ EC2_SG <<EOF
$(aws ec2 describe-instances --instance-ids "$INSTANCE_ID" \
  --query 'Reservations[0].Instances[0].[VpcId,Placement.AvailabilityZone,SecurityGroups[0].GroupId]' \
  --output text)
EOF
REGION="$(printf '%s' "$EC2_AZ" | sed -E 's/[a-z]$//')"   # us-west-2a -> us-west-2
export AWS_DEFAULT_REGION="$REGION"
echo "    VPC=$VPC_ID  EC2-AZ=$EC2_AZ  EC2安全组=$EC2_SG  Region=$REGION"

# ---------- 2. 选 ALB 用的 2 个不同 AZ 公有子网 ----------
# 取该 VPC 内 MapPublicIpOnLaunch=true 的子网，每个 AZ 取一个，含 EC2 所在 AZ。
# 兼容 bash 3.2（不用 mapfile / 关联数组）。
SUB1=""; SUB1_AZ=""; SUB2=""
while IFS=$'\t' read -r sid az; do
  [ -n "$sid" ] || continue
  if [ "$az" = "$EC2_AZ" ] && [ -z "$SUB1" ]; then
    SUB1="$sid"; SUB1_AZ="$az"          # 优先 EC2 所在 AZ 的子网
  fi
done <<EOF
$(aws ec2 describe-subnets \
  --filters "Name=vpc-id,Values=$VPC_ID" "Name=map-public-ip-on-launch,Values=true" \
  --query 'Subnets[].[SubnetId,AvailabilityZone]' --output text)
EOF
# 再找一个不同 AZ 的子网作为第二个
while IFS=$'\t' read -r sid az; do
  [ -n "$sid" ] || continue
  if [ "$az" != "$SUB1_AZ" ] && [ -z "$SUB2" ]; then
    SUB2="$sid"
  fi
done <<EOF
$(aws ec2 describe-subnets \
  --filters "Name=vpc-id,Values=$VPC_ID" "Name=map-public-ip-on-launch,Values=true" \
  --query 'Subnets[].[SubnetId,AvailabilityZone]' --output text)
EOF
# 若 EC2 所在 AZ 没有公有子网，回退取任意两个不同 AZ 的公有子网
if [ -z "$SUB1" ]; then
  while IFS=$'\t' read -r sid az; do
    [ -n "$sid" ] || continue
    if [ -z "$SUB1" ]; then SUB1="$sid"; SUB1_AZ="$az";
    elif [ "$az" != "$SUB1_AZ" ] && [ -z "$SUB2" ]; then SUB2="$sid"; fi
  done <<EOF
$(aws ec2 describe-subnets \
  --filters "Name=vpc-id,Values=$VPC_ID" "Name=map-public-ip-on-launch,Values=true" \
  --query 'Subnets[].[SubnetId,AvailabilityZone]' --output text)
EOF
fi
[ -n "$SUB1" ] && [ -n "$SUB2" ] || { echo "❌ VPC $VPC_ID 公有子网不足 2 个 AZ，无法建 ALB"; exit 1; }
SUBNET_CSV="${SUB1},${SUB2}"
echo "    ALB 子网=$SUBNET_CSV"

# ---------- 3. 申请/复用 ACM 证书 ----------
echo "==> 申请 ACM 证书（域名 ${DOMAIN}，DNS 校验）…"
CERT_ARN="$(aws acm list-certificates \
  --query "CertificateSummaryList[?DomainName=='$DOMAIN'].CertificateArn | [0]" --output text 2>/dev/null || true)"
if [ -z "$CERT_ARN" ] || [ "$CERT_ARN" = "None" ]; then
  CERT_ARN="$(aws acm request-certificate --domain-name "$DOMAIN" \
    --validation-method DNS --query CertificateArn --output text)"
  echo "    已申请：$CERT_ARN"
  sleep 5   # 等校验记录生成
else
  echo "    复用已有证书：$CERT_ARN"
fi

# ---------- 4. 打印 DNS 校验记录（你到供应商后台加这条 CNAME）----------
echo ""
echo "------------------------------------------------------------"
echo "🔧 第①步（你来做）：到域名供应商 DNS 后台添加【证书校验 CNAME】记录："
aws acm describe-certificate --certificate-arn "$CERT_ARN" \
  --query 'Certificate.DomainValidationOptions[0].ResourceRecord.[Name,Type,Value]' --output text \
  | awk '{printf "    主机记录(Name): %s\n    类型(Type):     %s\n    记录值(Value):  %s\n",$1,$2,$3}'
echo "    （供应商若只要主机名前缀，去掉末尾的域名部分即可；TTL 默认）"
echo "------------------------------------------------------------"

# ---------- 5. 轮询等证书 ISSUED ----------
echo "==> 等待证书校验通过（加好上面 CNAME 后通常几分钟）… Ctrl-C 可中断，稍后重跑本脚本会复用证书"
for i in $(seq 1 60); do          # 最多等 ~30 分钟
  ST="$(aws acm describe-certificate --certificate-arn "$CERT_ARN" --query 'Certificate.Status' --output text)"
  echo "    [$i] 证书状态：$ST"
  [ "$ST" = "ISSUED" ] && break
  sleep 30
done
[ "$ST" = "ISSUED" ] || { echo "❌ 证书仍未 ISSUED。请确认 CNAME 已正确添加，稍后重跑：./setup-alb.sh $INSTANCE_ID $DOMAIN"; exit 1; }
echo "✅ 证书已签发。"

# ---------- 6. 部署 ALB 栈 ----------
echo "==> 部署 ALB 栈 $STACK_NAME …"
aws cloudformation deploy \
  --stack-name "$STACK_NAME" \
  --template-file alb-stack.yaml \
  --capabilities CAPABILITY_NAMED_IAM \
  --parameter-overrides \
    ProjectName="$PROJECT" \
    VpcId="$VPC_ID" \
    SubnetIds="$SUBNET_CSV" \
    InstanceId="$INSTANCE_ID" \
    InstanceSecurityGroupId="$EC2_SG" \
    CertificateArn="$CERT_ARN"

ALB_DNS="$(aws cloudformation describe-stacks --stack-name "$STACK_NAME" \
  --query "Stacks[0].Outputs[?OutputKey=='AlbDnsName'].OutputValue" --output text)"

echo ""
echo "============================================================"
echo "✅ ALB 就绪。"
echo ""
echo "🔧 第②步（你来做）：到域名供应商 DNS 后台，把业务域名指向 ALB —— 加一条 CNAME："
echo "    主机记录(Name): $DOMAIN"
echo "    类型(Type):     CNAME"
echo "    记录值(Value):  $ALB_DNS"
echo ""
echo "生效后访问： https://$DOMAIN/api/health  应返回 {\"status\":\"ok\"}"
echo "（前提：EC2 上已 install-on-ec2.sh 起好 :8000 服务；ALB 目标组健康检查会自动转 healthy）"
echo "============================================================"
