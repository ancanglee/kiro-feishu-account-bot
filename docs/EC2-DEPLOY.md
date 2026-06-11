# EC2 一键部署指南（CloudFormation）

> 用 CloudFormation 在 EC2 上部署 Kiro 账号管理平台（飞书 + 企业微信并存）。
> 一条命令完成 VPC / ALB(HTTPS) / EC2 / IAM / DynamoDB 全套创建；支持一键清理与回滚。
>
> 设计原则：**能自动探测的全自动**（账号、区域、IDC、SSO、出口 IP、AMI、密钥对、
> S3 桶、JWT 密钥、建表）；**只有 AWS 无法凭空获取的才需你填**（域名 + IM 应用凭证）。

---

## 架构

```
                    Internet
              用户浏览器 / 飞书 / 企业微信
                       │ 443(HTTPS)
                  ┌────▼─────┐  ACM 证书
                  │   ALB    │  (DNS 校验)
                  └────┬─────┘
                       │ 8000 (仅 ALB→实例)
                  ┌────▼─────────────────┐
                  │  EC2 (Amazon Linux)   │  systemd 守护 uvicorn
                  │  FastAPI + 前端静态     │  飞书 WS 长连接(出站)
                  └────┬─────────────────┘
                       │ IAM Role(无 AK/SK)
        ┌──────────────┼───────────────┐
   DynamoDB×2      IAM Identity Center   Kiro 订阅
   (Retain)        (建用户/加组)         (CreateAssignment)
```

- **ALB 443/80**：公网开放。飞书 OAuth 来自用户浏览器、企业微信回调来自腾讯服务器，
  都非固定 IP，绕不开公网；防护靠应用层 JWT + 企业微信回调签名校验。
- **EC2 8000**：仅允许 ALB。**SSH 22**：仅你的出口 IP（部署时自动探测）。
- **DynamoDB**：`DeletionPolicy=Retain`，删栈不丢数据。

---

## 自动 vs 人工

| 项 | 谁负责 | 说明 |
|----|--------|------|
| AWS 账号 / 区域 | 🤖 自动 | `sts get-caller-identity` / `aws configure` |
| IAM Identity Center（IDC/SSO ARN）| 🤖 自动 | `sso-admin list-instances`；探测不到则运行时解析 |
| 出口 IP（SSH 放行）| 🤖 自动 | `checkip.amazonaws.com` |
| AMI（Amazon Linux 2023）| 🤖 自动 | SSM 公共参数解析最新版 |
| EC2 key pair | 🤖 自动 | 留空则自动创建，私钥存 `deploy/<stack>-key.pem` |
| Artifact S3 桶 | 🤖 自动 | 自动创建 `kiro-artifacts-<account>-<region>` |
| JWT 密钥 | 🤖 自动 | 每次部署随机生成 |
| 建表 + GSI | 🤖 自动 | CloudFormation 直接建 |
| 前端构建 / 后端打包 / 上传 | 🤖 自动 | deploy.sh 完成 |
| **域名 + 证书校验** | 🧑 人工(填) | `DOMAIN_NAME`；在 Route53 则校验也自动 |
| **飞书应用凭证** | 🧑 人工(填) | App ID/Secret/管理员 open_id |
| **企业微信应用凭证** | 🧑 人工(填) | CorpId/AgentId/Secret/Token/AESKey/管理员 userid |
| **IM 后台回填回调 URL** | 🧑 人工(填) | 部署后把输出的回调 URL 填回飞书/企业微信后台 |

---

## 前置

- 一台能跑 `aws` CLI 且已配置凭证（`aws configure` 或 `aws sso login`）的机器
- 本机装好 `python3`、`npm`（构建前端）、`tar`、`curl`
- 账号已启用 **IAM Identity Center** 且有目标分组（申请表单要用）
- 一个你能控制 DNS 的**域名**（强烈建议托管在 **Route53**，证书校验全自动）

---

## 部署步骤

### 1. 填配置（唯一的人工填写环节）
```bash
cd deploy
cp deploy.config.example deploy.config
vim deploy.config     # 填 DOMAIN_NAME + 飞书/企业微信凭证；其余留空自动
```
关键项：
- `DOMAIN_NAME`：如 `kiro.example.com`
- `HOSTED_ZONE_ID`：域名在 Route53 则填（证书+DNS 全自动），否则留空（按提示手动加 DNS）
- `FEISHU_APP_ID` / `FEISHU_APP_SECRET` / `ADMIN_OPEN_IDS`
- 启用企业微信则填 `WECOM_*`（不启用全留空，飞书照常工作）

### 2. 一键部署
```bash
./deploy.sh
```
脚本依次：探测环境 → 创建 key pair / S3 桶 → 构建前端 + 打包后端 → 生成 .env → 上传 →
`cloudformation deploy`（约 5–8 分钟，含 ACM 证书校验）。

完成后打印 Outputs 表，含：`AppUrl` / `FeishuRedirectUri` / `WecomCallbackUrl` / `WecomRedirectUri` / `AlbDnsName`。

> **域名不在 Route53**：脚本会提示你手动两步 —— ① 到 ACM 控制台复制证书 DNS 校验 CNAME 加到 DNS；② 把域名 CNAME 到 `AlbDnsName`。证书未校验前 HTTPS 不通，栈会等待。

### 3. 回填 IM 后台（人工）

