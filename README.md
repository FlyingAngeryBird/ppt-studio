# PPT Studio

<p align="center">
  <strong>从主题、文档、网页与图片到原生可编辑 PPTX 的一站式 AI 演示文稿工作台</strong>
</p>

<p align="center">
  <a href="LICENSE"><img src="https://img.shields.io/badge/License-MIT-blue.svg" alt="License: MIT"></a>
  <img src="https://img.shields.io/badge/Python-3.10--3.14-3776AB.svg" alt="Python 3.10-3.14">
  <img src="https://img.shields.io/badge/Node.js-20%2B-339933.svg" alt="Node.js 20+">
  <img src="https://img.shields.io/badge/Frontend-Zero--Build%20ES%20Modules-F7DF1E.svg" alt="Zero-Build ES Modules">
  <img src="https://img.shields.io/badge/Mode-Local%20%7C%20WeCom%20Enterprise-6E56CF.svg" alt="Local and Enterprise Modes">
</p>

<p align="center">
  <strong>简体中文</strong> | <a href="README_EN.md">English</a> | <a href="THIRD_PARTY_NOTICES.md">第三方声明与致谢</a> | <a href="studio/API.md">API 文档</a>
</p>

<p align="center">
  <img src="docs/assets/screenshots/home-composer.png" alt="PPT Studio 创作台首页" width="100%">
</p>

---

**PPT Studio** 是一个面向个人与企业团队的 AI 演示文稿生产平台。它把「文档 / 网页 / 图片 / 对话 → 原生可编辑 `.pptx`」封装为完整的 Web 产品体验：前后端零构建负担，内置**通用双核参数化设计系统**、**可控联网研究与事实溯源**、**活态草图预览舞台**、**并发 Chromium 视觉巡检**、**站内全屏可视化精修台**、**操作系统级任务沙箱隔离**，并支持在**单机模式**与**企业微信多租户模式**间无缝切换。

