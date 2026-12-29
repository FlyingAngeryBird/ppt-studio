# PPT Studio 企业管理后台（v1.2 实用精简版）设计规范与接口契约

本文档定义面向 200–300 人企业的管理后台 v1 范围、数据库增量迁移 `002_admin_governance`、`/api/admin/*` 接口契约及前端联动规范，作为前后端开发的接口与交互对齐基线。

## 1. 设计原则

1. **精简实用、零构建负担**：同服同库集成在现有 Studio 侧栏中，仅对企业模式（`wecom` / `mock`）下的管理员（`isAdmin === true`）展示入口；`local` 模式完全隐藏，零破坏既有单机体验。
2. **保底超级管理员防锁死**：`.env` 中 `PPT_STUDIO_ADMINS` 列出的账号为**保底超管**（`isEnvAdmin: true`），不可在后台被降级或停用；管理员也不可降级或停用自己。
3. **配置热生效（免重启）**：全局配额、并发上限、开放模型、AI 生图开关存入 SQLite `system_settings`，保存即刻全员生效。生效优先级：**个人特批（`user_overrides`） > 后台全局热配置（`system_settings`） > 环境变量默认值**。
4. **数据库只增不删**：通过 `store.py` Migration `2` (`002_admin_governance`) 增量建表，确保任意版本安全回滚。

---

## 2. 数据库增量迁移（Migration `2`: `002_admin_governance`）

在 `studio/infra/store.py` 追加：

```sql
CREATE TABLE IF NOT EXISTS system_settings (
    key        TEXT PRIMARY KEY NOT NULL,
    value_json TEXT NOT NULL,
    updated_by TEXT NOT NULL DEFAULT '',
    updated_at REAL NOT NULL
);

CREATE TABLE IF NOT EXISTS user_overrides (
    userid              TEXT PRIMARY KEY NOT NULL,
    daily_limit         INTEGER,          -- NULL=沿用全局, 0=不限, >0=特批日上限
    max_concurrent_prod INTEGER,          -- NULL=沿用全局, 0=不限, >0=特批制作并发
    note                TEXT NOT NULL DEFAULT '',
    updated_by          TEXT NOT NULL DEFAULT '',
    updated_at          REAL NOT NULL
);
```

### `auth.py` 角色判定升级（区分环境变量超管与后台委派管理员）
- 新增 `is_env_admin(userid: str, environ=None) -> bool`：判定账号是否在 `PPT_STUDIO_ADMINS` 环境变量中。
- `_make_actor` 中有效角色判定升级为：
  `role = "admin" if (is_env_admin(user["userid"], environ) or user.get("role") == "admin") else "member"`
- `users.role` 列仅存储**后台显式委派的角色**（新员工首次登录默认写入 `'member'`，即使其在 `PPT_STUDIO_ADMINS` 中也不污染 DB `users.role`，从而保证从 `.env` 移除 `PPT_STUDIO_ADMINS` 后权限立即失效）。
- `store.upsert_user` 在 `ON CONFLICT(userid) DO UPDATE` 时**保留已有的 `users.role`**（不覆盖后台通过 `set_user_role` 赋予的管理员角色）；`create_login_session` 在 `upsert_user` 之后读取持久化后的 `user = store_module.get_user(userid)` 再构造 `Actor`，确保后台委派的管理员重新登录时立即返回 `isAdmin: true`。

---

## 3. 后端 `/api/admin/*` 接口契约（全部强制 `actor.is_admin` + 写接口强制 CSRF）

所有既有 5 个接口（`GET /api/admin/status`、`POST /api/admin/drain`、`GET /api/admin/usage`、`POST /api/admin/templates/<tid>/visibility`、`GET /api/admin/audit`）保持 100% 向后兼容，并在其基础上补齐以下能力：

### 3.1 `GET /api/admin/overview?days=7`
`days` 取值 `1..90`（默认 `7`）。返回：
```json
{
  "days": 7,
  "since": "2026-12-04",
  "today": "2026-12-10",
  "draining": false,
  "drainReason": "",
  "storage": "sqlite",
  "assetVersion": "191c8b4",
  "queue": { "pending": 0, "running": 1, "maxConcurrent": 6, "lanes": {} },
  "todayCount": 12,
  "periodTotal": 86,
  "activeUsers": 19,
  "totalUsers": 42,
  "disabledUsers": 2,
  "byDay": [{ "day": "2026-12-04", "count": 9 }],
  "byModel": [{ "model": "kimi", "label": "Kimi K3.1 Pro", "count": 62 }],
  "byUserTop": [{ "userid": "alice", "name": "爱丽丝", "count": 14 }]
}
```
> `byDay` 补齐近 `days` 天完整日期序列（无数据的日期 `count: 0`），按日期升序排列；`byModel` 按 `count` 降序排列。

