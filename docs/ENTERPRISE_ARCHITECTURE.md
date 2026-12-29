# PPT Studio 企业版（企业微信工作台 + 多租户隔离）架构与实现规范

本文档定义 `feat/enterprise-wecom` 分支的企业级改造技术契约，覆盖认证鉴权、企业微信集成、全链路多租户数据隔离、并发与配额控制、优雅排空发版、前端适配以及生产部署与回滚方案。

## 1. 核心工程红线（不可违背）

1. 遵守 [AGENTS.md](../AGENTS.md) 全部六条工程红线：不改名顶层 `studio/`、`engine/`、`ppt-master/`，**禁用软链接**，不破坏 `PM_ROOT` 与项目根相对路径契约，不提交真实密钥/数据库/作品。
2. **默认零破坏向后兼容**：`PPT_STUDIO_AUTH_MODE` 默认为 `local`。`local` 模式下所有接口、数据格式及现有 246 项自动化测试保持 100% 兼容通过。
3. **Fail-Closed 安全默认**：在 `wecom` 模式下，任何未鉴权请求默认拒绝；任何跨用户资产访问在服务端强制校验归属并拒绝（绝不依赖前端隐藏）。
4. **数据库只增不删（Expand-Only）**：通过 `schema_migrations` 表执行幂等增量迁移，严禁删除或改名既有列，确保版本回滚不炸库。
5. **保持 `server.py` 门面 `_bind(...)` 契约**：所有新增服务方法沿用门面绑定模式，便于 `importlib.reload(server)` 与单测替换。

---

## 2. 环境变量契约

| 变量 | 默认值 | 说明 |
| --- | --- | --- |
| `PPT_STUDIO_HOST` | `127.0.0.1` | HTTP 绑定地址（生产配 Nginx 反代时继续保持 `127.0.0.1`） |
| `PPT_STUDIO_AUTH_MODE` | `local` | 认证模式：`local`（本地单人）、`wecom`（企业微信生产）、`mock`（离线多用户演示/测试） |
| `PPT_STUDIO_BASE_URL` | `""` | 对外可访问根地址（如 `https://ppt.company.com`，`wecom` 模式必填） |
| `PPT_STUDIO_SESSION_SECRET` | 自动生成并持久化于 `data/db/.session-secret` | Session Cookie HMAC 签名密钥（至少 32 字节） |
| `PPT_STUDIO_SESSION_TTL_HOURS` | `168`（7 天） | Session 有效期（小时） |
| `PPT_STUDIO_ADMINS` | `""` | 管理员企微 `userid` 逗号分隔列表（如 `zhangsan,lisi`） |
| `PPT_STUDIO_TRUST_PROXY` | `0` | 置于 Nginx 反代后设为 `1`，信任 `X-Forwarded-Proto` / `X-Forwarded-For` |
| `PPT_STUDIO_PLAN_CONCURRENCY` | `1`（`wecom` 推荐 `4`） | 策划/对话队列并发槽数 |
| `PPT_STUDIO_CONCURRENCY` | `1`（`wecom` 推荐 `3-5`） | 制作队列并发槽数 |
| `PPT_STUDIO_USER_MAX_CONCURRENT_PROD` | `0`（`wecom` 默认 `1`） | 单用户同时在跑制作任务上限（0 不限制，管理员豁免） |
| `PPT_STUDIO_USER_MAX_CONCURRENT_PLAN` | `0`（`wecom` 默认 `2`） | 单用户同时在跑规划任务上限（0 不限制，管理员豁免） |
| `PPT_STUDIO_DAILY_LIMIT` | `5`（`wecom` / `mock`），单机豁免 | 单用户每日 AI 制作额度（0 不限制，管理员豁免，按北京时间自然日统计） |
| `PPT_STUDIO_ASSET_VERSION` | 自动取 Git 短哈希或启动时间戳 | 注入 `index.html` 静态资源的 `?v=` 防 WebView 缓存版本串 |
| `WECOM_CORP_ID` | `""` | 企业微信 CorpID |
| `WECOM_AGENT_ID` | `""` | 企业微信自建应用 AgentId（整数） |
| `WECOM_SECRET` | `""` | 企业微信自建应用 Secret |
| `WECOM_API_BASE` | `https://qyapi.weixin.qq.com` | 企微 API 基址（支持内网代理或测试桩覆盖） |
| `WECOM_NOTIFY_ENABLED` | `wecom` 模式默认 `1`，其他 `0` | 任务完成/失败是否异步推送企微卡片消息 |
| `WECOM_VERIFY_FILE_NAME` | `""` | 可选：企微域名校验文件名（如 `WW_verify_xxxx.txt`） |
| `WECOM_VERIFY_FILE_CONTENT` | `""` | 可选：企微域名校验文件内容 |

