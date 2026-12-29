# PPT Studio API v0.3

HTTP 默认监听 `127.0.0.1:7900`。请求和响应使用 UTF-8。

## API 契约

保留现有接口、请求形状和响应字段。新校验对无效请求返回明确错误。SSE 与单任务详情继续返回完整任务对象。错误格式沿用 `{"error":{"code":"bad_request","message":"人类可读的原因"}}`。

`GET /api/health` 的 `engine.isolation` 提供任务隔离的 `available`、`backend` 和 `reason`。`backend` 可为 `seatbelt`、`bubblewrap` 或 `null`。隔离不可用时，任务子进程不会启动。

任务状态可带 `researchSummary`，包含已查证事实、采用来源和未解决缺口的计数。完成权威渲染或讲稿校验的任务可带 `fidelityCounts`，包含渲染页数、复用次数、登记页数和摘要版本数。原有 `reviewPendingPages` 表示仍待复核的页码。

### 1 `GET /api/tasks`

参数包括 `limit`（默认 50，最大 200）、`state`（`all|active|done|failed|cancelled`，默认 `all`）和 `mode`。只列出独立任务和未隐藏的对话 `produce` 轮次，先筛选再截断，按创建时间倒序。

```json
{"items":[{
  "id":"job_20261203_155431_e409","title":"10 页内部培训稿",
  "mode":"dialog","modeLabel":"对话制稿","state":"queued","stage":"排队中",
  "progress":0,"pages":0,"targetPages":10,"project":null,"pptx":null,
  "artifacts":{},"deliveryStatus":null,"error":null,"queuePosition":1,"retryable":false,
  "phase":"produce","conversation":"job_20261203_155300_01ab",
  "actions":["open_conversation","cancel"],
  "created":1796284471.6,"updated":1796284471.6,"finishedAt":null
}],"counts":{"all":1,"active":1,"done":0,"failed":0,"cancelled":0,"unavailable":0}}
```

- `counts` 按所选模式统计截断前数量。`queueLane` 为策划 `planning` 或制作 `production`，每条队列独立按提交顺序执行。`queuePosition` 在该队列中从 1 开始，离开队列变为 0。列表的 `pages` 为页数，任务详情与 SSE 保留页面路径数组。
- `actions` 可含 `open_conversation`、`retry_in_conversation`、`cancel`、`preview`、`download`、`open_templates`、`retry`、`remove`。前端按字段展示操作，后端在执行时复查。
- `preview/download` 只指向本次交付，页面路径由 `GET /api/jobs/{id}/artifacts` 返回。提取成功提供 `open_templates`。历史待核对或作品已删除时，产物操作为空。任务详情和 SSE 同步返回 `deliveryStatus` 与产物字段。
- 启动时核对旧任务记录中对应的原项目、PPTX 和页序。核验通过可恢复原任务的预览和下载。没有可核验成品的旧完成记录计入 `unavailable`，从 `state=done` 筛选和「我的任务」的可见列表中移出，原记录仍可查询。
- 新提取的模板经正式注册和试装后发布。模板广场的 `installVerified` 表示试装通过且文件未变更。原型、规格或配套资产缺失或变更时，模板广场和任务操作不再显示该交付入口。
- 通过校验并完成交接的任务在服务重启后继续发布，原任务 ID 保持有效，用户可以从原任务或原会话打开结果。
- 修订任务的历史页面属于上一版交付，修订版通过校验后才在本次任务的 `pages` 中返回完整页序。

### 2 `GET /api/conversations?limit=20`

按会话根 ID 聚合，历史任务可由 `nextTurn` 的反向索引回填根 ID。只返回含对话轮次的任务链。按最近更新时间倒序，以最新轮次提供状态、`phase` 和 `approvalReady`。研究协议 2 的最新轮次失败且支持原对话重试时，附加 `retryable: true`。

```json
{"items": [{
  "id": "job_root_pk", "title": "对话标题", "turns": 3,
  "state": "done", "phase": "produce", "approvalReady": false, "updated": 1796284487.1,
  "project": "xxx", "pptx": "ppt-master/projects/.../x.pptx"
}]}
```

### 3 `GET /api/conversations/{rootId}`

