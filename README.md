# PPT Studio

<p align="center">
  <strong>把想法、文档、网页、图片或旧稿，直接变成能在 PowerPoint 里正常编辑的 PPT。</strong>
</p>

<p align="center">
  <a href="LICENSE"><img src="https://img.shields.io/badge/License-MIT-blue.svg" alt="License: MIT"></a>
  <img src="https://img.shields.io/badge/Python-3.10--3.14-3776AB.svg" alt="Python 3.10-3.14">
  <img src="https://img.shields.io/badge/Node.js-20%2B-339933.svg" alt="Node.js 20+">
</p>

<p align="center">
  <strong>简体中文</strong> | <a href="README_EN.md">English</a> | <a href="THIRD_PARTY_NOTICES.md">引用与第三方声明</a>
</p>

<p align="center">
  <img src="docs/assets/screenshots/home-composer.png" alt="PPT Studio 创作台首页" width="100%">
</p>

---

做 PPT 这件事，市面上的 AI 工具常见两个痛点：要么导出来像一整张死图，想改两个字都费劲；要么排版千篇一律、字一多就重叠溢出，生成完还得自己从头返工。

**PPT Studio** 想做的，是一个真正能用到底的 PPT 创作工作台——打开浏览器就能写需求、丢资料、聊大纲、选风格、看实时进度、直接在网页里拖拉精修，最后导出原生可编辑的 `.pptx` 文件。个人装在自己电脑上就能直接用，公司团队也可以接入企业微信多人一起用。