---

## 3. 数据库迁移设计（`studio/infra/store.py`）

新增 `schema_migrations(version INTEGER PRIMARY KEY, name TEXT NOT NULL, applied_at REAL NOT NULL)`，在 `_connect()` 中按序幂等执行：

### Migration `1`: `001_enterprise_core`
1. `jobs` 表：若缺少 `owner_id` 列则 `ALTER TABLE jobs ADD COLUMN owner_id TEXT NOT NULL DEFAULT ''`；建立 `idx_jobs_owner_created ON jobs(owner_id, created DESC)`。
2. `uploads` 表：若缺少 `owner_id` 列则 `ALTER TABLE uploads ADD COLUMN owner_id TEXT NOT NULL DEFAULT ''`；建立 `idx_uploads_owner ON uploads(owner_id)`。
   - **兼容保障**：`store.uploaded(path)` 保持返回 `(name,)` 兼容旧调用方；新增 `store.upload_record(path) -> {"path", "name", "ownerId"} | None`；`store.register_upload(path, name, owner_id="")` 保持第三参可选默认 `""`。
3. 新增 `users` 表：`userid PRIMARY KEY, name, department, avatar, role, status, first_login, last_login, updated`。
4. 新增 `sessions` 表：`token_hash PRIMARY KEY, userid, csrf_token, user_agent, created, expires, last_seen`（Cookie 明文 token 仅存 SHA-256 哈希，不落明文）。
5. 新增 `oauth_states` 表：`state PRIMARY KEY, redirect_to, created, expires`（一次性消费，5 分钟过期，防 OAuth CSRF / 登录固定）。
6. 新增 `usage_ledger` 表：`id AUTOINCREMENT, userid, job_id, kind, mode, model, state, day_key, created, finished`（按北京时间 `YYYY-MM-DD` 统计日配额与用量看板）。
7. 新增 `template_acl` 表：`template_id PRIMARY KEY, owner_id, visibility, created, updated`（`visibility` 为 `'public'` 或 `'private'`；独立存表，不污染 PPT Master 模板哈希与 `*_index.json`）。
8. 新增 `audit_logs` 表：`id AUTOINCREMENT, ts, userid, action, target, status, ip, detail`。

---

## 4. 企业微信认证、会话与安全边界（`studio/infra/wecom.py` & `studio/infra/auth.py`）

### 4.1 `WeComClient`（`studio/infra/wecom.py`）
- **Token 缓存**：`threading.Lock()` 保护，内存缓存 `access_token` 及过期时间，剩余 `< 300s` 时自动刷新；支持注入自定义 `http_request` 函数以便 100% 离线单测。
- **双登录入口**：
  - 企微客户端内（UA 包含 `wxwork`）：OAuth2 静默授权 URL（`https://open.weixin.qq.com/connect/oauth2/authorize?appid=...&redirect_uri=...&response_type=code&scope=snsapi_base&state=...&agentid=...#wechat_redirect`）。
  - 外部桌面浏览器：企微 Web 扫码授权 URL（`https://login.work.weixin.qq.com/wwlogin/sso/login?login_type=CorpApp&appid=...&agentid=...&redirect_uri=...&state=...`）。
- **员工身份硬校验**：调用 `/cgi-bin/auth/getuserinfo` 后，**必须存在非空 `userid`**；无 `userid`（如非本企业外部微信扫码）一律拒绝返回 403。
- **员工信息同步**：调用 `/cgi-bin/user/get` 拉取 `name`、`avatar`、`department`；若 `status` 明确为已禁用/未激活（`status not in (None, 1)`，如 `status == 2` 禁用、`status == 5` 退出企业），直接拒绝登录。若通讯录接口无权限（非禁用错误），降级用 `userid` 作为显示名但记录日志。
- **异步完成通知**：`send_textcard_async(userid, title, description, url, btntxt="查看作品")` 在独立 daemon 线程发送 `/cgi-bin/message/send`，超时 8s，失败仅记录日志不影响任务终态。