任意对话轮次 ID 都归一化到根。404 表示不存在。`turns` 按轮次排序，`latest` 返回完整任务详情，含 `agentPhase`、`approvalReady`、`resetGoal` 和活动状态。前端用 `latest.id` 填写续轮请求的 `previous`，服务端持有已确认方案及会话。

```json
{"id": "job_root", "title": "对话标题",
 "settings": {"mode": "dialog", "sources": [], "template": null, "pages": 10, "ratio": "ppt169"},
 "turns": [
   {"role": "user", "text": "...", "jobId": "job_a", "phase": "goal", "state": "done"},
   {"role": "agent", "text": "...", "jobId": "job_a", "phase": "goal", "state": "done", "ready": true}
 ],
 "latest": {"id":"job_a","state":"done","agentPhase":"goal","approvalReady":true,"resetGoal":false,"artifacts":{},"pages":[]}
}
```

### GET /api/conversations/<root>/research/<job>

仅对启用研究规划的 design 或 revise 记录可用。检查根和指定轮次的访问权、归属和关联，跨会话组合返回 404，无权访问返回 403。响应禁止缓存。返回 questions、evidence（已核对的摘录和来源）、analyses、pending、excluded、失败类型及可用的 story 和 pages，不含查询词、完整网页或工具记录。历史轮次按原 job ID 读取。

任务及 SSE 中的 `researchProgress` 提供问题、分析、摘录、待补、排除和失败次数。新流程存在待补问题时，已有 researchSummary 按相同问题数返回 unresolved，并将 outcome 设为 unavailable。已排除项不计入待补。私有详情单独读取，不保存在浏览器对话缓存。新目标卡用 decision 与 hypothesis，旧卡仍使用 coreMessage。研究协议 2 的逐页来源取自实际引用，方案可以省略单独的 story 和 pageLinks。HTTP 详情返回的页面 refs 表示各页实际使用的证据。自动关联的轮次可在 researchProgress 中附加 usedPages，表示实际使用证据的页面数。

可供确认的 Standard v2 试用方案或改稿，如存在要核对的明确要求，详情可附加 `requirements`。每项含用户要求短句 `label`、状态 `status`（`written`、`missing` 或 `review`）、从 1 开始的相关页码 `pages`、已匹配资料编号 `sourceRefs`，以及可选的 `sourceFound`。仅在本端点按现有权限返回要求短句和这些匹配编号。

### 4 `POST /api/jobs/{id}/retry`

独立任务失败且可重试，或已取消时，沿用原任务的参数及素材，创建新的任务和工作区。成功 201，响应与 `POST /api/jobs` 相同。同一失败记录重复请求时返回已创建的重试，新失败应从其对应任务重试。活跃、成功或不可重试任务返回 409。素材缺失返回 400，并提示重新上传。

模型额度耗尽或连接中断导致的失败保留手动重试入口。具备完整终检记录的成稿优先由 Studio 完成交付。

快速新建、文档转 PPT 等由 Studio 托管的制作任务在模型中断或服务正常关闭时，可保留已落盘的有效 SVG 页面。重启后未交付的任务等待用户继续制作。失败详情用 `checkpointPages` 表示已保留页数，重试仍核对需求、材料及模板。符合条件时，新任务用 `resumedPages` 表示已恢复页数，并按原流程执行整稿终检和交付校验。

对话制作任务使用 `retry_in_conversation` 引导用户回到原会话，通过 `/api/agent-turns` 的 `action:"retry"` 保留原先的确认方案、会话和素材。对话任务请求通用重试接口时返回 400，并附会话 ID。研究协议 2 在研究停滞或方案纠错失败时分别使用 `research_stalled` 和 `plan_invalid`，可在同一 Studio 对话中使用已保留的进度重试。

### 5 `DELETE /api/jobs/{id}`

成功 204，活跃任务 409，记录不存在 404。独立任务删除任务记录与日志，保留已发布作品。保留删除标记以防历史快照被重新导入。对话制作任务从任务列表隐藏，保留对话轮次与关联。前端分别显示「删除任务」与「从列表移除」。

### 6 `POST /api/jobs/{id}/cancel`（变更）