> 演示文稿核心生成与导出引擎基于开源项目 [PPT Master](https://github.com/hugohe3/ppt-master)（MIT），Agent 执行运行时基于 [DeepSeek Harness CLI (`@deepseek-ai/dsh`)](https://github.com/deepseek-ai/deepseek-harness)（MIT）。完整第三方引用、源码微调披露与协议边界请见 [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md)。

---

## 目录

- [产品界面与图文展示](#产品界面与图文展示)
- [核心特性](#核心特性)
- [系统架构](#系统架构)
- [快速开始](#快速开始)
- [模型与凭据配置](#模型与凭据配置)
- [进阶模式与企业部署](#进阶模式与企业部署)
- [安全与任务隔离](#安全与任务隔离)
- [目录结构](#目录结构)
- [文档导航](#文档导航)
- [自动化测试与维护](#自动化测试与维护)
- [参考项目、引用与致谢](#参考项目引用与致谢)
- [开源协议](#开源协议)

---

## 产品界面与图文展示

### 1. 通用双核设计系统 2.0 · 多视觉风格真实渲染样张
内置 **5 套标准基座主题**、**18 套视觉风格色板** 与 **19 种参数化自适应版式**，按系统字体 FreeType 字宽精准折行并同步输出 **PowerPoint 原生图表与原生表格**，兼顾商务极简、纸墨手记、工程蓝图与杂志编辑等多元表达。

![通用双核设计系统多视觉风格样张](docs/assets/screenshots/showcase-styles.png)

### 2. 深度对话策划 · 金字塔结构化蓝图确认
选择「深度制作」后，系统先对齐受众目标，再生成按篇章组织的金字塔逐页大纲与数据预览；支持在确认前直接修改单页标题、正文、讲稿、切换视觉主题并随时增删参考资料。

![深度对话策划与金字塔蓝图确认卡](docs/assets/screenshots/conversation-blueprint.png)

### 3. 站内全屏可视化精修台（零构建原生 ES 模块）
成品可直接在浏览器内打开四区可视化精修工作台：左侧多页缩略图拖拽调序/复制/删除，中央画布支持 8 向控制柄缩放、对齐吸附、双击原位改字与无级缩放，右侧属性检查器实时调节坐标、配色、圆角、透明度与图层顺序，并一键发布保留历史版本的新版 PPTX。

![站内全屏可视化精修台](docs/assets/screenshots/visual-editor.png)

### 4. 模板广场 · 四类模板跨类自由拼装
默认日常 16:9 汇报无需选模板即可极速出稿；需要特定画幅、论证套路或企业品牌时，可在模板广场按「内容打法 / 页面版式 / 设计 Skill / 成套方案」跨类叠加，也支持上传参考 `.pptx` 自动提取沉淀为团队复用模板。

![模板广场与跨类拼装](docs/assets/screenshots/templates-gallery.png)

### 5. 企业微信多租户管理后台（可选企业模式）
将 `PPT_STUDIO_AUTH_MODE=wecom` 开启后，管理员侧栏自动呈现 4 标签页治理工作台：实时查看今日与近 7 日制作趋势、模型占比、员工日额度特批、全局策略免重启热更新、模板共享治理、防注入 CSV 审计日志导出，以及零中断发版排空控制（Drain Mode）。

![企业微信多租户管理后台](docs/assets/screenshots/admin-console.png)

---

## 核心特性

### 1. 多模态全场景创作工作流
- **快速制作（Quick）与深度制作（Standard）双模式**：既支持一句话或拖入资料后一步直出，也支持两阶段策划对话（先对齐目标受众与核心论点，再确认逐页结构化方案与视觉风格，支持对话中动态补传/替换/移除参考资料）。
- **六大创作路线**：
  - **新建演示（对话 / 文档 / 网页）**：支持 Markdown、Word（`.docx`）、Excel（`.xlsx`）、PDF、纯文本及网页 URL 自动抓取转换与多轮复用。
  - **图片转可编辑 PPTX**：内置本地 RapidOCR 与分层重建流程，自动将页面图片或拼图拆解并重建为可编辑文字图层与独立底图，配合并排视觉对照验收。
  - **旧稿美化**：1:1 保持原稿文字、页数与页序，重构整套视觉设计。
  - **编辑原稿**：保留原 `.pptx` 母版与未改动页（逐字节无损保留），仅定向修改指定页面。
  - **模板提取**：从参考 `.pptx` 提炼品牌配色、母版版式或设计 Skill，经自动注册与试装校验后入库「模板广场」。

### 2. 通用双核设计系统（Universal Dual-Engine 2.0）
- **参数化排版引擎（16:9 商务汇报极速高保真）**：
  - 基于金字塔语义蓝图，内建 **5 套标准基座主题**（`platinum`、`obsidian`、`editorial`、`analytics`、`clarity`）、**18 套真实视觉风格色板**（极简瑞士、纸墨手记、工程蓝图、玻璃拟态、暗夜科技、黑板粉笔、数据新闻、水墨国风等）及 **19 种参数化自适应版式**（封面、章节页、KPI 指标网格、多柱框架、对比、时间轴、漏斗、四象限、架构栈、飞轮、原生图表、原生表格等）。
  - 基于 FreeType 系统字宽测量实现精准断行与分字段自适应缩字，编译毫秒级完成，并将图表与表格同步编译为 **PowerPoint 原生可编辑图表/表格对象** 与讲稿备注。
- **自由绘制 SVG 路线**：无缝承接非 16:9 画幅（4:3、小红书 3:4、竖版 9:16、1:1 方图、公众号头图、A4）、企业固定母版、手绘/定制视觉与精细动效。

### 3. 可控联网研究与证据溯源
- 支持**闭卷模式**（严格限定在用户上传材料内）与**授权联网查证**。
- 可通过 `PPT_STUDIO_RESEARCH_PLANNING` 开启结构化研究规划：逐题拆分、抓取公开网页原文校验摘录、绑定 `F001` 级逐页引用来源，并支持在原对话中保留已核实进度断点续查与重试。

### 4. 实时预览、并发视觉巡检与三层自愈导出
- **四幕「活态草图画布」**：通过共享引用计数 SSE 枢纽实时同步制作进度、已规划大纲与逐页渲染缩略图（含心跳保活、断线指数退避重连与切回校准）。
- **并发 Chromium 视觉巡检**：使用单浏览器实例 `async_playwright` 并发渲染页面供模型读图复核，有效修改自动使旧收据失效。
- **三层自愈原生导出**：导出前由 `svg_sanitizer.py` 执行确定性 XML/SVG 清洗，遇到原生表格/图表校验异常时按「确定性毫秒级自愈 → 同会话 AI 修正 → 仅对报错元素精确去标兜底」三段闭环处理，避免最后一步失败；同时支持 **PDF** 与 **PNG ZIP** 隔离导出及历史版本回溯。

### 5. 站内全屏可视化精修台
- 零第三方前端框架依赖，浏览器直接打开全屏四区精修工作台：
  - 元素单击、父级卡片组选择、框选多选与右键重叠图层拾取；
  - 画布拖拽移动、8 方向缩放手柄、方向键微调与智能对齐吸附参考线；
  - 双击原位多行改字（联动字宽折行）、31 款字体实时预览、2D 与本页配色板、本地上传换图（文件头校验与独立 `clipPath` 同步）；
  - 图层上下调整、多选批量对齐分布、无级缩放平移、多步 Undo/Redo；
  - 左侧缩略图拖拽调页序、复制页、删除页（自动同步演讲备注、旁白与动效），并保护原生图表/表格整组结构；
  - 支持对已发布作品发起**单页 AI 重做**与**补配旁白**，发布新版本时自动保留历史导出。

### 6. 单机开箱即用 & 企业微信多租户治理
- **单机模式（默认 `PPT_STUDIO_AUTH_MODE=local`）**：回环监听、SQLite WAL 持久化、双通道 FIFO 队列（规划队列与制作队列解耦），重启后自动恢复排队与已落盘进度。
- **企业模式（`PPT_STUDIO_AUTH_MODE=wecom`）**：面向 200–300 人团队的企业微信工作台部署——支持企微 OAuth2 静默免登与外部浏览器扫码登录（硬拦截外部与离职账号）、全链路多租户数据隔离、模板私有/企业共享 ACL、单用户并发与北京时间自然日配额、4 标签页管理员后台（概览运维与发版优雅排空、员工特批与停用踢下线、全局策略热更新、模板治理与防注入 CSV 审计日志导出）及完备的 Ubuntu 24.04 / Nginx / systemd 生产部署套件。

---

## 系统架构

```mermaid
flowchart LR
    subgraph Web["前端 · 零构建原生 ES Modules (studio/web/)"]
        UI["创作台 · 对话策划 · 活态预览 · 模板广场"]
        Editor["全屏可视化精修台 (visual-editor.js)"]
        Admin["企业管理后台 (admin.js · 企业模式管理员)"]
        SSE["共享 SSE 枢纽 (sse.js)"]
    end

    subgraph Backend["Studio 后端 · Python HTTP / SSE 服务 (studio/)"]
        API["API 路由与流式响应 (api/)"]
        Svc["业务编排 · 交付校验 · 三层自愈导出 (services/)"]
        DS["通用双核设计系统 2.0 (design_system/)"]
        Infra["SQLite WAL · 双队列 · 企微鉴权 · 配额审计 (infra/)"]
        Src["素材转换 · 网页抓取 · 事实溯源 · 断点恢复 (sources/)"]
    end

    subgraph Sandbox["OS 级任务隔离 (macOS Seatbelt / Linux Bubblewrap + slirp4netns)"]
        Engine["DeepSeek Harness CLI (@deepseek-ai/dsh) + 9 项运行策略"]
        PM["PPT Master 引擎 (工作流 · 脚本 · 12,027 图标 · 186 音效 · 原生 PPTX 导出)"]
        Chrome["Playwright / Chromium 并发巡检与 PDF/PNG 导出"]
    end

    UI --> API
    Editor --> API
    Admin --> API
    SSE <--> API
    API --> Svc
    API --> Infra
    Svc --> DS
    Svc --> Src
    Svc --> Engine
    Engine --> PM
    Svc --> Chrome
```

---

## 快速开始

### 环境要求

- **操作系统**：macOS（Apple Silicon / Intel）或 Linux（推荐 Ubuntu 22.04 / 24.04）
- **Python**：`3.10` – `3.14`（如安装 `uv`，`setup.sh` 会自动加速创建虚拟环境）
- **Node.js**：`20+`（运行 DeepSeek Harness CLI）
- **Linux 任务隔离依赖（仅 Linux 必需）**：`bubblewrap`、`slirp4netns`、`libseccomp`（及发行版允许的非特权用户命名空间）

### 1. 克隆并安装依赖

```bash
git clone https://github.com/FlyingAngeryBird/ppt-studio.git
cd ppt-studio

# 基础安装（Python 虚拟环境、PPT Master 依赖、RapidOCR、DeepSeek Harness CLI）
./setup.sh

# 如需启用视觉巡检、图片重建对照、PDF / PNG ZIP 导出（推荐）：
./setup.sh --with-visual-review
```

### 2. 初始化默认模型路由与环境变量

```bash
dsh_home="${PPT_STUDIO_DSH_HOME:-$PWD/engine/.dsh-home}"
mkdir -p "$dsh_home/profiles/headless"
test -e "$dsh_home/profiles/headless/cordis.patch.yml" || \
  cp engine/cordis.patch.yml.example "$dsh_home/profiles/headless/cordis.patch.yml"
```

编辑生成的 `studio/.env`（以及单独调用 Harness 所需的 `engine/.dsh-home/.env`），填入你使用的模型服务 API Key（至少配置一项主模型凭据）。

### 3. 启动服务

```bash
./start.sh
```

打开浏览器访问 **`http://127.0.0.1:7900`**。

### 4. 健康检查

```bash
# 检查服务、引擎、任务隔离与可选能力状态
curl -s http://127.0.0.1:7900/api/health

# 本地校验 Harness 模型路由配置
PPT_STUDIO_DSH_HOME="$PWD/engine/.dsh-home" ./engine/dsh.sh headless --dump-config
```

---

## 模型与凭据配置

凭据与配置按优先级读取：`进程环境变量` > `studio/.env` > `ppt-master/.env`（仅引擎白名单项）。完整变量清单见 [`.env.example`](.env.example)。

| 类别 | 关键环境变量 | 说明 |
| --- | --- | --- |
| **默认模型（Kimi K3.1 Pro）** | `VOLCENGINE_API_KEY` | 配合 `engine/cordis.patch.yml.example` 接入火山方舟 Agent Plan |
| **DeepSeek 模型** | `DEEPSEEK_API_KEY` | 支持创作台切换 `DeepSeek V4 Pro` / `DeepSeek Flash` |
| **网络搜图（可选）** | `PEXELS_API_KEY`、`PIXABAY_API_KEY` | 未配置时自动回退至 Openverse 公开图库 |
| **AI 配图（可选）** | `IMAGE_BACKEND` 及对应 `*_API_KEY` | 支持 OpenAI / Gemini / Volcengine / Qwen / Zhipu / MiniMax / Tencent 等 |
| **语音旁白（可选）** | `OPENAI_API_KEY` / `ELEVENLABS_API_KEY` / `COSYVOICE_API_KEY` 等 | 支持内置 Edge 音色及多服务商 TTS 旁白合成 |
| **服务端口与并发** | `PORT`、`PPT_STUDIO_CONCURRENCY`、`PPT_STUDIO_PLAN_CONCURRENCY` | 默认监听 `127.0.0.1:7900` |
| **运行数据目录** | `PPT_STUDIO_DATA_DIR` | 默认 `./data`（SQLite、任务快照与服务日志） |
| **高级研究规划（可选）** | `PPT_STUDIO_RESEARCH_PLANNING` | 默认关闭；设为 `1` 或 `2` 为新建深度对话开启结构化研究规划协议 |
| **超时控制** | `PPT_STUDIO_PLAN_TIMEOUT_MIN`、`PPT_STUDIO_JOB_TIMEOUT_MIN` | 默认规划 5–12 分钟、制作 45 分钟 |

> 提示：所有 `.env`、运行数据库 `data/`、上传文件 `ppt-master/inputs/`、生成作品 `ppt-master/projects/` 与本地提取模板默认均由 `.gitignore` 忽略，请勿提交真实密钥。

---

## 进阶模式与企业部署

默认启动为单机本地模式（`PPT_STUDIO_AUTH_MODE=local`）。如需部署为面向公司内部的多用户服务：

1. 将 `PPT_STUDIO_AUTH_MODE=wecom` 并配置 `WECOM_CORP_ID`、`WECOM_AGENT_ID`、`WECOM_SECRET`、`PPT_STUDIO_BASE_URL` 与 `PPT_STUDIO_ADMINS`。
2. 生产部署套件位于 [`deploy/`](deploy/)：
   - [`deploy/setup-ubuntu.sh`](deploy/setup-ubuntu.sh)：Ubuntu 24.04 环境初始化、中文字体与 AppArmor / Bubblewrap 放行配置
   - [`deploy/nginx-ppt-studio.conf`](deploy/nginx-ppt-studio.conf)：HTTPS 反向代理与 SSE 零缓冲配置
   - [`deploy/ppt-studio.service`](deploy/ppt-studio.service)：`systemd` 守护单元
   - [`deploy/release.sh`](deploy/release.sh) / [`deploy/rollback.sh`](deploy/rollback.sh)：优雅排空、热备份、原地发版与失败自动回滚
   - [`deploy/backup-and-clean.sh`](deploy/backup-and-clean.sh)：定时热备与历史运行区清理
3. 详细设计与企业微信配置清单见：
   - [企业版多租户架构说明](docs/ENTERPRISE_ARCHITECTURE.md)
   - [企业管理后台 v1 规范](docs/ADMIN_CONSOLE_V1.md)
   - [IT 企业微信对接与部署指南](deploy/IT_WECOM_SETUP_GUIDE.md)

---

## 安全与任务隔离

PPT Studio 默认拒绝在无操作系统隔离的情况下启动 Agent 任务进程（可通过 `/api/health` 查看 `engine.isolation` 状态）：

- **macOS**：采用系统 **Seatbelt** 内核围栏。任务子进程仅可访问自身专属临时工作区与只读依赖，无法读取宿主机回环服务、父级 Git 仓库或其他任务数据；所有公网 HTTP(S) 请求均经 Studio 专属受控转发器，自动继承系统代理并校验公网 IP（针对 `198.18.0.0/15` 等合成 DNS 启用经 TLS 校验的 DoH 解析），阻断向本机回环与内网网段的 SSRF 重定向。
- **Linux**：采用 **Bubblewrap** + **slirp4netns** + **libseccomp** 非特权命名空间与网络隔离，进程能力集清空且拦截越界链接。Ubuntu 24.04 如因默认 AppArmor 策略阻止用户命名空间，请参考 [`deploy/setup-ubuntu.sh`](deploy/setup-ubuntu.sh) 配置应用级放行规则。

---

## 目录结构

```text
ppt-studio/
├── README.md / README_EN.md      中英文项目说明
├── LICENSE                       MIT 开源协议（PPT Studio 自身代码）
├── THIRD_PARTY_NOTICES.md        完整的第三方项目、素材、依赖与方法论引用声明
├── AGENTS.md                     仓库工程规范与 AI 协作指南
├── setup.sh / start.sh           跨平台一键安装与启动脚本
├── .env.example                  环境变量配置参考
├── studio/                       PPT Studio 核心应用（Python 后端 + 原生 JS 前端）
│   ├── server.py / engine.py     HTTP/SSE 服务与引擎门面
│   ├── config.py                 动态路径与环境配置解析
│   ├── api/                      HTTP 路由、上传、SSE 与流式导出响应
│   ├── services/                 任务、作品、模板、发布、自愈清洗与可视化精修
│   ├── design_system/            通用双核设计系统（5 主题 / 18 风格色板 / 19 版式）
│   ├── engine_core/              Harness 执行器、OS 沙箱、代理转发、并发渲染巡检
│   ├── sources/                  文档/网页转换、事实取证、研究规划与断点恢复
│   ├── infra/                    SQLite WAL、双队列、企微客户端、认证与配额
│   ├── web/                      零构建前端页面、9 份 CSS 与 24 个原生 ES 模块
│   ├── API.md                    HTTP / SSE 接口契约
│   └── tests/                    79 个自动化测试模块（535 项用例）
├── engine/                       DeepSeek Harness 启动与策略层
│   ├── dsh.sh / mac-fix.sh       跨平台启动包装与 macOS 原生模块签名修复
│   ├── package.json              @deepseek-ai/dsh 依赖锁定
│   ├── cordis.patch.yml.example  无密钥模型路由配置模板
│   └── policies/                 9 项 Cordis 运行策略（沙箱、取证、配额、交接、巡检预算等）
├── ppt-master/                   上游 PPT Master 引擎（MIT，保留完整 LICENSE 与文档）
│   └── skills/ppt-master/        工作流规范、转换/导出脚本、模板、图标与音效库
├── deploy/                       Ubuntu / Nginx / systemd 企业生产部署与回滚套件
├── scripts/                      运行时清理、画廊验证与离线压测工具
└── docs/                         设计系统、企业架构、管理后台、运维回退与架构记忆
```

---

## 文档导航

- [第三方声明、引用与致谢](THIRD_PARTY_NOTICES.md)
- [HTTP / SSE 接口契约](studio/API.md)
- [通用双核设计系统文档](docs/UNIVERSAL_DESIGN_SYSTEM.md)
- [架构地图](docs/memory/ARCHITECTURE_MAP.md) · [架构决策记录 (ADR)](docs/memory/DECISIONS.md) · [版本变更记录](docs/memory/CHANGELOG.md)
- [企业版多租户架构](docs/ENTERPRISE_ARCHITECTURE.md) · [企业管理后台规范](docs/ADMIN_CONSOLE_V1.md) · [IT 企微部署指南](deploy/IT_WECOM_SETUP_GUIDE.md) · [版本回退指南](docs/ROLLBACK.md)

---

## 自动化测试与维护

### 运行完整测试套件

测试在完全隔离的临时数据库、工作区与假引擎下运行，不消耗外部模型额度：

```bash
# 运行 Studio 全量自动化测试（535 项）
ppt-master/.venv/bin/python -m unittest discover -s studio/tests -v

# 运行 PPT Master 上游脚本测试（1,355 项）
ppt-master/.venv/bin/python -m unittest discover -s ppt-master/skills/ppt-master/scripts/tests -v
```

### 离线清理历史任务临时区

```bash
# 先预览可安全回收的终态任务临时目录
ppt-master/.venv/bin/python scripts/cleanup_runtime.py --dry-run

# 停止服务并确认清单后执行回收（保留作品、日志与恢复草稿）
ppt-master/.venv/bin/python scripts/cleanup_runtime.py --apply
```

---

## 参考项目、引用与致谢

PPT Studio 站在众多优秀开源项目与设计思想的肩膀上，在此向以下项目、作者与社区致以诚挚感谢（详细版本号、许可证原文、局部微调清单及合规说明见 [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md)）：

- **核心生成引擎**：[**PPT Master**](https://github.com/hugohe3/ppt-master)（Hugo He，MIT）—— 提供高质量 SVG-to-PPTX 原生转换、原生图表/表格规范、静态质检、素材转换管线及丰富的模板资产。
- **Agent 运行时**：[**DeepSeek Harness (`@deepseek-ai/dsh`)**](https://github.com/deepseek-ai/deepseek-harness)（DeepSeek，MIT）—— 提供可插拔的 Cordis 插件架构与 headless Agent 执行引擎。
- **内建开源图标与音效（经由 PPT Master 集成）**：
  - [CHUNK Icons](https://www.figma.com/community/file/1327310800295849271/chunk-icons)（Noah Jacobus，CC BY 4.0） · [SVG Repo](https://www.svgrepo.com/)
  - [Tabler Icons](https://github.com/tabler/tabler-icons)（Paweł Kuna，MIT）
  - [Phosphor Icons](https://github.com/phosphor-icons/core)（Phosphor Icons，MIT）
  - [Simple Icons](https://github.com/simple-icons/simple-icons)（CC0 1.0，各品牌商标权归原所有者所有）
  - [Kenney Interface Sounds & UI Audio](https://kenney.nl/)（Kenney Vleugels，CC0 1.0） · [BigSoundBank](https://bigsoundbank.com/)（Joseph Sardin，CC0 1.0）
- **核心生态与工具库**：[python-pptx](https://github.com/scanny/python-pptx)、[lxml](https://lxml.de/)、[Pillow](https://github.com/python-pillow/Pillow)、[Playwright](https://github.com/microsoft/playwright-python) & Chromium、[RapidOCR](https://github.com/RapidAI/RapidOCR)、[openpyxl](https://openpyxl.readthedocs.io/)、[python-docx](https://github.com/python-openxml/python-docx)、[BeautifulSoup4](https://www.crummy.com/software/BeautifulSoup/)、[curl_cffi](https://github.com/lexiforest/curl_cffi)、[Bubblewrap](https://github.com/containers/bubblewrap)、[slirp4netns](https://github.com/rootless-containers/slirp4netns)，以及可选 PDF 转换依赖 [PyMuPDF](https://pymupdf.readthedocs.io/)（AGPL-3.0）。
- **结构化表达与设计方法论参考**：
  - **金字塔原理（The Pyramid Principle）** — Barbara Minto（参考用于通用双核语义蓝图的结论先行与证据结构设计）
  - **CRAP 设计原则（对比、重复、对齐、亲密性）** — Robin Williams《写给大家看的设计书》（经由 PPT Master 融入排版审美与巡检标准）

---

## 开源协议

| 范围 | 许可证 | 说明 |
| --- | --- | --- |
| **PPT Studio 自身代码**（`studio/`、`engine/policies/`、`deploy/`、`scripts/` 等） | **[MIT License](LICENSE)** | Copyright (c) 2026 FlyingAngeryBird |
| **`ppt-master/` 上游引擎子树** | **[MIT License](ppt-master/LICENSE)** | Copyright (c) 2025-2026 Hugo He（含 2 项局部性能优化微调，详见 [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md)） |
| **`@deepseek-ai/dsh`（DeepSeek Harness CLI）** | **MIT License** | Copyright (c) 2026 DeepSeek，通过 `engine/package.json` 按需安装 |
| **内建第三方图标与音效资源** | **CC BY 4.0 / MIT / CC0 1.0** | 遵循各原始素材许可与商标声明，详见 [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md) |
| **可选 PDF 解析依赖 `PyMuPDF`** | **AGPL-3.0** | 仅解析 PDF 源材料时需安装；若连同其一起再分发或提供托管服务请注意 AGPL-3.0 合规要求 |