### 4.2 会话、CSRF 与安全响应头（`studio/infra/auth.py`）
- **Session Cookie (`ppt_session`)**：`<raw_token>.<hmac_sha256>`，校验采用 `hmac.compare_digest`，再用 `sha256(raw_token)` 查 SQLite `sessions` 表并验证未过期及对应用户未被禁用。属性：`HttpOnly; Path=/; SameSite=Lax; Max-Age=<ttl>`；HTTPS 环境下自动加 `Secure`。
- **CSRF 防护（`wecom` / `mock` 模式）**：所有非 GET/HEAD/OPTIONS 的 `/api/*` 及 `/auth/logout` 请求必须携带与当前 session 匹配的 `X-CSRF-Token` 请求头（且若带 `Origin`，须与服务 Origin 同源）。
- **开放重定向防护**：登录回调的 `next` 必须以 `/` 开头、不以 `//` 开头、不含 `\` 或控制字符，否则回退为 `/`。
- **内部回环路由严格隔离**：
  - `/api/render/*`：仅允许直连回环（`client_address[0] in ("127.0.0.1", "::1")` 且无 `X-Forwarded-For`），外部代理或公网一律返回 `403`。
  - `/api/health`：`local` 模式开放；`wecom` 模式下仅允许直连回环或已登录管理员访问（防止公网扫描器窥探引擎与额度状态）。
- **未登录门禁（`wecom` / `mock` 模式）**：
  - 放行路由仅限：`/login`、`/auth/wecom/login`、`/auth/wecom/callback`、`/auth/mock/login`（仅 `mock` 模式）、`/<WECOM_VERIFY_FILE_NAME>`（若已配置）、回环 `/api/render/*` 与回环 `/api/health`。
  - 未登录访问 `/` 或 `/index.html`：企微 UA 直接 302 到 `/auth/wecom/login?next=...`；普通浏览器 302 到 `/login?next=...`（独立自包含 HTML 扫码登录页，不泄露应用静态资源）。
  - 未登录访问 `/api/*` 或 `/static/*`：返回 `401`（API 返回 JSON `{"error": {"code": "unauthorized", "message": "请先使用企业微信登录", "loginUrl": "/login"}}`）。
- **安全响应头**：统一附加 `X-Content-Type-Options: nosniff`、`Referrer-Policy: same-origin`（静态资源与页面附 `X-Frame-Options: SAMEORIGIN`）。

---

## 5. 全链路多租户隔离矩阵

| 资源域 | 归属写入点 | 访问与越权规则（`wecom` / `mock` 模式） |
| --- | --- | --- |
| **任务与对话** (`/api/jobs*`, `/api/tasks`, `/api/conversations*`, `/api/agent-turns`, SSE) | `create_job` 强制写 `ownerId`, `ownerName` | 列表默认只返本人（管理员加 `?scope=all` 可看全局）；详情/SSE/取消/重试/删除/续聊均校验 `ownerId == actor.userid`（或管理员）；他人操作返回 `403` |
| **上传素材** (`POST /api/uploads`, `/api/uploads/preview*`, `create_job.sources`) | `store.register_upload(rel, name, owner_id=actor.userid)` | 预览及创建任务引用 `sources` 时必须校验 `upload_record(rel).ownerId == actor.userid`（或管理员），防止盗用同事文档路径 |
| **作品与在线精修** (`/api/projects*`, `/editor/*`, `/postprocess`, `/rename`, `DELETE`) | `_write_project_meta` 写入 `ownerId`, `ownerName`；`create_postprocess_job` 继承并校验归属 | 列表默认只返本人（管理员 `?scope=all` 可看全局）；详情/备注/精修会话/精修传图读图/导出 PDF&PNG/后处理/重命名/删除全部校验归属 |
| **文件与页面直链** (`/api/file`, `/api/slide-preview`, `/api/preview`) | 基于当前用户可访问的 projects / jobs / templates 计算白名单 | `_file`、`_registered_slide`、`_template_preview_available` 全部传入 `actor`，非本人/非公共资产一律 `403` / `404` |
| **模板广场** (`/api/templates`, `/api/design-spec`, `_validate_templates`) | 提取入库时写 `template_acl(tid, owner_id, 'private')`；内置与无 ACL 存量本地模板默认 `'public'` | 普通员工可见 `public` + 本人 `private`；提交任务套用模板时校验可见性；管理员可通过 `POST /api/admin/templates/<tid>/visibility` 在 `public`/`private` 间切换 |

---

## 6. 并发队列、限流、配额与优雅排空

1. **`JobQueue`（`studio/infra/jobqueue.py`）**：
   - 支持独立配置 `planning` 与 `production` 并发上限（`PPT_STUDIO_PLAN_CONCURRENCY`、`PPT_STUDIO_CONCURRENCY`）。
2. **单用户并发与每日配额（`studio/services/jobs.py`）**：
   - `wecom` / `mock` 模式下（普通成员生效，管理员豁免）：
     - 同用户进行中（非终态）`production` 任务数达到 `PPT_STUDIO_USER_MAX_CONCURRENT_PROD` → 返回 `429 user_concurrency_limit`；
     - 同用户进行中 `planning` 任务数达到 `PPT_STUDIO_USER_MAX_CONCURRENT_PLAN` → 返回 `429 user_concurrency_limit`；
     - 按北京时间提交日、员工账号汇总 `production`，正式制作和单页 AI 重做入队即计次，普通失败仍计次，取消和孤立任务不计。方案讨论和手动精修不计。有效额度按个人特批、全局策略、启动环境、默认 5 次依次取值，0 为不限。达到上限后拒绝新增制作并返回 `429 daily_quota_exceeded`，修改上限不清空已用次数。
3. **优雅排空（Drain Mode）**：
   - `server.py` 维护 `DRAINING = False` 与 `DRAIN_REASON = ""`；收到 `SIGUSR1` 或 `POST /api/admin/drain {"draining": true}` 后开启排空。
   - 排空期间：`create_job` / `create_agent_turn` / `create_postprocess_job` 返回 `503 service_draining`；已在队列中运行的任务继续执行完毕并正常发布和发送企微通知。
4. **管理接口（仅管理员可访问）**：
   - `GET /api/admin/status`
   - `POST /api/admin/drain`
   - `GET /api/admin/usage?days=7`
   - `POST /api/admin/templates/<tid>/visibility`
   - `GET /api/admin/audit?limit=100`

---

## 7. 前端适配与 WebView 防缓存

1. `routes.py` 返回 `index.html` 时将静态资源重写为 `/static/v/<ASSET_VERSION>/...` 路径前缀（保持原生 ES 模块相对导入同源唯一，避免 `?v=` 导致循环引用重复实例化），`Cache-Control: no-store`。
2. `api.js` 封装 `loadSession()`、`getCsrfToken()`、`csrfHeaders()`；所有写请求（含 `create.js`、`conversation.js`、`attachments.js`、`visual-editor.js`）自动携带 `X-CSRF-Token`；收到 `401` 自动跳转登录页。
3. 顶部栏/侧边栏展示当前员工姓名、部门、今日剩余配额、管理员标记与退出登录按钮；排空期显示维护横幅。
4. 模板广场展示「企业共享 / 个人私有」标识，管理员可一键切换可见性。
5. 窄屏/手机端企微提供响应式侧边栏抽屉，进入全屏可视化精修台前弹出电脑端推荐使用提示（允许用户选择仍继续打开或取消）。

---

## 8. 生产部署、发布与回滚套件（`deploy/`）

- `deploy/setup-ubuntu.sh`：Ubuntu 24.04 依赖（`bwrap`、`slirp4netns`、`libseccomp2`、中文字体、Node 20+、AppArmor 配置、venv 与 Playwright Chromium）。
- `deploy/nginx-ppt-studio.conf`：HTTPS、企微验证文件、100MB 上传、SSE 关闭缓冲、屏蔽公网 `/api/render/` 与 `/api/health`。
- `deploy/ppt-studio.service`：`systemd` 守护配置。
- `deploy/release.sh` 等待运行和排队任务都归零后热备 SQLite，核验副本、服务进程与队列，按目标提交切换并重启。重启或健康检查失败时退回原提交并再次自检。此步骤只回退代码，不能撤销数据库迁移或依赖更新。
- 发布前核对脚本与服务使用相同的数据库路径。覆盖过默认数据目录的环境，须向发布进程传入对应的 `PPT_STUDIO_DATA_DIR`、`PPT_STUDIO_DB` 或 `PPT_STUDIO_QUOTA_DB`。旧服务首次升级时取候选版本的发布脚本执行。若在排空后切换前中止，核实原服务和任务状态后在管理后台解除维护。
- `deploy/rollback.sh`：秒级切回指定历史 Tag 并校验健康。
- `deploy/backup-and-clean.sh`：定时热备 SQLite + 清理 30 天前过期任务临时目录。
- `deploy/IT_WECOM_SETUP_GUIDE.md`：给公司 IT 与企微管理员的协作配置清单。