- 排队中：立即置 `cancelled` 并移出队列，202 `{"id":..., "state":"cancelled"}`
- 已领取：先保存取消请求，再通知进程停止，202 `{"id":..., "state":"stopping"}`。进程退出且停止写入后，通过详情和 SSE 确认 `cancelled`。先完成的任务返回 409，前端刷新。
- 已终态：409

### 7 `POST /api/projects/{id}/rename`

```json
{"title": "新标题"}
```
→ 200 返回作品记录（与 `/api/projects` 单条同构）；空标题 400；不存在 404。

### 8 `DELETE /api/projects/{id}`

→ 204；有活跃任务引用 409；不存在 404。

### 9 `GET /api/templates`（变更）

`items[]` 新增：`source`（`builtin|local`）、`keywords`（字符串数组）。其余字段不变。

### 10 `GET /api/health`（变更）

```json
{"ok": true, "version": "0.3",
 "engine": {"name": "dsh", "available": true},
 "capabilities": {},
 "queue": {"pending": 0, "running": 1, "maxConcurrent": 2,
           "lanes":{"production":{"pending":0,"running":1,"maxConcurrent":1},
                    "planning":{"pending":0,"running":0,"maxConcurrent":1}}},
 "storage": "sqlite"}
```
`storage: "degraded"` 表示只读，快照与作品可查询，写操作返回 503 `storage_unavailable`。前端通过该接口展示只读状态，并在收到 503 时刷新状态提示。

### 11 `GET /api/projects`（变更）

单条新增：`studio`（bool）、`job`（任务 id 或 null）、`mode`、`hasPptx`、`pptxName`、`exports`（同项目 `exports/` 下所有可下载版本数组，含 `path/name/label/primary`）、`notesCount`（演讲备注页数）。无元数据标题时自动清洗历史目录 slug。保留现有字段。

### 11b `GET /api/projects/{id}/notes`

返回指定作品当前交付的逐页演讲备注：

```json
{"id":"project_id","hasNotes":true,"items":[{"index":0,"slide":"00","text":"..."}],"total":""}
```

### 11c `GET /api/catalogs` 与 `GET /api/style-preview?id=<id>`

- `GET /api/catalogs` 返回 PPT Master 选项字典及当前环境能力。 `image_gen.ready` 对应配置的生图服务，`image_gen.reference_edit` 表示是否支持参考图编辑，`visual_review_models` 列出可执行视觉巡检的模型。
- 火山 Agent Plan 明确返回账户额度重置时间时，Studio 结束本次执行，并按当前凭据保存重置时间。使用同一额度库的服务可在 `capabilities.model_quota` 获得该时间，提交和领取任务时同步检查。额度库只存凭据摘要和重置时间，可用 `PPT_STUDIO_QUOTA_DB` 指定路径。
- 制作入队前会检查明确开启的生图、旁白和巡检选项。条件未满足时返回 HTTP 422，`error.code` 为 `capability_unavailable`，`options` 按选项返回原因。
- 作业的 `milestones` 记录实际发生的阶段时间，单位为 Unix 秒。旧任务可能没有这一字段。
- `starting`、`workspace_ready`、`agent_started`、`agent_finished` 分别记录执行开始、任务工作区就绪、模型进程启动和退出。制页及导出时间仅在有对应事件时记录。
- `timings` 以秒记录排队 `queue`、本地准备 `preparation`、模型进程及其工具 `agent`、收尾发布 `delivery`。进程启动到首张预览 `firstPreview`、启动到可预览页数达到确认页数 `allPagesPreview`、以及达到该页数后到进程退出 `afterAllPages` 属于 `agent` 内的观察区间。字段依赖实际记录的时间点。
- `workTimings` 使用引擎进程可用的单调时钟记录本地准备、制页、修正和收尾阶段，系统时间跳变时可用于核对实际运行时长。提交、排队与最终发布仍保留服务器时间。
- `engineTiming` 收集引擎事件中的模型步骤数 `steps`、工具调用数 `toolCalls` 与报错数 `toolErrors`。`modelResponse` 从步骤开始量到首个已提交的模型输出，`toolWall` 以已开始的工具调用为准合并重叠区间，`delegationWait` 是 `toolWall` 内等待协作结果的时间。时间单位为秒。记录只保留统计字段。
- 托管交付遇到缺失或陈旧的终检报告时，会对当前页面重新执行静态检查。发现可修的页面、备注或巡检问题时，可在原工作区和原模型会话尝试一次修正。`timings.repair` 记录该过程，属于 `delivery` 区间。
- 模型请求在通过终检后中断时，页数和现有页面指纹都一致的托管任务可继续由 Studio 完成交付。备注、巡检及原生 PPTX 校验仍按所选设置执行。
- 托管任务在终检通过且所选讲稿、动画齐备后可主动交接。开启视觉巡检时，先保存终检过的整稿，再尝试巡检。巡检无进展超时或工具失败时，已确认完整的整稿可以导出为待复核 PPTX，任务、产物及作品返回 `reviewPendingPages`（从 1 起的页号）。`deliveryStatus` 仍表示文件和交付归属已核验。已通过本轮巡检的页面不计入 `reviewPendingPages`。
- 制作中的任务可返回 `previewVersions`，键是已登记的 `pages` 路径，值随完整 SVG 的改写更新。写入未完成的页面和空占位不计入预览页数。客户端可把值作为预览请求的 `v` 参数，刷新改过的页面。
- 文档和对话制稿的指定模板可由 Studio 在制作进程启动前安装。服务端交付时复查这次安装的文件清单，`template_ready` 记录安装完成时间。
- 新建和文档制稿任务可收到按当前工作流阶段准备的固定参考批次。批次保留源段及路径，不参与模板选择或用户确认。
- `GET /api/style-preview?id=<id>` 返回对应官方视觉风格的 SVG 预览图（带沙箱 CSP 头）。

