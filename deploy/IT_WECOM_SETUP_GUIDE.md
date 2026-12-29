# PPT Studio 企业微信工作台接入与资源准备清单（发给 IT / 企微管理员）

本清单用于协助 IT 与企业微信管理员完成 **PPT Studio 内部平台（200～300 人规模）** 上线所需的服务器、域名与企业微信自建应用配置。

---

## 一、服务器与网络资源申请

| 项目 | 推荐规格 | 说明 |
| :--- | :--- | :--- |
| **云服务器** | Ubuntu 24.04 LTS · **8核16G（推荐 16核32G）** · **200G SSD** | 用于运行 Python/Node 引擎、Chromium 审片及多人并发 |
| **公网 IP** | **1 个固定弹性公网 IP（EIP）** | 必须固定，需填入企业微信「企业可信 IP 白名单」 |
| **公网带宽** | 按使用流量计费，峰值 **50～100Mbps** | PPTX 下载为突发流量，按量计费体验快且便宜 |
| **防火墙 / 安全组** | 仅开放 **80、443**（以及 IT 管理用 22） | **严禁**把 7900 端口直接暴露给公网，全部经 Nginx 443 反代 |
| **域名与证书** | 1 个已备案二级域名（如 `ppt.公司域名.com`）+ **HTTPS SSL 证书** | 解析 A 记录指向上述固定公网 IP；企微工作台强制要求 HTTPS |

---

## 二、企业微信管理后台配置步骤（由企微管理员操作）

登录 [企业微信管理后台](https://work.weixin.qq.com/)：

### 1. 创建自建应用
- 路径：**应用管理 → 应用 → 自建 → 创建应用**
- 应用名称：`PPT Studio`（上传图标，设置可见范围：内测阶段先选 **5～10 位测试员工**，验收通过后再放开全公司）
- 记录以下 **3 个参数**：
  1. `CorpID`（在 **我的企业 → 企业信息 → 企业ID** 查看）
  2. `AgentId`（刚创建的应用详情页顶部）
  3. `Secret`（应用详情页点击查看并发送到管理员企微）

### 2. 配置工作台网页入口与可信域名
进入刚创建的 `PPT Studio` 应用详情页，依次配置：
- **应用主页**：填写 `https://ppt.公司域名.com/`（网页类型）
- **网页授权及 JS-SDK → 设置可信域名**：
  - 填写 `ppt.公司域名.com`
  - 下载企微生成的校验文件（形如 `WW_verify_xxxxxxxx.txt`），交给部署人员放到服务器（可通过 Nginx 或直接填入环境变量 `WECOM_VERIFY_FILE_NAME` / `WECOM_VERIFY_FILE_CONTENT`）
- **企业微信授权登录（Web 扫码登录）**：
  - 点击配置 → 授权回调域填写 `ppt.公司域名.com`（用于员工在公司外部 Chrome/Edge 浏览器打开时扫码登录，非本企业员工自动拦截）
- **企业可信 IP**：
  - 填入上面云服务器的**固定公网出口 IP**（否则后端调用企微登录换取用户信息与推送完成通知会报 IP 白名单错误）

---

## 三、回传给部署人员的参数清单

配置完成后，请通过内部加密渠道回传以下信息（**勿发公网群聊或提交 Git**）：

```ini
PPT_STUDIO_AUTH_MODE=wecom
PPT_STUDIO_BASE_URL=https://ppt.公司域名.com
PPT_STUDIO_TRUST_PROXY=1
PPT_STUDIO_ADMINS=管理员的企微userid1,管理员的企微userid2

WECOM_CORP_ID=wwxxxxxxxxxxxxxxxx
WECOM_AGENT_ID=100000x
WECOM_SECRET=xxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxx
WECOM_NOTIFY_ENABLED=1

# 推荐 200-300 人并发与配额默认值（16C32G 可把 CONCURRENCY 调到 5）
PPT_STUDIO_CONCURRENCY=3
PPT_STUDIO_PLAN_CONCURRENCY=4
PPT_STUDIO_USER_MAX_CONCURRENT_PROD=1
PPT_STUDIO_USER_MAX_CONCURRENT_PLAN=2
PPT_STUDIO_DAILY_LIMIT=5

# 可选：若不想在 Nginx 手动放企微校验文件，可直接填这里
# WECOM_VERIFY_FILE_NAME=WW_verify_xxxxxxxx.txt
# WECOM_VERIFY_FILE_CONTENT=校验文件内的字符串
```

---

## 四、上线与验收 5 项必测清单

1. **企微内无感免登**：在企微 PC 端和手机端工作台点击 `PPT Studio`，确认不输密码直接进入，右上角显示自己姓名与每日剩余额度。
2. **公网浏览器扫码与拦截**：在 Chrome 隐身窗口打开 `https://ppt.公司域名.com`，用本企业企微扫码成功登录；用**非本企业微信**扫码确认被拦截拒绝。
3. **跨员工权限隔离**：员工 A 制作一份 PPT，把下载链接发给员工 B，确认员工 B 打开返回 `403 无权访问`。
4. **并发与异步通知**：3 位员工同时发起制作，确认可并行/排队且任务完成后手机/电脑企微收到「PPT Studio 任务已完成」图文卡片。
5. **优雅发版演练**：执行 `sudo /opt/ppt-studio/deploy/release.sh <tag>` 确认排空、热备、切版与健康自检闭环正常。
