# EC2 部署指南（手把手 / Step by Step）

把 Kiro 账号管理平台部署到**你已有的一台 EC2**,飞书 + 企业微信并存。

> 读这篇文档时,**最重要的一件事**:每条命令前面都标了 `【本机】` 或 `【EC2】`,
> 表示该命令在**哪台机器**上执行。两者不能混。搞错位置是最常见的报错来源。
>
> - **【本机】** = 你自己的电脑(Mac/Linux),已 `aws configure` 配好 AWS 凭证。负责"建云上资源"。
> - **【EC2】** = 目标服务器 `i-0123456789abcdef0`,你 SSH 登进去。负责"跑应用"。

---

## 0. 总览:整个流程长这样

```
【本机】Step 1  provision-infra.sh   → 建 IAM Role + DynamoDB 表，把 Role 绑到 EC2
【EC2 】Step 2  install-on-ec2.sh    → 装应用，systemd 起服务监听 :8000
【本机】Step 3  setup-alb.sh         → 建 ALB(HTTPS)，绑到 EC2:8000（中途加 2 条 DNS 记录）
【任意】Step 4  回填飞书/企业微信后台  → 把回调 URL 填回去
【浏览器】Step 5 验证                 → 打开 https://你的域名 走一遍
```

**为什么 Step 1/3 在本机、Step 2 在 EC2?**
Step 1 要创建 IAM Role 并"绑给"EC2 —— 此时 EC2 还没有任何 AWS 权限,所以这条命令必须在
**已有凭证的本机**上发起。Step 2 是把代码装到 EC2 上,自然在 EC2 跑。Step 3 建 ALB 也需云端
权限,在本机跑。**不要在 EC2 上跑 Step 1/3**(EC2 没凭证,会报 `Unable to locate credentials`)。

---

## 准备清单（开始前确认）

- [ ] 【本机】装了 `aws` cli,且 `aws sts get-caller-identity` 能返回你的身份(凭证 OK)
- [ ] 你的 EC2 实例 ID(本文档用 `i-0123456789abcdef0`)、所在区域(本文档用 `us-west-2`)
- [ ] EC2 在**公有子网**、能 SSH 登录
- [ ] 一个你能改 DNS 的域名(本文档用 `your-domain.example.com`),DNS 可留原供应商
- [ ] 飞书自建应用的 App ID / Secret;(可选)企业微信自建应用凭证
- [ ] AWS 账号已启用 IAM Identity Center,且有目标分组

> ⚠️ 区域一致性:DynamoDB 表、EC2、ALB 必须在**同一区域**(`us-west-2`)。脚本默认区域已设为
> `us-west-2`;若你本机 `aws configure` 的默认区域是别的,**在命令前加 `AWS_REGION=us-west-2`**。

---

## Step 1 —【本机】建基础设施 + 绑 Role 到 EC2

在本机、本仓库 `deploy/` 目录下:
```bash
cd deploy
AWS_REGION=us-west-2 ./provision-infra.sh i-0123456789abcdef0
```
**这步做了什么**:CloudFormation 建 IAM Role + InstanceProfile + DynamoDB 两表,并把
InstanceProfile **自动绑到你的 EC2**(应用以后靠它调 AWS,全程无 AK/SK)。

**预期输出结尾**:`✅ 基础设施就绪…` + `绑定完成（凭证生效可能需 ~1 分钟）`。

**可能的提示**:
- `❌ 未检测到 AWS 凭证` → 你在 EC2 上跑了,或本机没配凭证。回到本机、`aws configure`。
- `❌ 在区域 xxx 找不到实例` → 区域不对,命令前加 `AWS_REGION=us-west-2`。
- `⚠️ 实例已关联 InstanceProfile` → 你的 EC2 已绑了别的 Role,脚本不覆盖。需手动把
  `infra/iam-policy.json` 的权限合并进你现有 Role(避免破坏你已有权限)。

> 绑定后等 ~1 分钟再做 Step 2,让凭证在 EC2 上生效。

---

## Step 2 —【EC2】安装应用

**先 SSH 登录你的 EC2**,然后:

```bash
# 1) 拉代码（首次）
git clone https://github.com/ancanglee/kiro-feishu-account-bot.git
cd kiro-feishu-account-bot
git checkout business_wechat        # 含企业微信支持的分支

# 2) 验证凭证已生效（应显示 assumed-role/kiro-account-bot-app-role）
aws sts get-caller-identity

# 3) 填配置
cp deploy/deploy.config.example deploy/deploy.config
vim deploy/deploy.config            # 见下方"配置说明"

# 4) 安装并启动
sudo bash deploy/install-on-ec2.sh
```

**`deploy.config` 填写要点**（飞书 / 企业微信**至少启用一个**，可只填一个）:
```
# 必填：你自己的域名（不是 ALB 地址！ALB 在 Step 3 才建。最终用户访问的就是它）
PUBLIC_BASE_URL="https://your-domain.example.com"

# 渠道二选一或都填 ——
# 用飞书就填这三项：
FEISHU_APP_ID="cli_真实值"
FEISHU_APP_SECRET="真实值"
ADMIN_OPEN_IDS="ou_xxxx"           # 先填你自己；登录后从 /api/auth/me 取真实值再回填
# 用企业微信就填齐这六项（否则全留空）：
# WECOM_CORP_ID / WECOM_AGENT_ID / WECOM_SECRET / WECOM_TOKEN / WECOM_ENCODING_AES_KEY / WECOM_ADMIN_USERIDS
```
> - **PUBLIC_BASE_URL 填你已申请的域名即可,不用等 ALB** —— ALB 的 AWS 域名由 Step 3 产出，
>   届时你再到 DNS 把这个域名 CNAME 过去。
> - 飞书和企业微信至少启用一个；只填飞书 / 只填企业微信 / 两个都填都行。
> - 区域无需填,脚本自动从 EC2 元数据(IMDSv2)取。IDC/SSO 留空会运行时自动解析。
> - **企业微信那 6 个值怎么拿?** 见文末 [附录 A：企业微信凭证获取步骤](#附录-a企业微信凭证获取步骤)。

**这步做了什么**:装 python/node 依赖 → 构建前端 → venv 装 Python 包 → 生成 `/opt/kiro/app.env`
→ 建表(幂等,表已存在则跳过)→ systemd 起 `kiro` 服务监听 `0.0.0.0:8000`。

**自检**(在 EC2 上):
```bash
curl -s localhost:8000/api/health        # 期望 {"status":"ok"}
```
**没通过就看日志**:`sudo journalctl -u kiro -n 50 --no-pager`

---

## Step 3 —【本机】建 ALB(HTTPS) + 加 DNS

回到**本机** `deploy/` 目录:
```bash
AWS_REGION=us-west-2 ./setup-alb.sh i-0123456789abcdef0 your-domain.example.com
```

这步是**交互式两段**,脚本会停下来等你加 DNS 记录:

**① 脚本先申请证书,打印一条「证书校验 CNAME」** —— 形如:
```
主机记录(Name): _abc123.your-domain.example.com
类型(Type):     CNAME
记录值(Value):  _xyz456.xxxx.acm-validations.aws.
```
👉 **你去域名供应商 DNS 后台,把这条 CNAME 加上**。加完脚本会自动轮询、等证书签发(几分钟)。
> 若等超时退出,加好记录后**重跑同一条命令**即可(证书会复用,不会重复申请)。

**② 证书签发后脚本部署 ALB,再打印一条「业务域名 CNAME」** —— 形如:
```
主机记录(Name): your-domain.example.com
类型(Type):     CNAME
记录值(Value):  kiro-account-bot-alb-xxxx.us-west-2.elb.amazonaws.com
```
👉 **再去 DNS 后台把这条也加上**(把你的域名指向 ALB)。

**验证**(DNS 生效后,通常几分钟):
```bash
curl -s https://your-domain.example.com/api/health    # 期望 {"status":"ok"}
```

---

## Step 4 —【任意】回填 IM 后台

**飞书**([开放平台](https://open.feishu.cn/)):
1. 安全设置 → 重定向 URL:`https://your-domain.example.com/api/auth/feishu/callback`
2. 权限:`contact:user.base:readonly`、`im:message:send`、`im:message`
3. 事件订阅 → **使用长连接接收回调** → 添加 `card.action.trigger`
4. 创建版本并发布

**企业微信**([管理后台](https://work.weixin.qq.com/),启用时):
> 6 个凭证的获取方式见 [附录 A](#附录-a企业微信凭证获取步骤)。此处是**最后一步**——前面让你
> "先别保存"的那个接收消息页,现在 ALB 与域名已就绪,可以保存让 URL 校验通过了。
1. 应用 → 接收消息 → 设 API 接收:URL `https://your-domain.example.com/api/wecom/callback`,
   Token/EncodingAESKey 与 `deploy.config` 一致 → **点保存**(此时触发验证,应通过)
2. 网页授权可信域名:配 `your-domain.example.com`
3. 企业可信 IP:把 EC2 公网出口 IP 加入
   (查 IP:`curl -s https://checkip.amazonaws.com` 在 EC2 上跑)

---

## Step 5 —【浏览器】端到端验证

1. 打开 `https://your-domain.example.com/` → 点登录 → 授权 → 进 Dashboard
2. `https://.../api/auth/me` 看你的 `open_id`;把它回填到 EC2 的 `deploy.config` 的
   `ADMIN_OPEN_IDS`,重跑 `sudo bash deploy/install-on-ec2.sh` 使你成为管理员
3. 申请账号 → 管理员卡片审批 → 核对 IDC 新用户 / DynamoDB 映射 / 密码邮件
   (完整清单见 [DEPLOY-AND-VERIFY.md](DEPLOY-AND-VERIFY.md))

---

## 更新（改了代码）

【EC2】:
```bash
cd kiro-feishu-account-bot && git pull
sudo bash deploy/install-on-ec2.sh      # 重装并重启（幂等）
```

## 回滚 / 清理

**应用回滚**【EC2】:`git checkout <上一版> && sudo bash deploy/install-on-ec2.sh`

**停应用**【EC2】:
```bash
sudo systemctl disable --now kiro
sudo rm -f /etc/systemd/system/kiro.service && sudo rm -rf /opt/kiro
```

**清理云资源**【本机】(先删 ALB 栈,再解绑 Role 删 infra 栈;数据表 Retain 保留):
```bash
cd deploy
AWS_REGION=us-west-2 ./teardown.sh --instance-id i-0123456789abcdef0
# 连数据一起删（不可恢复）：加 --purge-data --yes
```
> teardown 不碰 EC2 实例本身;会删 ALB、IAM/Profile,移除 EC2 安全组上的 8000 放行规则。
> ACM 证书和你加的 DNS 记录不自动删(脚本会提示如何手动清)。

---

## 命令该在哪台机器跑（一图速查）

| 命令 | 机器 | 需要 AWS 凭证 |
|------|------|--------------|
| `provision-infra.sh` | 【本机】 | ✅ 是 |
| `setup-alb.sh` | 【本机】 | ✅ 是 |
| `teardown.sh` | 【本机】 | ✅ 是 |
| `install-on-ec2.sh` | 【EC2】 | 靠绑定的 Role（无需手配）|
| `git pull` / `systemctl` / `journalctl` | 【EC2】 | — |

---

## 排错

| 现象 | 在哪 | 原因 / 解法 |
|------|------|------------|
| `Unable to locate credentials` | 跑 provision/setup-alb 时 | 你在 EC2 上跑了本机命令,或本机没配凭证。回本机 `aws configure` |
| `区域 xxx 找不到实例` | provision/setup-alb | 区域不对,命令前加 `AWS_REGION=us-west-2` |
| Step2 `aws sts...` 不显示 assumed-role | EC2 | Role 没绑成功或没生效;等 1 分钟,或回本机重跑 Step 1 |
| `/api/health` 不通 | EC2 | `sudo journalctl -u kiro -n 100`;确认 8000 在监听 |
| ALB 目标 unhealthy | — | 健康检查 `/api/health` 端口 8000;确认 Step2 服务已起 |
| 企业微信保存回调 URL 失败 | — | Token/AESKey 与 deploy.config 不符;域名 DNS 未生效;或 ALB 未就绪 |
| 企业微信 `not allow to access from your ip` | — | EC2 公网出口 IP 未加入企业微信"可信 IP" |
| 证书一直不 ISSUED | — | 校验 CNAME 没加对;DNS 没生效;`dig 校验记录名` 确认能解析后重跑 setup-alb |

---

## 附录 A：企业微信凭证获取步骤

> 仅在你要启用**企业微信**渠道时需要。`deploy.config` 的 6 个 `WECOM_*` 值分布在
> 企业微信管理后台的 3 个地方。前提：你是企业微信**管理员**，能登录
> [企业微信管理后台](https://work.weixin.qq.com/)（管理员微信扫码）。

### 1）企业 ID — `WECOM_CORP_ID`
顶部 **我的企业 → 企业信息** → 页面**最底部**的 **企业ID**（形如 `ww1234567890abcdef`）。

### 2）AgentId + Secret — `WECOM_AGENT_ID` / `WECOM_SECRET`
顶部 **应用管理 → 应用 → 自建 → 创建应用**（填名称、选 logo、设可见范围）。
创建后进入**该应用详情页**：
- **AgentId**：一串数字（如 `1000002`）。
- **Secret**：点"查看/获取"，值会发到你企业微信的"应用"会话里，复制那串。

### 3）Token + EncodingAESKey — `WECOM_TOKEN` / `WECOM_ENCODING_AES_KEY`
同一应用详情页 → **接收消息 → 设置API接收**：
- **URL**：填 `https://<你的域名>/api/wecom/callback`
- **Token**：点 **随机获取** 生成并复制
- **EncodingAESKey**：点 **随机获取** 生成 43 位并复制

> ⚠️ **时序坑（重要）**：点"保存"时企业微信会**立刻回调你的 URL 做校验**，要求服务已公网
> HTTPS 可达。但此刻 ALB 还没建。所以：**先把 Token / EncodingAESKey 复制下来**（点
> "随机获取"即生成值，不点保存也能拿到），**先别点保存**；等 Step 2(install)+ Step 3(ALB)
> 都完成、域名能访问后，**再回此页点保存**，校验才会通过。

### 4）管理员 userid — `WECOM_ADMIN_USERIDS`
顶部 **通讯录** → 点到你自己/审批人 → 成员详情里的 **帐号** 即 userid（英文/数字，如
`zhangsan`；不是手机号、不是姓名）。多个用逗号分隔。

### 5）企业可信 IP（不在 config，但必须配）
自建应用调 API 取 access_token 要求出口 IP 在白名单：
**应用详情页 → 企业可信IP** → 加入 EC2 公网出口 IP。
> 查 EC2 公网 IP（在 EC2 上）：`curl -s https://checkip.amazonaws.com`

### 填完示例
```bash
WECOM_CORP_ID="ww1234567890abcdef"
WECOM_AGENT_ID="1000002"
WECOM_SECRET="aBcD...xyz"
WECOM_TOKEN="K8s9..."
WECOM_ENCODING_AES_KEY="<43位>"
WECOM_ADMIN_USERIDS="zhangsan"
```

### 正确顺序（避开时序坑）
1. 后台拿到 6 个值（Token/AESKey 生成后**先别点保存**）
2. 填进 `deploy.config` → Step 2 `install-on-ec2.sh`（应用起 8000）
3. Step 3 `setup-alb.sh`（ALB + 域名 CNAME 生效）
4. **最后**回企业微信"接收消息"页**点保存**（URL 校验此时才通过）+ 加可信 IP

---

## 安全说明

- 全程**无长期 AK/SK**:应用靠 EC2 InstanceProfile 取凭证。
- `deploy.config`(含密钥)已被 `.gitignore` 忽略,勿提交。
- JWT 密钥每次 install 随机生成,存 `/opt/kiro/app.env`(属主 kiro,600)。
- ALB 443 公网开放,但应用层有 JWT + 企业微信回调签名校验。EC2 的 SSH 由你自管。