### 12 `POST /api/uploads`（变更）

非法扩展名 → 400 `{"error":{"code":"unsupported_type","message":"不支持的文件类型：.exe"}}`。
成功响应保留 `{"path","name","size"}`，`path` 为服务器签发的唯一上传位置，`name` 为用户可读文件名。

`GET /api/uploads/preview?path=…` 为已登记的 PPTX 生成本地预览，返回 `{"name","pageCount"}`。随后用 `GET /api/uploads/preview/{page}?path=…` 获取 SVG，页码从 1 开始。预览生成与正式制作任务独立。

文档和对话制稿在模型启动前准备本地可读资料，后续轮次复用同一上传文件的解析结果。材料就绪记录在 `milestones.sources_ready`。解析失败返回任务错误 `source_unreadable`，消息注明文件名。文档转 PPT 交付时核对原文件均已归档。旧版 `.xls` 文件由本机可用的 LibreOffice 转为可读取的工作簿。

新建演示和文档转 PPT 提交 `urls` 时，Studio 在模型启动前并行转换链接，在同一对话各轮使用同一份网页快照，交付时核对原始文档或可读网页已归档。链接读取失败返回可重试的 `source_web_unavailable`。

图片转 PPT 按提交顺序归档原图。发布前核对页框、归一化图片、预览页序和成品中的可编辑文字，使用原图或完整归一化截图作为成品媒体时交付失败。

编辑原稿由 Studio 先创建原生往返工作区，交付时核对原稿、实际成品与往返导出记录。旧稿美化在模型启动前从上传原稿生成内容清单，发布时核对文字、页序和画幅，启用原生图表时同时核对图表数值及表格单元格。

### 13 `GET /api/modes`

返回 `{items,uploadExtensions}`。规则与 FR-4.1 至 FR-4.6 的后端校验共享。单项示例：

```json
{"mode":"beautify","label":"旧稿美化","requiresSource":true,"extensions":[".pptx"],"flow":"direct"}
```

`flow` 为 `dialog|direct`，前端据此使用对话或直接制作接口。若有 `maxSources`，它限制一次提交的材料数量。`acceptsTemplate` 表示是否可套用模板。`sourceLayout` 表示沿用原稿或源图片的画幅。`models` 存在时列出该入口可用的制作模型。图片转 PPT 还要求服务端已配置支持参考图编辑的后端。

