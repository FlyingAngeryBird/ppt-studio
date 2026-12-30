# PPT Studio

<p align="center">
  <strong>Turn an idea, document, web page, screenshot, or existing deck into a genuinely editable PowerPoint presentation.</strong>
</p>

<p align="center">
  <a href="LICENSE"><img src="https://img.shields.io/badge/License-MIT-blue.svg" alt="License: MIT"></a>
  <img src="https://img.shields.io/badge/Python-3.10--3.14-3776AB.svg" alt="Python 3.10-3.14">
  <img src="https://img.shields.io/badge/Node.js-20%2B-339933.svg" alt="Node.js 20+">
</p>

<p align="center">
  <a href="README.md">简体中文</a> | <strong>English</strong> | <a href="THIRD_PARTY_NOTICES.md">Third-Party Notices</a>
</p>

<p align="center">
  <img src="docs/assets/screenshots/home-composer.png" alt="PPT Studio Home Workspace" width="100%">
</p>

---

Most AI slide generators leave you with one of two frustrations: slides exported as flat, uneditable images, or repetitive layouts with overflowing text that you still have to rebuild from scratch.

**PPT Studio** is a complete browser-based workspace built to take you all the way from rough materials to a polished, fully editable `.pptx` file—covering outlining, styling, live slide previews, in-browser visual editing, and versioned exports. Run it locally on your own machine out of the box, or connect it to WeCom for team-wide use.

