# 架构地图

## 2026-12-17 · 生成稿发布与断点续导

`services/publication.py` 不再向成品核验传入研究方案或确认蓝图。`services/delivery.py` 检查 PPTX、预览、画幅和原生对象的文件结构，按需核实演讲备注或音频部件。发布路径仍核对交接摘要与目标页数。`engine_core/finalize.py` 对 `exportSource` 复用已保存稿，跳过制作阶段的整稿评价与讲稿同步。

## 2026-12-17 · C1 目标与正文

`sources/authoring_requirements.py` 从真实用户要求保留短必答项，沿任务链传给写稿提示。原片段与标识存在私有任务字段。试用目标以明确意图替代纯占位值，只有真实澄清缺口才追问。仅在现有资料与正文核对通过、模型明确声明可确认且纯粹缺少导读时，由 `runner.py` 从已核对方案生成简短导读。

研究 2 的 `handoff` 在原有核对通过后用实际蓝图及大纲重算缺项。方案卡和预览使用 `planCoverage` 的状态、类型和页码。用户要求片段与来源编号出现在已授权的研究详情，原始片段不随公开任务或 SSE 返回。编辑预览与确认复用现有核对入口。

试用方案缺导读且正文未通过核对时，同一次既有纠正可同时说明需保留的内容、任务目标页数及已识别的结构缺陷。内容页或结尾页命中主论证、背景引用错误时，并列提醒两项原有约束。没有新增尝试，也无需修改旧任务的数据格式。见 [Studio API](../../studio/API.md)。

## 2026-12-17 · C0 会话内写作试验

新建研究协议 2 的 Standard 对话和文档可显式设置 `PPT_STUDIO_AUTHORING_C01=1`。`services/jobs.py` 在根任务保存私有 `authoringTrial`，后续轮次用既有任务链继承。`sources/authoring_trial.py` 对两条方案路线提供对应阶段的写作提示，沿用原模型调用、输出契约、权限和生命周期。

## 2026-12-16 · v2 B 取材和成品核对

研究 2 的网页工具给实际查询分配问题标识，并在现有私有 `researchPlan` 保存允许恢复的候选、已读原文和摘录。附件由任务装配路径读取。`sources/authoring_content.py` 从蓝图或大纲提取逐页实引，为相合的附件内容登记材料出处，保存确认内容。确认时重跑检验，失败时原方案仍可打开。发布前 `services/delivery.py` 按 PPTX 清单的实际顺序读取标题、可见数值和启用的讲稿。方案和原生表格共用表头单位、同行指标和数值的识别规则。候选、原文和确认内容留在私有状态，既有研究详情仅返回经允许的摘录与页面关联。

## 2026-12-16 · 会话范围与研究失败恢复

`topic_research.version` 按持久化版本路由。`PPT_STUDIO_RESEARCH_PLANNING=2` 仅为新建 Standard dialog/doc 分配协议，`1` 继续分配原版，默认关闭。显式禁用联网或限定附件时，服务保存边界并关闭网页工具、链接预取和网络搜图，资料替换继承边界。