新建演示、文档转 PPT 和旧稿美化返回 `profiles`（`quick`、`standard`）及 `defaultProfile`。快速制作通过 `POST /api/jobs` 提交。深度制作通过 `POST /api/agent-turns` 在初始 `settings` 中传递 `mode` 和 `profile: "standard"`，确认目标及方案后排队制作。模型由独立的 `model` 参数指定。

首次新建演示或文档转 PPT 发布前，逐页检查 PPTX 中的幻灯片对象以及 SVG 预览内容。指定目录中的画幅时，还会比对成品 PPTX 的实际比例和各页 SVG 预览比例。
启用 `nativeCharts` 时，发布前还会逐页核对 SVG 已声明的原生图表和表格是否存在于成品。纯文字页可以正常交付。

快速新建演示和文档转 PPT 已明确配置 `speakerNotes`、`narrationAudio` 和 `animations` 时，Studio 可以接管终检后的备注、Edge 旁白和原生 PPTX 导出。导出前按检查报告比对每页 SVG 内容。快速制作使用其无锁导出流程。

新建的普通 16:9 自由设计任务默认采用参数化制作。`options.authoring: "freeform"` 选择原 SVG 作者流程。模板、专用画幅及定制动画继续使用既有工作流。参数化任务可用 `options.theme` 选择 `platinum`、`obsidian`、`editorial`、`analytics` 或 `clarity`。未明确关闭原生图表时，参数化制作默认导出原生图表与表格。

深度方案的 `proposal.blueprint` 保存篇章及各页的论证数据。`proposal.themes` 给出主题与色板，排版预检未通过的主题包含 `unavailable` 诊断。`confirmed.options.theme` 可切换通过的主题。`confirmed.knowledgeScope` 可在目标确认时显式声明 `internal` 或 `fictional`，取证回执仍需引用实际用户材料。编译完成后通过任务及 SSE 提供 `universalAuthoring`，其中 `compileSeconds` 只覆盖 SVG 编译写盘，`compiledPages` 与 `preservedPages` 分别记录重编与沿用页。

在逐页方案确认时，可选的 `confirmed.pageTitles` 以从 1 开始的页码字符串为键，值为 6–100 字符的页面标题。无修改时省略。服务端只对有权访问的当前方案副本应用修改，校验页码、标题及可直接判断的数值冲突后再创建任务。制作前继续校验完整蓝图。切换主题会保留输入，刷新前未提交的标题不会写入历史方案。

`POST /api/blueprint-preview` 使用当前可确认的方案 ID `previous` 和修改对象 `confirmed`。预览不创建任务。图表编辑 `chartEdits` 每项含 `page`（从 1 开始）、`series` 和 `index`（从 0 开始）、有限数字 `value`。可与 `pageTitles`、`options` 及 `textEdits` 一起提交。文字编辑每项含 `page`、`field`、文本 `value`，可选 `lead`、`takeaway`、`notes`、`hero`、`blocks.0.body`（或 heading、anchor）、`metrics.0.value`（或 label）、`table.0.0`（行、列均从 0 开始）及页码 0 的 `thesis`。禁止替换原始蓝图或来源引用。

默认 `linkText=true`，仅联动能匹配唯一图表的显式时期、指标、原值与单位，支持相邻期变化和明确的两期合计。预览响应含变更清单 `changes`、复核 `review`、至多 30 处待人工核实的原值位置 `residuals` 和 `reviewToken`。改数或修改正文时，使用同一组变更和返回的 `confirmed.reviewToken` 确认，服务端重新计算并校验。预览过期返回 409。收据不授予任何访问权。原有只改标题的确认路径保持兼容。

新生成的逐页方案和成稿可分别返回 `proposal.review`、`universalAuthoring.review`。其中 `mode` 为 `spoken`、`reading` 或 `auto`，另含页数、篇章数、数据页数、外部事实引用去重数、提示总数 `count` 和至多 30 条 `items`。每条含页码 `page`（0 表示整稿）、类型 `code`、说明 `message` 和可选的关联页 `related`。历史任务可以省略，复核异常返回 `{"unavailable":true}`。提示仅供查证，不能替代来源核验、视觉巡检和交付检查。