> 项目的演示文稿生成与导出能力基于开源项目 [PPT Master](https://github.com/hugohe3/ppt-master)（MIT），任务执行基于 [DeepSeek Harness](https://github.com/deepseek-ai/deepseek-harness)（MIT）。完整引用与授权说明见 [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md)。

---

## 核心功能一览

### 1. 怎么开始都行：一句话、文档、网页、旧 PPT、甚至截图

不用非得从空白页硬写，手头有什么素材就能直接开工：

- **写主题直接生成**：告诉它你要给谁讲、想讲什么、大概多少页，就能直接开始做。
- **拖入现成文档或网页**：支持上传 Word（`.docx`）、Excel（`.xlsx`）、PDF、Markdown、纯文本，也可以直接贴几个网页链接，系统会自动提炼内容做成幻灯片。
- **图片 / 截图还原成可编辑 PPT**：手头只有几张 PPT 截图或长图？它能识别图片上的文字并重新分层，还原成可以自由改字的演示文稿。
- **旧稿翻新 & 局部修改**：
  - **旧稿美化**：把一份文字内容已经定稿的旧 PPT 重新排版美化，原文、页数和顺序完整保留。
  - **编辑原稿**：只修改你指定的几页，没动过的页面原封不动保留原样。

---

### 2. 赶时间直接出稿，重要汇报先聊清大纲再动手

不同场合对 PPT 的要求不一样，PPT Studio 提供了两种节奏：

- **快速制作**：适合周报、日常分享或素材已经很明确的场景。填好需求直接生成，制作过程中可以在界面里一页一页实时看到成稿进度。
- **深度制作**：适合给管理层、客户做重要提案。系统会先和你确认受众和核心观点，再给出一份按章节排好的逐页大纲（包含图表和表格数据预览）。
  - 在正式生成前，你可以直接在方案卡上修改每一页的标题、正文和演讲稿，自由切换配色主题；
  - 聊到一半发现漏了资料？随时可以补传、替换或移除参考文件，系统会按最新资料重新调整方案；
  - 需要查最新公开信息时支持联网检索并标注出处，涉及内部敏感材料时也可以严格限定只用你上传的文件。

![深度对话策划与逐页方案确认](docs/assets/screenshots/conversation-blueprint.png)

---

### 3. 多种视觉风格可选，导出的是真正可编辑的原生 PPTX

不用自己一点点调字体、对齐和配色：

- **风格丰富不单调**：内建 5 套基础主题和 18 种风格色板——商务极简、纸墨手记、工程蓝图、杂志编辑、黑板粉笔、玻璃拟态、水墨国风等，日常汇报和专业分享都能找到合适的气质；
- **版式随内容自动适配**：覆盖封面、章节页、多栏要点、指标卡片、双栏对比、时间轴、漏斗、四象限、流程路线图、数据图表和表格等 19 种常用版式，文字会自动折行适配，尽量避免溢出和遮挡；
- **多种画幅都支持**：除了常规 16:9 宽屏，也支持 4:3 投影、小红书 3:4、竖屏 9:16、1:1 方图、公众号头图和 A4 排版；
- **导出即原生可编辑**：生成的 `.pptx` 在 PowerPoint 和 WPS 里都能正常改字、挪位置，里面的图表和表格都是原生对象（双击图表就能直接改数据），同时自带每页演讲备注，也支持一键配图、合成语音旁白，以及导出 PDF 和高清图片包。

![多视觉风格实际成稿样张](docs/assets/screenshots/showcase-styles.png)

---

### 4. 做完想微调？直接在浏览器里可视化精修

很多时候一份 PPT 已经满意 90%，只是想改几句文案、把卡片挪一挪、换张配图，或者调一下页面顺序——不用急着下回本地折腾，直接在作品里点「在线精修」就能改：

- **所见即所得编辑**：支持单击选元素、选中整张卡片组、框选多选、拖拽移动、8 方向缩放、对齐参考线吸附和画布自由缩放；
- **改字、换图、调样式**：双击文字即可原位多行编辑，内置 31 款常用字体和配色面板，支持上传本地图片直接替换原图、调整图层上下顺序，随时撤销和重做；
- **整稿编排与单页重做**：左侧缩略图栏直接拖动就能调整页面顺序、复制或删除页面；如果觉得某一页整体重画更好，还可以只对那一页发起**单页 AI 重做**，不影响其他已经满意的页面；
- **历史版本留底**：每次修改保存都会生成新版本，之前的版本自动保留，随时可以重新下载。

![站内全屏可视化精修台](docs/assets/screenshots/visual-editor.png)

---

### 5. 模板广场：能自由混搭，也能从现成 PPT 提取专属模板

- **平时不用选模板也能直接做**，16:9 日常汇报直接写需求最快；
- **想更有章法或套用品牌色**，可以去「模板广场」按需混搭：
  - **内容打法**：决定整份 PPT 的叙事和论证套路（如方案决策汇报、月度经营复盘、咨询式战略报告、客户解决方案、融资路演、产品发布、培训课件等）；
  - **页面版式**：决定画幅比例和页面骨架；
  - **设计风格 / 成套方案**：决定品牌配色和固定母版；
- **提取自己的模板**：上传一份公司常用或你喜欢的 `.pptx`，系统可以把它提炼成可复用模板收进模板广场，以后直接一键套用。

![模板广场与跨类自由搭配](docs/assets/screenshots/templates-gallery.png)

---

### 6. 既能自己本地用，也能给整个团队一起用

- **个人单机使用（默认）**：装在自己电脑上打开浏览器就能用，任务记录、参考资料和生成的 PPT 全部保存在本地，关闭网页再回来也能继续看进度和接着聊。
- **团队多人共用（可选对接企业微信）**：如果想在公司内部部署给几十到几百位同事一起用，配置好企业微信信息后即可开启团队模式：
  - 同事在企业微信里点开就能免登使用，外部电脑扫码登录也会校验本企业成员身份；
  - 每个人的资料、对话和作品互相隔离，提取的模板默认个人私有，管理员可以一键设为全公司共享；
  - 内置「管理后台」，管理员能直接查看全公司用量趋势和模型占比、调整全员或单个同事的每日制作额度、随时开关可用模型和 AI 生图功能、导出审计记录，升级维护时也能平滑暂停新任务而不中断正在生成的 PPT。

![企业团队管理后台](docs/assets/screenshots/admin-console.png)

---

## 快速开始

### 准备环境

- **系统**：macOS 或 Linux（Ubuntu 22.04 / 24.04 推荐）
- **Python**：3.10 – 3.14
- **Node.js**：20 及以上
- **Linux 额外需要**：系统安装 `bubblewrap`、`slirp4netns`、`libseccomp`

### 三步启动

```bash
# 1. 下载代码并安装依赖（带上 --with-visual-review 以启用成稿预览图、PDF 和图片导出）
git clone https://github.com/FlyingAngeryBird/ppt-studio.git
cd ppt-studio
./setup.sh --with-visual-review

# 2. 复制默认模型配置
mkdir -p engine/.dsh-home/profiles/headless
cp engine/cordis.patch.yml.example engine/.dsh-home/profiles/headless/cordis.patch.yml

# 3. 在 studio/.env 和 engine/.dsh-home/.env 中填入你的模型 API Key 后启动
./start.sh
```

启动后在浏览器打开 **`http://127.0.0.1:7900`** 即可使用。

### 常用凭据说明

在 `studio/.env`（以及单独使用命令行所需的 `engine/.dsh-home/.env`）里按需配置即可，完整选项见 [`.env.example`](.env.example)：

| 用途 | 环境变量 | 说明 |
| --- | --- | --- |
| 默认模型（Kimi K3.1 Pro） | `VOLCENGINE_API_KEY` | 火山方舟 Agent Plan |
| 切换 DeepSeek 模型 | `DEEPSEEK_API_KEY` | 支持 DeepSeek V4 Pro / DeepSeek Flash |
| 网络搜图（可选） | `PEXELS_API_KEY`、`PIXABAY_API_KEY` | 不填时自动使用 Openverse 公开图库 |
| AI 生成配图（可选） | `IMAGE_BACKEND` 及对应服务商 Key | 支持 OpenAI、Gemini、火山、通义、智谱等 |
| 语音旁白（可选） | `OPENAI_API_KEY` / `ELEVENLABS_API_KEY` 等 | 也支持内置免费 Edge 音色 |

---

## 进阶与开发者文档

如果你需要把 PPT Studio 部署到公司服务器、对接企业微信，或了解接口与内部实现，可以继续阅读以下文档：

- **团队部署**：[企业微信对接与部署指南](deploy/IT_WECOM_SETUP_GUIDE.md) · [企业版架构说明](docs/ENTERPRISE_ARCHITECTURE.md) · [管理后台说明](docs/ADMIN_CONSOLE_V1.md) · [版本回退指南](docs/ROLLBACK.md)
- **开发参考**：[接口文档](studio/API.md) · [设计系统说明](docs/UNIVERSAL_DESIGN_SYSTEM.md) · [项目结构与模块地图](docs/memory/ARCHITECTURE_MAP.md) · [版本变更记录](docs/memory/CHANGELOG.md)
- **自动化测试**：在项目根目录运行 `ppt-master/.venv/bin/python -m unittest discover -s studio/tests -v`（全部离线运行，不消耗模型额度，535 项测试）。

---

## 引用、参考与致谢

PPT Studio 依赖并借鉴了许多优秀的开源项目、素材库与表达方法论，在此一并致谢（完整版本号、局部修改披露与许可证全文请见 [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md)）：

- **[PPT Master](https://github.com/hugohe3/ppt-master)**（Hugo He，MIT）：提供核心的幻灯片创作工作流、原生 PPTX 转换导出、质量检查、多格式文档转换与模板体系。
- **[DeepSeek Harness (`@deepseek-ai/dsh`)](https://github.com/deepseek-ai/deepseek-harness)**（DeepSeek，MIT）：提供底层 Agent 执行运行时与插件能力。
- **内建开源图标与音效（随 PPT Master 集成）**：
  - [CHUNK Icons](https://www.figma.com/community/file/1327310800295849271/chunk-icons)（Noah Jacobus，CC BY 4.0） · [SVG Repo](https://www.svgrepo.com/)
  - [Tabler Icons](https://github.com/tabler/tabler-icons)（Paweł Kuna，MIT）
  - [Phosphor Icons](https://github.com/phosphor-icons/core)（Phosphor Icons，MIT）
  - [Simple Icons](https://github.com/simple-icons/simple-icons)（CC0 1.0，各品牌商标归原权利人所有）
  - [Kenney Interface Sounds & UI Audio](https://kenney.nl/)（Kenney Vleugels，CC0 1.0） · [BigSoundBank](https://bigsoundbank.com/)（Joseph Sardin，CC0 1.0）
- **核心开源工具**：[python-pptx](https://github.com/scanny/python-pptx)、[Playwright](https://github.com/microsoft/playwright-python) & Chromium、[RapidOCR](https://github.com/RapidAI/RapidOCR)、[Pillow](https://github.com/python-pillow/Pillow)、[lxml](https://lxml.de/)、[openpyxl](https://openpyxl.readthedocs.io/)、[python-docx](https://github.com/python-openxml/python-docx)、[BeautifulSoup4](https://www.crummy.com/software/BeautifulSoup/)、[Bubblewrap](https://github.com/containers/bubblewrap)、[slirp4netns](https://github.com/rootless-containers/slirp4netns)，以及可选 PDF 解析依赖 [PyMuPDF](https://pymupdf.readthedocs.io/)（AGPL-3.0）。
- **表达与设计参考**：
  - 《金字塔原理》（Barbara Minto）—— 参考用于结论先行与结构化逐页大纲组织；
  - 《写给大家看的设计书》CRAP 设计原则（Robin Williams）—— 经由 PPT Master 融入页面排版与视觉规范。

---

## 开源协议

- **PPT Studio 自身代码**：采用 [MIT License](LICENSE) 开源（Copyright (c) 2026 FlyingAngeryBird）。
- **`ppt-master/` 上游目录**：沿用原项目 [MIT License](ppt-master/LICENSE)（Copyright (c) 2025-2026 Hugo He，包含两项局部性能优化微调，详见 [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md)）。
- **`@deepseek-ai/dsh`**：MIT License（Copyright (c) 2026 DeepSeek）。
- **内建第三方图标与音效**：保留原有许可协议（CC BY 4.0 / MIT / CC0 1.0）及品牌商标边界；可选 PDF 转换依赖 `PyMuPDF` 采用 **AGPL-3.0** 协议，如需打包再分发或商用托管请注意遵守其条款。