**飞书**（[开放平台](https://open.feishu.cn/)）：
- 安全设置 → 重定向 URL：填 `FeishuRedirectUri`
- 权限：`contact:user.base:readonly`、`im:message:send`、`im:message`
- 事件订阅 → **使用长连接接收回调** → 添加 `card.action.trigger`
- 创建版本并发布

**企业微信**（[管理后台](https://work.weixin.qq.com/)，启用企业微信时）：
- 应用 → 接收消息 → 设置 API 接收：URL 填 `WecomCallbackUrl`、填 `Token`/`EncodingAESKey`
  （须与 deploy.config 里的一致）→ 保存（会发起 URL 验证，应通过）
- 网页授权及可信域名：配 `WecomRedirectUri` 的域名
- **企业可信 IP**：把 EC2 公网出口 IP 加入（否则取不到 access_token）

> EC2 出口 IP 查询：`aws ec2 describe-instances --instance-ids <InstanceId> --query 'Reservations[0].Instances[0].PublicIpAddress' --output text`

### 4. 验证
```bash
curl https://<DOMAIN_NAME>/api/health           # {"status":"ok"}
curl https://<DOMAIN_NAME>/api/auth/channels     # {"feishu":true,"wecom":true/false}
```
浏览器打开 `https://<DOMAIN_NAME>/` → 登录 → 申请 → 审批 → 核对 IDC/DynamoDB（详见
[DEPLOY-AND-VERIFY.md](DEPLOY-AND-VERIFY.md) 的端到端验证清单）。

---

## 更新（改代码后重新发布）

```bash
cd deploy && ./deploy.sh
```
重新构建打包上传 + `cloudformation deploy`。代码包变化后，**当前为重建实例策略**：
最简单的生效方式是部署后在实例上重拉。便捷做法二选一：
- 重启服务拉新包：`aws ssm send-command --instance-ids <id> --document-name AWS-RunShellScript --parameters 'commands=["aws s3 cp s3://<bucket>/artifacts/app.tar.gz /tmp/app.tar.gz && tar -xzf /tmp/app.tar.gz -C /opt/kiro && systemctl restart kiro"]'`
- 或直接 `./teardown.sh --yes`（数据表 Retain 保留）再 `./deploy.sh` 重建实例。

> 配置项（.env）变更同理：deploy.sh 会重传 app.env，重启服务即生效。

---

## 回滚

- **部署失败自动回滚**：`cloudformation deploy` 失败会自动回滚到上一个稳定状态，无残留半成品。
- **手动回滚到干净态**：`./teardown.sh`（删栈，保数据）后用上一版代码 `./deploy.sh`。

---

## 清理

```bash
cd deploy
./teardown.sh                      # 删栈 + 清空 artifact 桶；DynamoDB 数据保留
./teardown.sh --purge-data --yes   # 连同 DynamoDB 数据表一并删除（不可恢复）
./teardown.sh --delete-key --yes   # 额外删除自动创建的 key pair 及本地 .pem
```

> 删栈会移除 EC2 / ALB / VPC / IAM / 证书；DynamoDB 因 Retain 默认保留（防误删数据）。

---

## 排错

| 现象 | 排查 |
|------|------|
| 栈卡在 `CREATE_IN_PROGRESS` 很久 | 多半是 ACM 证书 DNS 校验未完成。Route53 自动；否则去 ACM 控制台加校验 CNAME |
| `https://域名` 打不开 | ① 证书是否 ISSUED；② 域名是否解析到 ALB（Route53 自动建 A 记录，否则手动 CNAME 到 AlbDnsName）|
| `/api/health` 502/504 | 实例还在跑 UserData（首次约 2-3 分钟）；或服务没起：`ssm start-session` 登录看 `systemctl status kiro`、`journalctl -u kiro` |
| 企业微信保存回调 URL 失败 | Token/EncodingAESKey 与 deploy.config 不一致；或回调 URL 拼错；或证书未就绪 |
| 企业微信取 token 报 `not allow to access from your ip` | EC2 公网 IP 未加入企业微信「可信 IP」 |
| 飞书点卡片无反应 | 事件订阅未选长连接 / 未加 `card.action.trigger` / 应用未发布；看 `journalctl -u kiro` 是否有「飞书 WS 已启动」|
| SSH 连不上 | 安全组只放行部署时的出口 IP；换网络后重跑 `./deploy.sh` 会更新为新 IP，或用 SSM：`aws ssm start-session --target <InstanceId>` |
| 开通报「无法解析凭证」 | 极少见（用的是实例 Role）；确认实例 Profile 正常 |

登录实例排错：
```bash
# SSH（key pair）
ssh -i deploy/<stack>-key.pem ec2-user@<EC2公网IP>
# 或 SSM（免开 22）
aws ssm start-session --target <InstanceId>
# 服务状态/日志
sudo systemctl status kiro
sudo journalctl -u kiro -n 100 --no-pager
```

---

## 安全说明

- 全程 **无长期 AK/SK**：EC2 用 Instance Role，凭证由实例元数据提供。
- `deploy.config`（含 IM 密钥）与 `*.pem`（私钥）已被 `.gitignore` 忽略，勿提交。
- JWT 密钥每次部署随机生成，仅存于实例的 `/opt/kiro/app.env`（属主 kiro，权限受控）。
- SSH 仅放行部署者出口 IP；ALB 443 公网开放但应用层有鉴权。