新建 Standard v2 对话或文档的写作试用由服务端开关分配。可确认方案的任务详情、SSE 及 `POST /api/blueprint-preview` 可返回可选 `planCoverage`。其中 `count` 为缺项与待核项数量，`items` 条目包含原要求顺序 `number`、通用类型 `kind`、状态 `status`（`missing` 或 `review`）、一至三个相关页码或空数组 `pages`，以及资料是否匹配 `sourceFound`。无待核项且已执行复核时，`count` 为 0，`items` 为空。用户原话和对应资料编号仅从授权研究详情获取。本字段用于提示，既有确认和制作校验继续执行。

### 14 文件读取与预览

保留原有路径参数。后端用解析后的真实路径和已登记资源校验访问范围。下载仅返回已发布的作品 PPTX。`/api/preview` 和 `/api/slide-preview` 仅允许已索引模板、作品和制作任务登记的页面资源与必要图片。制作页中原来走 `/api/file` 的 SVG 预览同步切换到 `/api/slide-preview`。素材原文件、配置、日志和密钥均不作为 HTTP 产物。保留 SVG 安全响应策略。

---

### 已交付的逐页方案另存

只有任务含 `actions: ["copy_draft", …]` 才显示「修改后另存」。使用 `POST /api/jobs/{id}/draft`，请求 `action` 为 `open`、`preview` 或 `copy`。打开返回原有蓝图、版式名称和复核提示。预览、另存使用与逐页方案预览一致的 `confirmed` 修改字段，另存必须带 `reviewToken`，不接受主题或其他制作参数变更。另存沿用来源交付设置，创建单独的生产任务和作品，仍受限额、权限和原有交付检查约束。保留原稿与原会话，重复提交相同收据可返回已有任务。旧作品缺少方案签名时继续使用原有修订、精修和下载入口。

## 兼容接口

- `GET /api/jobs?active=1` 返回可见的活跃制稿和提取任务。带轮次的规划会话通过对话接口查看。
- 思考深度统一由后端控制。兼容旧客户端，忽略 `options.reasoningEffort`，重试时同样采用当前后端策略。
- `POST /api/jobs` 接收 `prompt`、`mode`、`profile`、`sources`、`urls`（最多 10 条 `http/https` 链接，`doc` 模式可仅凭链接提交）、`template`、`templates`（按类别组合的多模板路径列表，同类别最多 1 套）、`model`、`pages`、`ratio` 及 `options`（`authoring/theme/visualStyle/expertStyle/deliveryPurpose/narrativeMode/imageUsage/iconStyle/speakerNotes/nativeCharts/visualReview/animations/narrationAudio/narrationVoice`）。返回 201 及 `id/state/poll/events`。
- `POST /api/agent-turns` 接收 `action: message|confirm|retry`、`text`、可选的 `previous`、新会话的 `settings` 以及 `confirm` 时的结构化确认卡微调 `confirmed`。规划轮次可在 `proposal` 中返回结构化目标/方案对象供前端渲染确认卡。返回任务详情。
- 现有制作对话的 `message` 可带 `materials: {id, edits: [{from, to}]}`，允许只提交资料。两端使用已登记的上传路径，新增时 `from` 为 `null`，移除时 `to` 为 `null`，替换时提供两端路径。更新基于 `previous` 的已保存资料和选项。服务端校验原列表、上传归属及制作模式，并在同一轮保存资料和历史事件。重复提交同一 `previous` 和 `id` 返回同一轮。其他请求已推进同一对话时返回 `409 conversation_advanced`。
- 附件更新轮次在任务详情及对话用户消息中返回 `materialChanges: {id, entries}`。历史条目只包含操作与文件名。确认、重试和导出继续使用服务端保存的当前输入。替换或移除重新梳理目标，追加资料基于已确认目标重新规划。已交付作品继续可访问。
- 新式方案的 `proposal.outline[]` 含 `evidence` 与 `carrier`。无手选模板时的 `proposal.expertStyle` 与 `expertStyles` 用于展示和切换专家方法，切换使用 `confirmed.options.expertStyle`。
- 沿用手工 SVG 工作流的既有 Standard 方案可从封面与标杆页进入并行绘制。启用时记录 `anchors_ready`、`parallel_started`、`parallel_finished`，并在 `parallelAuthoring` 返回计划及实际合并页数。启用审美巡检的该类新方案须通过当前版逐页复核才可正式交付。
- `GET /api/jobs/{id}` 返回任务详情。`GET /api/jobs/{id}/events` 持续返回同形的 SSE 数据，终态后结束。队列位次也可通过任务列表重新查询。
- `GET /api/jobs/{id}/artifacts` 返回当前任务可访问的 `pptx/pptxName/exports/slides/cover`，提取任务额外返回 `templates`。