> Presentation authoring and native PPTX export are powered by [PPT Master](https://github.com/hugohe3/ppt-master) (MIT), and task execution runs on [DeepSeek Harness](https://github.com/deepseek-ai/deepseek-harness) (MIT). See [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md) for full attributions and license details.

---

## What You Can Do With PPT Studio

### 1. Start From Whatever You Already Have
- **A simple prompt**: Describe your topic, audience, key message, and target page count.
- **Documents & web links**: Drop in Word (`.docx`), Excel (`.xlsx`), PDF, Markdown, plain text, or paste web URLs—PPT Studio extracts and synthesizes the material automatically.
- **Slide screenshots or photos**: Turn slide images into layered, editable PowerPoint slides with recognized text you can freely rewrite.
- **Existing `.pptx` decks**:
  - **Beautify**: Redesign the visual presentation of an older deck while keeping your original text, slide count, and order intact.
  - **Edit in place**: Update only the slides you specify while leaving untouched slides exactly as they were.

---

### 2. Fast One-Shot Drafts, or Collaborative Slide-by-Slide Planning
- **Quick Mode**: Ideal for weekly updates and clear briefs—submit and watch each slide appear live as it is created.
- **Standard Mode**: Built for high-stakes proposals and executive reviews. First align on audience and thesis, then review a structured slide-by-slide outline complete with chart and table previews.
  - Edit slide titles, talking points, and speaker notes directly on the confirmation card, or switch color themes before generation starts;
  - Add, replace, or remove uploaded reference files mid-conversation;
  - Optionally enable web research with cited sources, or keep generation strictly closed-book to your own uploaded materials.

![Interactive Outline and Blueprint Confirmation](docs/assets/screenshots/conversation-blueprint.png)

---

### 3. Rich Visual Styles & Truly Editable Native Output
- **18 distinct visual styles & 5 base themes**: Choose from clean business minimalism, warm paper & ink notes, dark engineering blueprints, editorial magazines, chalkboard, and more.
- **19 adaptive slide layouts**: Covers, section dividers, KPI cards, multi-column pillars, comparisons, timelines, funnels, quadrants, roadmaps, charts, and tables—automatically fitted to prevent text overflow.
- **Flexible aspect ratios**: Standard 16:9, 4:3, portrait 9:16, 3:4 social cards, 1:1 square, banner, and A4.
- **Real native PowerPoint objects**: Text, shapes, tables, and charts (with editable underlying data) open cleanly in PowerPoint and WPS, complete with speaker notes, optional AI narration, and PDF / PNG pack exports.

![Multi-Style Rendered Slide Showcase](docs/assets/screenshots/showcase-styles.png)

---

### 4. Fine-Tune Finished Decks Right in the Browser
When a deck is 90% ready and just needs a few tweaks, click **Visual Edit** without leaving the browser:

- Select individual elements or whole cards, multi-select, drag, resize with 8 handles, snap to alignment guides, and zoom smoothly;
- Double-click any text to edit inline, pick from 31 fonts and custom color palettes, swap images from your computer, reorder layers, and undo/redo freely;
- Drag slide thumbnails on the left to reorder, duplicate, or delete pages—or trigger a **single-slide AI redo** without touching slides you already like;
- Every saved edit publishes a new `.pptx` while keeping previous versions available for download.

![Fullscreen In-Browser Visual Editor](docs/assets/screenshots/visual-editor.png)

---

### 5. Composable Template Gallery & Template Extraction
- For everyday 16:9 decks, you don't need to pick any template at all.
- When you want a specific narrative structure (decision briefing, quarterly review, sales proposal, pitch deck, workshop) or brand look, mix and match **Narrative Playbooks**, **Page Layouts**, **Design Skills**, and **Full Decks** in the Template Gallery.
- Upload any reference `.pptx` to extract a reusable template you can apply to future decks with one click.

![Template Gallery](docs/assets/screenshots/templates-gallery.png)

---

### 6. Personal Desktop Workbench & Team Governance
- **Local single-user mode (default)**: Runs privately on your own machine; all uploads, drafts, and finished decks stay local.
- **Team mode (WeCom integration)**: Flip a configuration flag to deploy for an entire organization—featuring employee SSO/QR login, per-user workspace isolation, private vs. company-shared templates, and a built-in **Admin Console** for usage trends, daily quota management, model/image controls, audit exports, and smooth maintenance windows.

![Team Admin Console](docs/assets/screenshots/admin-console.png)

---

## Quick Start

### Requirements
- **OS**: macOS or Linux (Ubuntu 22.04 / 24.04 recommended)
- **Python**: 3.10 – 3.14
- **Node.js**: 20+
- **Linux only**: `bubblewrap`, `slirp4netns`, `libseccomp`

### Setup & Launch

```bash
# 1. Clone and install dependencies (include --with-visual-review for visual checks & PDF/PNG export)
git clone https://github.com/FlyingAngeryBird/ppt-studio.git
cd ppt-studio
./setup.sh --with-visual-review

# 2. Copy the default model routing template
mkdir -p engine/.dsh-home/profiles/headless
cp engine/cordis.patch.yml.example engine/.dsh-home/profiles/headless/cordis.patch.yml

# 3. Add your API key(s) (e.g., VOLCENGINE_API_KEY or DEEPSEEK_API_KEY) to
#    studio/.env and engine/.dsh-home/.env, then start:
./start.sh
```

Open **`http://127.0.0.1:7900`** in your browser. See [`.env.example`](.env.example) for all optional keys (stock photos, AI image generation, TTS narration, and team mode).

---

## Further Documentation

- **Team Deployment**: [WeCom Setup Guide](deploy/IT_WECOM_SETUP_GUIDE.md) · [Enterprise Architecture](docs/ENTERPRISE_ARCHITECTURE.md) · [Admin Console Spec](docs/ADMIN_CONSOLE_V1.md) · [Rollback Guide](docs/ROLLBACK.md)
- **Developer Docs**: [API Reference](studio/API.md) · [Design System](docs/UNIVERSAL_DESIGN_SYSTEM.md) · [Architecture Map](docs/memory/ARCHITECTURE_MAP.md) · [Changelog](docs/memory/CHANGELOG.md)
- **Automated Tests**: Run `ppt-master/.venv/bin/python -m unittest discover -s studio/tests -v` (535 offline tests, zero API usage).

---

## Acknowledgments & References

PPT Studio gratefully builds upon the following open-source projects, creative assets, and methodologies (see [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md) for exact versions, local modifications, and full licenses):

- **[PPT Master](https://github.com/hugohe3/ppt-master)** (Hugo He, MIT) — Core presentation workflows, native PPTX export, quality checks, and templates.
- **[DeepSeek Harness (`@deepseek-ai/dsh`)](https://github.com/deepseek-ai/deepseek-harness)** (DeepSeek, MIT) — Agent execution runtime.
- **Bundled Icons & Sounds (via PPT Master)**: [CHUNK Icons](https://www.figma.com/community/file/1327310800295849271/chunk-icons) (Noah Jacobus, CC BY 4.0), [Tabler Icons](https://github.com/tabler/tabler-icons) (MIT), [Phosphor Icons](https://github.com/phosphor-icons/core) (MIT), [Simple Icons](https://github.com/simple-icons/simple-icons) (CC0 1.0 + trademark disclaimer), [Kenney Audio](https://kenney.nl/) (CC0 1.0), and [BigSoundBank](https://bigsoundbank.com/) (CC0 1.0).
- **Open-Source Ecosystem**: `python-pptx`, `Playwright` & Chromium, `RapidOCR`, `Pillow`, `lxml`, `openpyxl`, `python-docx`, `BeautifulSoup4`, `Bubblewrap`, `slirp4netns`, and optional PDF parser `PyMuPDF` (**AGPL-3.0**).
- **Methodology References**: *The Pyramid Principle* (Barbara Minto) and *CRAP Design Principles* (Robin Williams, via PPT Master).

---

## License

- **PPT Studio**: [MIT License](LICENSE) — Copyright (c) 2026 FlyingAngeryBird.
- **`ppt-master/`**: [MIT License](ppt-master/LICENSE) — Copyright (c) 2025-2026 Hugo He (with two minor performance patches disclosed in [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md)).
- **`@deepseek-ai/dsh`**: MIT License — Copyright (c) 2026 DeepSeek.
- **Bundled Assets & Optional Dependencies**: Third-party icons/sounds retain their original licenses (CC BY 4.0 / MIT / CC0 1.0); optional `PyMuPDF` is licensed under **AGPL-3.0**.
