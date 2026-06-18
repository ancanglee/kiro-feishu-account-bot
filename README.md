# Kiro 账号管理平台

> Kiro 账号自助管理：飞书 / 企业微信 OAuth 登录 → Web 自助申请 → IM 卡片审批
> → 自动开通 IDC 用户/加组/发密码邮件/Kiro 订阅 → DynamoDB 映射（UserId 锚点）。
> 飞书与企业微信并存，各自独立管理员；部署与联调清单见 [docs/DEPLOY-AND-VERIFY.md](docs/DEPLOY-AND-VERIFY.md)。

## 核心能力

| 能力 | 说明 |
|------|------|
| 安全基线 | 凭证全程走 IAM Role，无长期 AK/SK；最小权限 Policy |
| 多渠道 | 飞书（WS 长连接，免公网）+ 企业微信（公网回调）并存，渠道抽象层统一接入 |
| 自助申请 | 飞书 / 企业微信 OAuth 登录 + Web 表单自助申请账号，自动推荐用户名 |
| 卡片审批 | 卡片式审批（手机端可批），按来源渠道路由通知，独立管理员集合 |
| 自动开通 | 一键完成 IDC 建用户 / 加组 / 发密码邮件 / Kiro 订阅，全步骤幂等 |
| 账号治理 | UserId 锚点 + 一人多账号（主/副）+ 多平台归属 + DynamoDB 映射为唯一真相源 |
| 用量看板 | 对接 Kiro Analytics，管理端账号总览按人聚合 + 用量图表 |

## 已实现模块

```
backend/app/
├── config.py        配置层（pydantic-settings，仅资源标识，无密钥字段）
├── aws.py           AWS 会话/凭证唯一出口（默认链=Role，无 AK/SK 读取路径）
├── mapping_store.py DynamoDB 映射层（PK=kiro_user_id, GSI=platform_user_id，1:N，主/副）
├── provisioner.py   开通/升级/取消/查询/批量（幂等 + 429 退避）
├── resolver.py      关联解析器（运行态零探测 + 迁移期 email/拼音兜底）
├── request_store.py 申请/审批记录（含 channel）+ 状态机条件更新防重
├── approval.py      审批执行引擎（抢占防重 + 异步执行 + 按 channel 路由通知）
├── channels/        渠道抽象层（base 接口 / registry / feishu / wecom Provider）
├── feishu.py        飞书 OAuth + 卡片收发
├── cards.py         飞书卡片模板
├── feishu_ws.py     飞书 WS 长连接（免公网，先 ACK 后异步）
├── wecom.py         企业微信 OAuth + 模板卡片收发
├── wecom_cards.py   企业微信 template_card 模板
├── wecom_crypto.py  企业微信回调加解密（WXBizMsgCrypt）
├── auth.py          JWT（载 channel）+ 认证依赖
├── schemas.py       API 请求模型
├── routers/         auth / request / admin / wecom_callback 路由
└── main.py          FastAPI 入口（启动飞书 WS + 企业微信回调 + 托管前端）
frontend/            React + TS + AntD（登录/Dashboard/审批面板）
infra/
├── iam-policy.json       最小权限策略
├── create_table.py       建表脚本（两表 + 两 GSI）
└── backfill_platform.py  存量映射 platform 维度回填（幂等）
backend/tests/       moto + mock 单元测试
```

## 核心范式

- **运行态零探测**：日常只读 DynamoDB 映射，不在热路径拼音探测 IDC
- **UserId 锚点**：以 IDC UserId（不随改名变）为主键，无需维护真名映射表
- **渠道抽象**：核心业务（开通/审批/存储）平台无关，飞书/企业微信各实现一个 Provider
- **拼音降级**：仅存量迁移期走拼音/email 兜底，运行态纯 DB 读路径
- **无密钥**：凭证全程 IAM Role

## 本地开发

```bash
cd backend
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env   # 填资源标识，无需填 AK/SK（用 aws sso login）

# 跑测试（用 moto mock，无需真实 AWS）
pip install pytest moto
python -m pytest tests/ -q
```

## 部署

- **部署到你已有的 EC2（推荐）**：CloudFormation 建 IAM Role + DynamoDB 表 + ALB(HTTPS)，
  应用用脚本装到你现有 EC2。**每步标了在【本机】还是【EC2】跑**，详尽手把手见
  [docs/EC2-DEPLOY.md](docs/EC2-DEPLOY.md)：
  ```bash
  # Step 1【本机】建 IAM+表 + 绑 Role 到 EC2
  cd deploy && AWS_REGION=us-west-2 ./provision-infra.sh i-xxxx
  # Step 2【EC2】填配置 + 装应用（systemd 起 :8000）
  cp deploy/deploy.config.example deploy/deploy.config   # 填 PUBLIC_BASE_URL + IM 凭证
  sudo bash deploy/install-on-ec2.sh
  # Step 3【本机】建 ALB(HTTPS) 绑 EC2:8000（按提示加 2 条 DNS CNAME）
  AWS_REGION=us-west-2 ./setup-alb.sh i-xxxx 你的域名
  # 清理【本机】（先 ALB 栈再 infra 栈，数据 Retain）：./teardown.sh --instance-id i-xxxx
  ```
  > ⚠️ Step 1/3 在【本机】(需 AWS 凭证)，Step 2 在【EC2】。搞错机器会报
  > `Unable to locate credentials`。区域统一 `us-west-2`。
- **纯手动**：建表 `python infra/create_table.py` + 绑 IAM Role（`infra/iam-policy.json`）
  + 跑 uvicorn；端到端联调清单见 [docs/DEPLOY-AND-VERIFY.md](docs/DEPLOY-AND-VERIFY.md)
</content>