### 3.2 `GET /api/admin/users?q=&role=&status=`
返回全部员工列表（含实时配额与特批信息）：
```json
{
  "items": [
    {
      "userid": "alice",
      "name": "爱丽丝",
      "department": "市场部",
      "role": "member",
      "isEnvAdmin": false,
      "status": "active",
      "firstLogin": 1796800000.0,
      "lastLogin": 1796880000.0,
      "todayUsed": 3,
      "effectiveDailyLimit": 5,
      "effectiveMaxConcurrentProd": 1,
      "activeProduction": 0,
      "override": { "dailyLimit": null, "maxConcurrentProd": null, "note": "" }
    }
  ],
  "total": 1
}
```

### 3.3 `POST /api/admin/users/<userid>/status`
- 请求体：`{"status": "active" | "disabled"}`
- 约束：不可停用自己、不可停用保底超管（`PPT_STUDIO_ADMINS`），否则返回 `400`。
- 行为：更新 `users.status`；若设为 `"disabled"`，同时调用 `store.delete_user_sessions(userid)` 立即踢下线；写审计日志 `admin_user_status`。返回更新后的单个员工对象。

### 3.4 `POST /api/admin/users/<userid>/role`
- 请求体：`{"role": "admin" | "member"}`
- 约束：不可降级自己、不可降级保底超管，否则返回 `400`；已停用用户不可设为管理员（返回 `409`）。
- 行为：更新 `users.role`，写审计日志 `admin_user_role`。返回更新后的单个员工对象。

### 3.5 `POST /api/admin/users/<userid>/override`
- 请求体：`{"dailyLimit": null | 0..1000, "maxConcurrentProd": null | 0..20, "note": "最多120字"}`
- 行为：写入或清除（全部为空时删除行）`user_overrides`，写审计日志 `admin_user_override`。返回更新后的单个员工对象。

### 3.6 `GET /api/admin/settings` 与 `POST /api/admin/settings`
- `GET` 返回：
```json
{
  "effective": {
    "dailyLimit": 5,
    "maxConcurrentProd": 1,
    "maxConcurrentPlan": 2,
    "allowedModels": ["kimi", "deepseek", "deepseek-flash"],
    "allowAiImage": true
  },
  "overrides": {},
  "envDefaults": {
    "dailyLimit": 5,
    "maxConcurrentProd": 1,
    "maxConcurrentPlan": 2,
    "allowedModels": ["kimi", "deepseek", "deepseek-flash"],
    "allowAiImage": true
  },
  "allModels": [
    { "id": "kimi", "label": "Kimi K3.1 Pro" },
    { "id": "deepseek", "label": "DeepSeek V4 Pro" },
    { "id": "deepseek-flash", "label": "DeepSeek Flash" }
  ]
}
```
- `POST`：
  - 若 `{"reset": true}`：清空 `system_settings` 中所有策略项，恢复环境变量默认；
  - 否则校验并保存 `dailyLimit`（`0..1000`）、`maxConcurrentProd`（`0..20`）、`maxConcurrentPlan`（`0..20`）、`allowedModels`（非空且全部在 `MODEL_SELECTIONS` 内）、`allowAiImage`（布尔值）；
  - 写审计日志 `admin_settings_update`，返回最新 `GET /api/admin/settings` 结构。

### 3.7 `GET /api/admin/audit?limit=100&category=all&format=json|csv`
- `category` 支持：
  - `all`：全部
  - `auth`：`wecom_login`、`mock_login`、`logout`
  - `admin`：`admin_*`、`template_visibility`
  - `security`：`status in ('forbidden', 'denied')` 或 `action in ('csrf_failed', 'render_denied')`
- `format=csv` 时返回 `Content-Type: text/csv; charset=utf-8`（带 UTF-8 BOM 方便 Excel 打开，并对 `= + - @` 开头字段前置单引号防 CSV 公式注入），`Content-Disposition: attachment; filename="ppt-studio-audit.csv"`。

### 3.8 策略实时生效联动
- `GET /api/me` 增加 `"policy": {"allowedModels": [...], "allowAiImage": true|false}`（管理员返回全部模型与 `allowAiImage: true`，普通员工返回当前生效策略）；`quota` 字段按 `user_overrides > system_settings > env` 计算。
- `jobs.py` `create_job` 与 `projects.py` `create_postprocess_job(action="redo")`：在企业模式下对普通成员强制校验：
  - `model in policy["allowedModels"]`，否则 `403 model_not_allowed`（"管理员暂未开放所选模型，请改用其他可用模型。"）；
  - `"ai" in options.get("imageUsage", [])` 且 `not policy["allowAiImage"]`，否则 `403 capability_restricted`（"管理员已关闭 AI 配图功能，请取消勾选 AI 配图后重试。"）。