`state` 包括 `queued/preparing/running/exporting/stopping/done/failed/cancelled`。在本任务的生成目录内，新生成的页面可在制作中预览。最终 PPTX 仅在交付登记完成后可下载。

多份 PPTX 可在任务的 `exports/studio-delivery.json` 中用 `{"pptx":"文件名.pptx"}` 指定主文件。服务可识别同一文稿的基础版及增强版，也可合并仅保存时间不同的重复导出。预览和下载均指向通过文件检查的主交付。发布检查涵盖文件结构、页数、画幅和交接完整性。标题、数值、正文和讲稿沿用制稿时的核对流程。

配置支持 `PPT_STUDIO_DB`、`PPT_STUDIO_JOBS_DIR`、`PPT_STUDIO_PROJECTS_DIR`、`PPT_STUDIO_TEMPLATES_DIR` 与两个超时参数。服务进程保持单执行槽。

## 已发布作品的精修与导出

- `GET /api/projects/{id}` 返回当前已发布版本和页序。`exports` 列出当前 PPTX 和已保留的历史下载，历史条目带 `historical: true`。
- `GET /api/projects/{id}/editor/session?pptx=…` 加载整稿可视化精修会话，返回 `deckVersion`、是否原稿保真 `native`，以及所有页面带确定性 `data-edit-id` 标记的清洗后 SVG、画幅与讲稿。遇到旧版本返回 409。
- `POST /api/projects/{id}/editor/images?name=…` 上传单张替换图片（PNG/JPEG/WebP，校验真实文件头，上限 20MB），暂存于任务区并返回 `assetToken` 和预览地址；`GET /api/projects/{id}/editor/images/{token}` 读取该暂存图片预览。
- `GET /api/projects/{id}/slides/{index}/text?pptx=…` 返回该页的文本片段、字号、颜色、可点选的 SVG 和页面版本指纹。页码从 0 开始。
- `POST /api/projects/{id}/postprocess` 使用当前 `pptx` 路径作为版本前提条件。可视化精修传 `action: "visual_edit"`、`deckVersion`、`pagePlan`（重排/保留/复制/删除页序）与 `slideOps`（逐页结构化指令：`set_text` 含自动折行、`set_style`、`move`、`resize`、`replace_image`、`reorder_layer`、`duplicate`、`delete`），JSON 请求体上限 2MB。轻编辑传 `action: "text"`、`page`、`version`、`updates`。单页重做传 `action: "redo"`、`page`、`instruction` 和 `model`。补配旁白传 `action: "narration"`。
- 后处理任务通过现有 `GET /api/jobs/{id}` 和 `/events` 跟踪。新版通过校验后替换作品的当前版本。遇到版本冲突返回 409。
- 通过原稿编辑创建的作品，轻编辑和单页重做均以当前已发布 PPTX 为原生底稿。发布前核对未改页面和对应关系，并保留原稿母版、版式和主题。
- 单页重做发布前检查所选页的实际内容，原生版本还会从最终 PPTX 导回本页复核。新版未通过时，继续使用上一版交付。
- `GET /api/projects/{id}/export/pdf?pptx=…` 下载保留幻灯片画幅的多页 PDF；`/export/png` 下载按页序组织的高分辨率 PNG ZIP。两项使用服务端 Playwright 和 Chromium。Chromium 无法解码页面时返回 422 `export_failed`，错误信息包含对应页码。
- `GET /api/health` 的 `capabilities.model_quota` 按制作模型标识返回已知的冷却结束时间（Unix 秒）。制作端提交时仍校验额度，避免在页面状态刷新之前接受已进入冷却的模型。