研究 2 在私有 `researchPlan` 中留存工具实际返回的候选网址及问题、查询和视角。自动续行或用户重试只在当前有权外查且问题仍待核实时恢复候选，摘录仍由插件校验。自动续行和方案修正使用原任务的截止时间、搜索和读取额度。`/api/conversations` 只对研究 2 可重试的失败会话增加 `retryable: true`，首页可继续原会话。见[接口文档](../../studio/API.md#2-get-apiconversationslimit20)。

## 2026-12-16 · 目标阶段和研究摘要

新流程的目标指令标注 nextResearch（public、materials、auto、conflict）。用户已要求外查而模型仍要求再次授权或先给公开资料时，runner 允许在原会话和截止时间内纠偏一次，仍由模型回答是否准备好。边界冲突须先澄清。研究摘要的 unresolved 和 researchProgress.pending 共用未完成问题集。

## 2026-12-16 · 对话研究详情

`services/jobs.py:conversation_research` 校验根与轮次权限后返回受限投影。见 [API](../../studio/API.md)。`conversation-research.js` 只把原文和分析渲染到当前对话 DOM。任务与事件只新增计数。历史详情按需读取，切换对话后丢弃迟到响应。

## 2026-12-16 · 深度制作研究

`services/jobs.py` 在开启 `PPT_STUDIO_RESEARCH_PLANNING=1` 时为新建 dialog/doc 制作对话登记 `researchVersion=1` 并随轮次继承。关闭开关只影响新会话，老会话和 Quick 保持原协议。目标的 decision、hypothesis 与私有 researchGoal 对应。研究插件接收有序 items，沿用 tool-web、预执行预算、原文校验和每项 7600 字节的宿主回执。并列单查询独立返回，禁止自动附带用户原问题。轻查 1 搜 2 抓，综合查按未完成关键问题数加 2 设置上限，至少 4 次、最多 14 次，抓取上限为搜索两倍。取消、瞬态重试及一次定向补查共用原截止时间和已用额度。

`sources/research_plan.py` 保管问题、材料 M 编号、公开 F 编号、分析、分歧、排除理由和逐页映射。runner 每次通过回执后经既有任务持久化路径更新私有 researchPlan，不依赖临时目录。确认时复检主线和页级引用，制作仅向原事实文件投影使用的公开证据。追加材料可沿用已核实结果，替换、移除和收紧闭卷重置研究。

- `web/js/app.js` 从已有会话的 `assetVersion` 显示资源短号。`scripts/verify_studio_ui.py` 在独立检出的本机单用户预览比对服务和指定提交。它仅发回环 GET，不跟随跳转，不读取任务、素材和作品，不对企业登录页绕过鉴权。

- `studio/web/js/conversation-progress.js` 更新制作对话的四步进度及等待卡片。`conversation.js` 仍使用原有任务快照、SSE 与轮询恢复。子阶段取自活动和里程碑，排队、停止、接收草稿和实际预览分别处理。模板和按钮常驻页面，进度更新时保留键盘焦点，不增加请求。

- `trends.quarter_gaps` 将明示的季度环比和紧随的同期判断与唯一的缺测表格相连。`editorial.assess` 对可识别的已有数值进行排除后，用 `quarter_basis` 和原有 `related` 页码提示，严格写入口保持原状。

- `universal.repair_scope` 只在新稿允许缩小修复范围。交付后改稿或在已有设计方案上追问时，错误页并不能确定用户的修改范围，仍使用整份提案、原校验与再次确认。

- `textEdits` 对章节允许 `section.title`、`section.question`，`page` 必须是相应章节的第一页。编排器从章节元数据派生目录与各页眉题，不能用此入口替换章节结构或指定文件。

- `engine_core/events.DraftStream` 只跟踪当前制稿步骤的 `text` 事件，`drafting` 和 `draft_received.received` 区别于 `slide_ready`。有完整草稿页时可得 `timings.firstDraftPage`，由引擎启动至首次观察到页面对象计时，`firstPreview` 保持原意义。

- `web/js/draft-compare.js` 由 `draft-edits.js` 调用。每次查看其它受影响页时沿用同一意向和修改内容重新校验，版本或回执变化不替换图像。对照只有当前两张内存图片，关闭后无浏览器本地存储。

- `POST /api/blueprint-preview` 及 `POST /api/jobs/{id}/draft` 的 `preview` 操作可传顶层 `previewPage`。省略为原返回，0 选择首个受影响页面，正整数仅限受影响页。可选的 `layoutPreview` 提供 `pages`、单页 `page`、图位 `reserved` 和两份 Base64 SVG（`before`、`after`），空页表表示画面未变化，绘图异常标为 `unavailable`。仅 `engine_core/draft_preview.py` 调用本地编排器，不接收任意 SVG 或文件路径。

- `studio/design_system/trends.py` 只在 `editorial.assess` 复核时解析表格的明确数值与季度短标。核对图表、表格、正文、讲稿及趋势的依据。可写的跨页联动仍经 `claims` 与 `revisions` 的独立严格路径，不以推断结果改写原稿。

- `composition._headline` 只在不增加行数且可测量的情况下平衡中文断句。`layouts.chart` 为无缺失的短单序列折线同步提供 SVG 预览和原生样式，旧稿和密集图沿用原来的配置。

- `universal._visual_fields` 只从主题适配与复用比较中排除 `notes` 和 `imagePrompt`。实际引用的本地配图由 `compiler.image_source` 统一约束读取范围，在方案存档写可选 `imageDigests` 并纳入 `draftHash`。旧档无摘要时对带图页重新编译一次，讲稿仅在对应页全部未变时才沿用。

- `ppt-master/skills/ppt-master/scripts/project_management/cli.py` 在两个页面上下文命令内加载 `page_context`，项目初始化不再预先加载工作簿和结构化模板转换依赖。对外的 `project_manager.py` 参数与完整性检查不变。

- `Fidelity.preparing` 只暂存同任务当次渲染字节，`render` 在静态检查后按当前输入取用。`PPT_STUDIO_PARALLEL_PREVIEW=0` 关闭并行。两条路径保留并发上限、复核登记与备注同步。

- `blueprint.PROTOCOL` 由篇章和单页契约组成。`universal.protocol(job, repair=True)` 仅带页内字段及当前资源、引用规则。`editorial.source_cues` 从本次简报抽取有限的数量与条件提示，正文事实和取舍由用户输入决定。

- `design_system.blueprint.InvalidPage` 带出局部字段错误的页码。`engine_core/repairs.py` 限定候选页集合，按原始篇章与页码取回指定页，拒绝错页、重复、删除数据对象或改篇章页数的局部回复。`runner` 在同会话最多两次纠错内执行，修复后仍走 `validated` 和相应路径的排版与交付检查。

- `verify_design_system_gallery.py --focus` 额外从生成的 PPTX 内核对具名组合对象及中文校对语言。新编排的分组边界使用两位精度，仅影响可编辑分组元数据。历史组、回退排版及图表原生替换框保留原精度。

- 参数化方案的 `composition` 与 `deliveryMode` 同时进入主题适配、页面渲染和修订复用判断。`studio/design_system/composition.py` 用单独画布严格试排 `focus-v1`，失败时由 `layouts.compile_slide` 从干净画布走原版式。`scripts/verify_design_system_gallery.py --focus` 检查新构图，默认路径保留原图集。

`services/draft_copies.py` 处理 `POST /api/jobs/{id}/draft`。有 `draftHash` 的成稿核验访问权、交付文件和蓝图后，可从原稿另建作品。`engine_core/workspace` 复制后复验，`publication` 检查内容与原生数据。`web/js/draft-copy.js` 在交付页和制作对话中复用逐页编辑器。

`web/js/draft-edits.js` 管理当前方案的内存编辑与预览版本。`conversation.js` 使用原有确认卡和交付操作，不将编辑原文存入浏览器历史。`production.js` 的成稿复核可跳转至对应的制作预览。

`POST /api/blueprint-preview` 经 `api/routes.py`、`server.py` 到 `services/jobs.preview_blueprint`，在锁内取当前方案，锁外预检排版。`design_system/revisions.py` 只修改方案深副本中的指定字段并计算变化，联动仅基于 `claims` 的显式关系。确认时重算摘要，交付继续使用原有检查和队列。

`design_system/story.py` 按制作要求生成用途与论证提示，`claims.py` 提取带时期、指标和单位的显式数值，`editorial.py` 计算整稿复核。`engine_core/universal.review_summary` 在方案和编译后返回 `review`，不在计时日志记录输入或正文。`deliveryMode` 仅在用途明确时随蓝图保存。

`design_system/compiler.Slide._balance_tail` 仅在允许均衡且末行明显过短时，依据原始文本及 PPT Master 的受保护文字单元重排末两行。保留上文、字号、行数、手工换行和原有宽度限制。封面目录问句也可使用此逻辑。

新创作、重新规划及用户修改标题时执行新增的确定性数字核对。直接制作服务端留存的已确认方案时，新增算术冲突仅在日志标记页码，避免旧方案在没有模型修复机会时无法继续。原有数据结构、事实编号、主题及交付检查照常执行。

`engine_core/render_review.py` 将每个 Chromium 工作页的 Pillow 空白检测移交给 `asyncio.to_thread`。每个已有工作页只等待一份检测，成功后才替换 PNG。保留并发上限、离线上下文、截图与登记规则。

确认方案时，`engine_core/universal.feasible_themes` 在进程内保留最近写入的 512 个全主题排版通过摘要。键覆盖页面实际排版字段、封面目录、图片占位、主题与引擎根目录。任何失败、跳过或内容变化都不能产生新通过记录。

`POST /api/agent-turns` 在深度逐页确认时可附 `confirmed.pageTitles`，只接受服务器已有方案的页码和标题。确认卡可查看图表原始点、表格、指标与备注。标题暂存在当前页面内，确认后随新任务保存。

PPT Master 的 DrawingML 字宽估计只为单字素全宽汉字和指定标点复用固定字宽，单书写系统的安全余量复用本次计算的原始推进量。组合符、连字、半角和复杂脚本仍经过原算法。

通用蓝图允许相邻图表但仍校验数据重复。柱、折线和面积图上限 24 类，长标签超限请求调整。折线含缺失值时绘制独立数据点。多柱页若各项锚点是同顺序的一至两组百分比，尝试同尺度条形对照，内容过长时沿用原排版。

通用制稿的 `universal.validated` 在结构验证后执行 `design_system/consistency.py`。识别限定格式的季度环比、年度同比、主证据同指标金额冲突和两期合计，利用现有单页纠错轮次，资料缺失与不明确口径不作推断。非通用制稿不进入该路径。

发布时 `deploy/release.sh` 读取回环 `/api/health`。队列统计与 `draining` 在接收任务的锁内一起读取。主进程排空后，运行与排队任务均为零才允许热备。脚本校验数据库副本，切版前再次核实进程与任务，启动失败时切回先前提交并复查健康状态。

巡检按任务维护最多两份图标压缩包的索引，键为重新读取的完整字节，单包大于 4 MiB 不缓存。复查沿用原始 SVG、外链素材、原图及截图哈希。每个 Chromium 工作协程仅在同一任务内复用一个离线页面，切换画幅重设视口，失败后换页，保留逐页重试和原子输出。

巡检登记请求走文件信箱，读图回执走进程标准输出。登记时最多等 0.5 秒收齐对应版本的回执，随后重新核验所有选中页的文件。超时仍缺回执或文件有变动时拒绝登记。

通用制稿在已确认蓝图或导出重试时跳过撰稿提示装配。配图由宿主统一绑定，保留封面 `hero`。主题预检和实际渲染共用封面目录，启用配图时预留图片区，预检不读取模型给出的图片路径。缺图的 `visual` 页使用本页论据排满内容区。

蓝图标题与主论证查重先用本份蓝图的字符频数交集估算匹配上限，再按原顺序执行相似度判断。主题预检按页遍历所有可选主题。排版器按文本、字号、框宽和字重缓存短字段的不可变行结果，中文探测使用原断行单元和实测宽度，省略号按字素边界处理。

`services/projects.py` 统一核验单页预览与 PPTX 下载的登记信息。先匹配任务引用，再按目标所在目录复用 `list_projects` 的可见性和交付清单。跨目录修订或历史版本未命中时保留全库查找。文件下载继续做归档完整性校验。

企业额度由 `infra/auth.py:user_limits` 为 wecom、mock 提供 5 次默认值。`server.py` 按个人特批、全局设置、环境变量、默认值取有效值，按北京时间自然日统计 production。

`studio/engine.py` 的 `SERVER_REASONING_EFFORT` 统一指定三款模型的档位。`services/jobs.py` 忽略旧参数，`engine_core/runner.py` 每次显式写入 agent-default-model，覆盖提供方默认值。

## 企业版（`feat/enterprise-wecom`）

- `studio/api/routes.py` 在路由入口解析签名会话并校验企业写请求的 CSRF（客户端断开 `BrokenPipeError`/`ConnectionResetError` 静默收口）。登录由 `infra/auth.py`、`infra/wecom.py` 和 SQLite 一次性状态实现，回调状态与发起浏览器 Cookie 绑定。`GET /api/health` 在企业模式下只允许直连回环或管理员；内部 `/api/render/*` 拒绝 `X-Forwarded-For`/`X-Real-IP`/`Forwarded` 代理标记和非回环 Host 并写审计日志。
- `services/jobs.py`、`projects.py`、`templates.py` 读取持久化归属并校验直接访问。企业列表默认本人，管理员指定 `scope=all` 可看全部。预览和下载由 `api/responses.py` 按可访问资源白名单解析，继续使用原相对路径及 `delivery.inside` 契约。发布服务写入作品归属并在提取模板入库时登记私有 ACL。
- `server.py` 门面提供会话配额、排空、3 层热策略解析（个人特批 `user_overrides` > 后台全局 `system_settings` > 环境变量默认）与完整管理后台能力；`init_runtime()` 刷新 `ASSET_VERSION` 并通过 `JobQueue` 独立读取 `PPT_STUDIO_CONCURRENCY` 与 `PPT_STUDIO_PLAN_CONCURRENCY`。`GET /api/me` 返回员工资料、CSRF、生效配额、生效策略（`policy.allowedModels` / `policy.allowAiImage`）、排空状态、存储状态与实时能力。管理接口包括 `GET /api/admin/{status,usage,overview,users,settings,audit}`（`audit` 支持 `category=all|auth|admin|security` 与防公式注入 UTF-8 BOM `format=csv` 导出）以及 `POST /api/admin/{drain,settings,templates/<tid>/visibility,users/<userid>/status,users/<userid>/role,users/<userid>/override}`。
- 数据库迁移 `002_admin_governance`（`store.py`）只增不删新增 `system_settings` 与 `user_overrides` 两表；`auth.py` 将环境变量 `PPT_STUDIO_ADMINS`（保底超管，不可在后台降级或停用）与 SQLite `users.role`（后台委派管理员，重新登录保留）清晰分离。
- 前端 `studio/web/js/api.js` 统一维护企业会话、`X-CSRF-Token` 注入、401 跳转及退出/跨账号切换时的客户端缓存重置（`observeAccountReset` 联动清理 `localStorage`/`sessionStorage` 与内存态），`create.js` / `conversation.js` / `attachments.js` / `visual-editor.js` 全量写请求接入 CSRF；`index.html` / `layout.css` / `app.js` / `templates.js` / `admin.css` / `admin.js` 提供顶部员工配额退出栏、排空横幅、仅企业管理员可见的「管理后台」4 标签页工作台、创作台/单页重做实时策略同步、管理员模板共享切换及窄屏企微抽屉菜单。
- `deploy/` 提供 Ubuntu 24.04 初始化（含 AppArmor 放行与中文字体）、Nginx HTTPS/SSE 配置、`systemd` 守护、排空热备原地切 Tag 发版与自动回滚脚本（严格遵守 ADR-002 禁用软链接）及 IT 企微对接手册。

## v1.0 通用双核 RC3

排版内核优先采用词与标点断行，再按字素拆分过宽的长编号和数值串。编译器基于实际宽高和版式字号下限测量文本，卡片与架构栈按标题、正文及锚点的测量结果分配高度。表格在测量中预留原生 PowerPoint 行框，SVG 回显与原生单元格使用相同字号。Quick 延用任务截止时间、取消信号和检索预算，可在原会话修正两次。

## v1.0 通用双核 RC2

`engine/policies/studio-topic-research.mjs` 通过同一进程的事件流将回执交给 `studio/sources/topic_research.py`。宿主核对原始用户材料、抓取记录及当前公开证据要求，在任务只读输入中原子写回应。JS 工具收到回执结果后才向模型确认成功。搜索和抓取在工具执行前预留额度，runner 按任务保留已用次数，交给同轮纠错的后续进程。Standard 的 design/revise 共用蓝图校验和真实主题预检，最多在当前会话修复两次，使用原有截止时间与取消信号。编译器只在卡片正文窄幅溢出时重新测量字号。母版、手绘及其他历史路由继续走原工作流。

## v1.0 通用双核 RC / 设计系统 2.0（2026-12-11 更新）

`engine_core/universal.py` 管理蓝图确认预检、≤16KB 参考材料内联（`inline_sources_block`）、宿主并发配图生成/检索（`auto_populate_images`，调用 `image_gen.py --manifest` 或 `image_search.py`）、SVG 编译（透传 18 种 `visualStyle` 真实色板与封面章节目录 `agenda`）、章节讲稿和编译计时。`render_review.py` 使用 `async_playwright` 在单个 Chromium 实例内按并发上限分配工作协程，逐页渲染。单页 AI 重做（`redo`）在 `prompts.py` 直接内联目标页 SVG 与全稿配色目录、开放生图/搜图工具并强制 `low` 思考深度，`jobs.py`/`events.py`/`production.js` 透出并渲染 `redoPage` 局部重做态。Studio 宿主运行编译器、上游静态门禁和 Chromium，沿用原版导出与发布。`analysis/studio-deck-blueprint.json` 随版本保存，原有工程相对路径、检查点与历史选择保持兼容。显式模板、自由绘制、特殊画幅与定制动画使用既有 SVG 作者流程。

通用 Quick 制作和 Standard 方案的首次排版问题可接收单页修正，合并后重新校验整份蓝图的页数、论证、数据和可排版性，异常时沿用完整蓝图纠错。两张网络配图走 PPT Master 并行批搜索，保留原筛选尺寸、图片来源及失败项串行重试。通用成稿巡检在只读工作区运行，通过相同截图和本轮读图收据核验全稿后即进交付，即使模型尚未返回总结。`workTimings` 分别记录浏览器渲染与模型巡检。

原生 SVG 新稿的 Quick 和 Standard 方案／制作可在首条任务消息内交付完整、通过哈希校验且不超过 96 KiB 的入口权威批次。按原规则读取后续阶段原文，工作区仍保存原有批次文件供恢复和核查。

## v1.0 通用双核 M2

`design_system/blueprint.py` 定义篇章、页面、论证模块、证据角色和原生数据的结构审核。方案存入既有任务记录的 `proposal.blueprint`，确认时从服务端读取已登记版本写入制作任务，主题经已校验的 `options.theme` 传递。`conversation.js` 按篇章呈现判断、论据与版式，仍能显示历史大纲。

## v1.0 通用双核 M1

`studio/design_system/` 在 Studio 侧定义主题令牌、字号和参数化版式。测量优先使用当前系统字体的 FreeType 字宽，并采用 PPT Master 既有的字距安全余量和标点断行规则。版式以语义字段和固定画布上的物理区域驱动，无法放入区域的内容以定位诊断退回。图表与表格使用原版原生载荷及 SVG 首选签章，沿用 PPT Master 的静态校验及规范导出。

## v0.5 并行制页

engine_core/page_workers.py 在已验证的封面、标杆页和规格之后，将选定页段分给最多两个独立围栏进程。每个进程最多绘制两页，宿主按明确页码收集 SVG，标杆页和首批内页均执行原生静态门禁。主会话处理补页、审美和讲稿。进程中断时只保留能解析且属于分配页码的 SVG，由宿主统一复检。工作区、副本和会话均隔离。macOS 围栏仅为实际系统挂载点和 dyld 缓存目录增加元数据读取，缓存文件仍由既有范围校验。

## v0.5 质量专项 M2

editorial.py 扫描成稿 SVG 的可见文字、结构和原生数据。Fidelity 接收同一渲染版本的四项视觉判断，保留整改状态。高级工艺原文仍由原有哈希与归属守卫校验。

## v0.5 质量专项 M1

sources/expert_styles.py 按场景选择分发中的专家方法。workspace.py 单独装配该方法原文，明确的模板优先。方案卡显示核心论据、构图，并通过已有 options 在制作阶段传递切换后的 expertStyle。

## Studio 模块与依赖

`start.sh` 仍直接执行 `studio/server.py <port>`。应用内部使用从 `studio/` 根开始的导入，支持脚本入口与 `unittest discover -s studio/tests`。

```mermaid
flowchart LR
    Start["start.sh"] --> Server["server.py"]
    Server --> API["api/routes.py · api/responses.py"]
    Server --> Services["services · jobs/projects/templates/publication"]
    Services --> Engine["engine.py"]
    Services --> Infra["infra · store/jobqueue/quota/preflight"]
    Services --> Deliver["services · delivery/production/postprocess/reconstruction/original_deck"]
    Engine --> Core["engine_core · runner/prompts/workspace/events/agent_timing/finalize"]
    Core --> Sources["sources · materials/web_sources/references/drafts/export_checkpoint"]
    Core --> Deliver
    Sources --> Deliver
    Server --> Config["config.py"]
    Engine --> Config
    Infra --> Config
```

`server.py` 保留服务启动、队列启动与停机、路径和可变状态。HTTP 实现通过门面读取状态，业务函数绑定到门面，服务间调用解析当前属性。这样替换门面的函数、路径或模块对象时，正在测试的调用方会看到替换。`engine.py` 同样维护原入口和可替换成员。引擎内部模块负责单次任务的工作区、进程、进度与交付。

| 模块 | 职责 |
| --- | --- |
| `api/routes.py`、`api/responses.py` | 贯穿 HTTP 路由、上传注册、SSE 发送以及文件、预览、导出响应 |
| `services/jobs.py` | 任务创建、队列状态、取消重试、会话轮次、任务可见性 |
| `services/projects.py` | 作品与版本解析、备注、列表、精修入口与资源预览 |
| `services/templates.py` | 模板索引、预览、颜色和目录、登记验证与发布 |
| `services/publication.py` | 校验待发布交付、晋升作品和处理重启恢复 |
| `services/delivery.py`、`production.py`、`svg_sanitizer.py` | 文件和登记契约检查、创作交接、视觉巡检、导出前确定性清洗与三层自愈导出 |
| `services/postprocess.py`、`services/visual_editor.py`、`reconstruction.py`、`original_deck.py` | 已发布精修（轻编辑/全屏可视化精修事务与暂存图片）、原图重建与原稿保真检查 |
| `engine_core/prompts.py`、`workspace.py` | 提示词、提案校验、任务目录、模板和源文件准备 |
| `engine_core/runner.py`、`events.py`、`agent_timing.py`、`finalize.py`、`render_export.py` | Harness 进程、瞬态自愈重试与取消、事件解码与进度、阶段计时、工作区校验、隔离 PDF/PNG 渲染与导出 |
| `sources/` | 上传与网页素材、参考文本、重试草稿和恢复检查点 |
| `infra/` | SQLite、FIFO 队列、限额和能力预检 |
| `config.py` | 启动配置、路径和离线清理锁 |

顶层仍可用 `import production`、`import store` 等历史导入名。它们与相应包模块共享 Python 模块对象。`original_deck.py`、`web_sources.py` 同时保留直接 CLI 入口。测试使用 `studio/tests/_p0_harness.py` 的隔离夹具，任务、资产、会话、恢复和作品用例分文件运行。

单作品详情、精修和导出复用作品列表的可见性检查，仅在指定作品目录读取记录。PDF 与 PNG ZIP 的进程内缓存键包含作品版本路径、格式、内联资源后的页面及其顺序，容量最多六项和 96 MiB。Chromium 导出会在页面无法解码时报告对应页码。成稿巡检同批复用一个离线 Chromium 进程，默认并行渲染四页，可通过 `PPT_STUDIO_RENDER_CONCURRENCY` 配置为 1–6 页。

自动页数任务由 `engine_core/events.py` 依次扫描 `analysis/studio-deck-blueprint.json`、`spec_lock.md` 和 `design_spec.md`，将有效计划页数作为 `plannedPages` 加入进度快照，并保留 `targetPages` 的原值。SSE 与 `GET /api/jobs/<id>` 共用 `services/jobs.py` 的公开快照，自动任务缺少该字段时可用已确认大纲补齐。`pages` 提供已生成的预览。制作进度和对话预览共用页数展示逻辑，以实际可用页数与已知计划确定浏览范围。

## 浏览器入口与静态资源

`/` 和 `/index.html` 返回 `web/index.html` 的页面骨架。HTML 以原级联顺序加载 `web/styles/` 下的基础、布局、组件、创作、模板、制作、编辑器及任务样式，并用浏览器原生模块加载 `web/js/app.js`。

`app.js` 按顺序挂载各视图事件并启动路由和数据加载。`api.js` 封装超时 JSON 请求、CSRF 自动刷新重放与 401 防重入，`sse.js` 提供单任务引用计数 SSE 共享枢纽（心跳看门狗、指数退避重连与轮询兜底），`state.js` 管理共享选择，`utils.js` 提供文本、通知、Popover 兼容与通用显示逻辑。视图间以命名导入连接，创作、附件、对话、实时制作、任务、作品、模板及编辑器各有独立模块。全屏可视化精修台由 `visual-editor.js` 编排 `editor-store.js`（跨页状态、操作合并与 Undo/Redo）、`editor-canvas.js`（渲染层/覆盖层分离画布交互）与 `editor-panel.js`（缩略图拖拽编排与属性检查器），对接 `/api/projects/{id}/editor/session`、`/editor/images` 与 `POST /postprocess`（`action: "visual_edit"`）。图片模式实时原图对照统一走鉴权接口 `GET /api/jobs/{id}/source-page/{index}`。工作预览保留浏览器入口 `window.openProjectWork`。旧版轻编辑 SVG iframe 的 `srcdoc` 样式继续兼容保留。

静态路由将 `/static/` 解析到 `WEB_DIR`。路径先解码并校验，再用 `delivery.inside` 约束在静态根，媒体类型由后缀白名单决定。响应设置 `Cache-Control: no-cache` 与 `X-Content-Type-Options: nosniff`，浏览器启动无需构建工具。

## Harness 与 PPT Master 的边界

`engine/dsh.sh` 从显式 Node 配置、桌面运行时或本地 Node/npm 中选执行环境，并设置 `DSH_HOME`。Studio 为每个 Harness 任务写入运行配置，策略位于 `engine/policies/`，启动配置默认来自 `engine/.dsh-home/`，运行时产生的会话和缓存放入当前任务临时目录。默认 Kimi 路由依赖本机 headless profile，首次配置使用 [无密钥样例](../../engine/cordis.patch.yml.example)，安装步骤见 [根 README](../../README.md#快速开始)。

- `studio-ark-quota.mjs` 在 ARK Agent Plan 返回额度超限和未来重置时间时跳过重复请求。
- `studio-production-handoff.mjs` 拦截拆备注、配音、SVG 终处理及 PPTX 导出命令，由 Studio 在创作交接后完成这些步骤。
- `studio-review-budget.mjs` 按内容哈希识别重复读图或检查，SVG 检查通过后约束放大图及后续读图次数。

PPT Master 提供 `SKILL.md` 与路由、模板和工具脚本。Studio 建立任务专属工作区，调用素材转换、质检和导出工具，负责发布验证。用户上传默认落 `ppt-master/inputs/`，发布作品落 `ppt-master/projects/`，本地模板通过 `skills/ppt-master/templates/local/<kind>/<kind>_index.json` 登记，登记文件位于各 `<kind>/` 目录。发布后的 PPTX、预览和模板对外路径各自继续使用原有相对基准。

## 任务装配、权限与交付检测

`studio/sources/authority.py` 选择当前路线与阶段必须读的规范，`ppt_master_authorities.json` 保存归属和内容摘要。`references.py` 在启动前校验实际副本，以分段全文保留所有内容。`engine_core/workspace.py` 对每份装配副本执行 PPT Master 原版归属守卫，之后准备精确模板和索引片段。提取登记及试装由 `finalize.py` 调用 PPT Master CLI。`icon_assets.py` 校验公共图标库并在进程内缓存只读压缩包，`icon_sync_adapter.py` 在任务内查找图标并只展开选中资源，再交原 CLI 同步。项目本地已有图标仍优先，Chromium 可从任务内压缩包回退。

需要新写设计规格和执行锁的 Standard 路线在校验两份权威原文后，把可填写的已校验示例装配到 `.studio-inputs/standard-authoring.md`。`prompts.py` 生成从任务根运行的准确命令，保留确认语义核对、文字校准和原静态门禁。恢复的制作草稿沿用既有规格。视觉巡检按真实渲染结果的 `image` 路径读图，以 `page` 页名批量登记。

`studio-task-attachments.mjs` 使用原 Harness 附件类的图像验证、大小限制、归一化和按摘要读取。在任务目录内以原子重命名提交已验证图片，避免上游默认持久化依赖的任务外目录同步和硬链接。`studio-workspace-discovery.mjs` 延后初始化此入口并沿用原有 Cordis 配置。

`engine_core/isolation.py` 为 Harness 及其子进程建立操作系统约束。macOS 继承 Seatbelt，Linux 在 Bubblewrap 命名空间内通过 slirp4netns 访问外部服务，seccomp 拦截链接。两个后端禁止任务从宿主回环服务取历史数据。macOS 只开放系统 DNS 所需的特定系统解析服务和 socket，Linux 探针与启动都显式申请用户命名空间。实际执行所需启动器、策略和工作流在任务装配树内加载，运行依赖只读。Harness 以任务副本的 `AGENTS.md` 为项目根标记，并从任务的 `skills/` 发现 Skill。`studio-workspace-discovery.mjs` 在原插件初始化前局部覆盖搜索范围，原有配置及表达式由 Cordis 正常解析。父级 Git 库、Harness 私有历史和其他任务目录保持在任务范围外。图像脚本由 `studio-image-provider.mjs` 转交受限调用。隔离子进程通过管道发送诊断，由宿主并发写入工作区外的任务日志。

macOS 在继承路径前安排系统 Bash 和项目解释器的查找顺序，使桌面 Harness 的裸命令能在原 Seatbelt 权限下启动。Linux 将服务用户映射到内部 UID/GID 0，满足 slirp4netns 自身沙箱初始化条件。执行命令前清空能力并应用 seccomp，工作区产物由宿主服务用户拥有。Linux 网络助手的初始化诊断由宿主收集。

在 macOS，`engine_core/task_proxy.py` 从宿主读取代理并为每个受限进程管理专属 HTTP(S) 入口，退出时回收。Seatbelt 的 IP 出站只允许这些专属回环端口。转发器校验公网 DNS 结果、当前本机网段和保留地址，实际连接使用通过校验的数字地址。系统 DNS 返回合成地址时，从宿主经已配置上游进行证书校验的 DNS-over-HTTPS。`NO_PROXY` 由宿主转发器执行，绕过上游时仍使用同一公网校验。Linux 沿用命名空间网络。

`sources/web_capture.py` 将受控代理环境传给网页转换子进程。`sources/web_transport.py` 在 Mac 任务副本的原 CLI 路径接入该出口。网页 URL 语法、重定向及转换继续由原版工具处理，转发器负责逐跳解析和锁定公网地址。宿主的归档缓存保留原子发布和跨轮复用。`isolation.py` 为 Apple Silicon 上的 Rosetta 执行开放系统转译文件及实际 Intel dyld 缓存的必要只读和映射权限。

`narration_proxy.py` 只在已装配的旁白 CLI 执行期间，为原 OpenAI 和 Edge 后端的 `aiohttp` WebSocket 显式传入同一受控代理。保留 WebSocket 和 TLS 的原协议处理。网页和旁白的分发源文件均保持原样。

`engine_core/fidelity.py` 处理任务级渲染请求。`render_review.py` 在私有临时目录使用离线 Chromium 读取 Studio 准备的数据，保留真实运行图。由现有 Harness 工具事件验证读图成功，再为当前页面批量写入收据。检查和修复活动继续通过任务 SSE 发布。`page_content.py` 提取轻量的页面文字和有权威来源的原生数据；启用讲稿创作时，Studio 按当前页与讲稿摘要核对同步。沿用既有讲稿的改稿同时验证其对应页面的阅读顺序、可见文本、原生数据和页序。发布、轻编辑和重做写入更新后的页面摘要。文本按 SVG 原始阅读顺序参与备注校验，同一组文字在指标间对调也会使关联讲稿失效。

独立发布验收在补齐临时依赖的隔离环境分别执行 v0.3 基线和 M2 候选的 PPT Master 测试。两份 `ppt-master/` Git 子树一致，各 130 个模块、1,352 项全部通过。Studio 集成测试另行验证任务装配、隔离、巡检和交付。

## 事实取证与对话交接

`sources/topic_research.py` 编排会话取证状态和事实补充文件，`engine/policies/studio-topic-research.mjs` 记录 Harness 实际触发的检索及抓取，并校验引用片段来自抓取结果或已保留证据。目标阶段只允许轻量识词，设计阶段提交取证决策后才允许确认。制作及重试写入稳定命名的 Markdown 和 `ppt-master.fact-provenance.v1` JSON，并在归档中核验。闭卷仅挂载用户资料。现有任务 SSE 同时向对话和任务页传递实时动作，公开任务快照用 `researchSummary` 显示数量和状态。

方案阶段的本轮取证回执给出查证覆盖、可核对的用户材料或无需外部事实的理由。公开大纲的确认状态由实际登记和缺口状态决定。普通解释沿用大纲时保存新答复，并保留供制作读取的原方案正文。

对话编辑资料沿用 `/api/uploads` 和 `/api/agent-turns`。`services/conversation_materials.py` 在最新任务的材料清单上应用新增、替换和移除，由任务创建入口继续校验上传归属与模式要求。任务 JSON 中的 `materialRevision` 限定后续模型可用的对话范围。对话历史仍渲染原消息及资料更新事件。前端按会话保留上传后的草稿和等待安排，生效时间以服务端接受的更新轮次为准。

## 企业微信客户端与认证基础

- `studio/wecom.py`、`studio/auth.py` 分别透传 `infra.wecom`、`infra.auth`。WeCom 客户端实例持有配置和线程安全的令牌缓存，HTTP 传输可注入。授权码换取员工 `userid`，通讯录资料格式与 `store.upsert_user()` 的字符串字段对齐。通知开关由客户端配置暴露给调用方。
- 认证工具接收调用方提供的数据库路径、存储模块及可选配置映射，默认动态读取进程环境。企业会话只保存 Cookie 令牌的 SHA-256 摘要。签名密钥优先取 `PPT_STUDIO_SESSION_SECRET`，缺省时原子写到数据库相邻的 `.session-secret`。管理员身份随请求重读 `PPT_STUDIO_ADMINS`。
- `001_enterprise_core` 用增量迁移维护任务和上传归属，以及员工、会话、OAuth state、用量、模板 ACL 和审计。登录会话通过 `store.create_session()` 原子检查员工启用状态。`uploaded()` 延用旧元组返回格式。企业 HTTP 接入见[企业版架构](../ENTERPRISE_ARCHITECTURE.md)。

## 存储契约

- `data/db/studio.db` 用 SQLite WAL 保存任务。`jobs.data` 是完整 JSON，状态、阶段、模式和时间另存列。`removed` 存删除标记，`removed_retries` 存重试映射，`uploads` 存路径与名称。启动可从 `data/jobs/*/status.json` 导入历史任务，已存在或已删除的记录跳过。`data/jobs/` 保存任务快照、日志与恢复材料。限额单独保存在 `data/db/model-quota.sqlite`，服务日志可写到 `data/logs/server.log`。离线清理会检查 SQLite 状态与快照，保留导出检查点、交付输入和重试草稿。
- 每个作品目录的 `.studio.json` 保存 `job`、`mode`、`created`、`title`，存在受校验的发布时还可保存 `currentDelivery` 和 `previousExports`。经临时文件原子替换。读取时可回退处理历史作品，当前 PPTX 指针以项目根为基准且必须位于作品根。模板登记与发布路径以 `PM_ROOT` 为基准。见 [ADR-002](DECISIONS.md#adr-002--禁用软链接保护两种相对路径基准)。

## 环境变量

路径和凭据以进程环境、`studio/.env`、`ppt-master/.env`（仅引擎允许项）的顺序取值。Harness 可继续读自身的 `.env`。配置模块每次解析重新读取路径。服务、引擎和存储各自保留原有可赋值属性，测试可分别覆盖，不会改写其他模块的路径。存储切换 `store.DB_PATH` 时会重建连接。见 [配置示例](../../.env.example)。

| 变量 | 代码用途与默认值 |
| --- | --- |
| `PORT`、`PPT_STUDIO_PORT` | `start.sh` 使用 `PORT`（默认 7900）。服务继续提供原有 HTTP/SSE 端口，巡检工具通过任务本地请求交给宿主 |
| `PPT_STUDIO_DATA_DIR` | 运行数据根，默认 `data/` |
| `PPT_STUDIO_DB`、`PPT_STUDIO_QUOTA_DB` | 默认 `data/db/studio.db`、`data/db/model-quota.sqlite` |
| `PPT_STUDIO_JOBS_DIR`、`PPT_STUDIO_INPUTS_DIR` | 默认 `data/jobs`、`ppt-master/inputs` |
| `PPT_STUDIO_PROJECTS_DIR`、`PPT_STUDIO_TEMPLATES_DIR` | 默认 `ppt-master/projects`、`ppt-master/skills/ppt-master/templates` |
| `PPT_STUDIO_DSH`、`PPT_STUDIO_DSH_HOME`、`DSH_HOME` | 启动器默认 `engine/dsh.sh`，启动器将配置目录放入 `DSH_HOME`，默认 `engine/.dsh-home` |
| `PPT_STUDIO_PYTHON` | 指定 Studio 与子工具的解释器。子工具支持复用服务解释器 |
| `PPT_STUDIO_DSH_MODULES` | 指定已安装的 Harness 依赖目录。每个任务创建独立的 Harness 运行家目录 |
| `PPT_STUDIO_DSH_NODE`、`DSH_NODE_EXECUTABLE` | 显式指定 Node/桌面运行时 |
| `PPT_STUDIO_PLAN_TIMEOUT_MIN`、`PPT_STUDIO_JOB_TIMEOUT_MIN`、`PPT_STUDIO_CONCURRENCY` | 规划默认 5 分钟、制作默认 45 分钟。制作默认 1 槽并可配置，规划固定 1 槽 |
| `PLAYWRIGHT_BROWSERS_PATH`、`LOCALAPPDATA` | 浏览器路径覆盖及 Windows 浏览器缓存探测 |
| `PPT_MASTER_DISABLE_LOCAL_UI`、`STUDIO_REVIEW_WORKDIR`、`STUDIO_REVIEW_PROJECT`、`STUDIO_REVIEW_PAGES`、`STUDIO_FIDELITY_DIR` | Studio 为子进程设置的工作区、巡检预算与任务本地请求参数 |

引擎通过白名单取得基础系统环境。子进程重新设置 `HOME`、`TMPDIR`、`TMP`、`TEMP` 及 XDG 路径到任务临时目录。服务配置包括下列类别。

- 模型与图像凭据：`DEEPSEEK_API_KEY`、`MOONSHOT_API_KEY`、`KIMI_API_KEY`、`OPENAI_API_KEY`、`GEMINI_API_KEY`、`QWEN_API_KEY`、`DASHSCOPE_API_KEY`、`ARK_API_KEY`、`VOLCENGINE_API_KEY`、`LAS_API_KEY`、`ZHIPU_API_KEY`、`BIGMODEL_API_KEY`、`TENCENT_API_KEY`、`TOKENHUB_API_KEY`、`MINIMAX_API_KEY`。
- 搜图、配音：`PEXELS_API_KEY`、`PIXABAY_API_KEY`、`ELEVENLABS_API_KEY`、`COSYVOICE_API_KEY`。配音端点：`QWEN_TTS_BASE_URL`、`MINIMAX_TTS_BASE_URL`、`COSYVOICE_TTS_BASE_URL`。
- 生图：`IMAGE_BACKEND`、`IMAGE_CONCURRENCY`，以及 `OPENAI`、`GEMINI`、`QWEN`、`VOLCENGINE`、`ZHIPU`、`TENCENT`、`MINIMAX` 的 `_MODEL` / `_BASE_URL`。
- `sources/materials.py` 与 `sources/web_sources.py` 将转换输入与输出安排在任务临时目录。网页批处理 `web_capture.py` 由宿主装配到同一任务，子进程设置 `PPT_MASTER_FALLBACK_PUBLIC_DNS`。`sources/snapshots.py` 校验普通文件并由宿主原子发布 `.source-cache` 和 `.web-cache`，围栏内子进程无法直接访问共享缓存。宿主将已有快照复制到后续任务，保留转换结果和附件。
