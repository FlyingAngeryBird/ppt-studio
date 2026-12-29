# PPT Studio

<p align="center">
  <strong>An End-to-End AI Presentation Workbench Turning Topics, Documents, Web Pages &amp; Images into Native Editable PPTX</strong>
</p>

<p align="center">
  <a href="LICENSE"><img src="https://img.shields.io/badge/License-MIT-blue.svg" alt="License: MIT"></a>
  <img src="https://img.shields.io/badge/Python-3.10--3.14-3776AB.svg" alt="Python 3.10-3.14">
  <img src="https://img.shields.io/badge/Node.js-20%2B-339933.svg" alt="Node.js 20+">
  <img src="https://img.shields.io/badge/Frontend-Zero--Build%20ES%20Modules-F7DF1E.svg" alt="Zero-Build ES Modules">
  <img src="https://img.shields.io/badge/Mode-Local%20%7C%20WeCom%20Enterprise-6E56CF.svg" alt="Local and Enterprise Modes">
</p>

<p align="center">
  <a href="README.md">简体中文</a> | <strong>English</strong> | <a href="THIRD_PARTY_NOTICES.md">Third-Party Notices</a> | <a href="studio/API.md">API Reference</a>
</p>

<p align="center">
  <img src="docs/assets/screenshots/home-composer.png" alt="PPT Studio Home Composer" width="100%">
</p>

---

**PPT Studio** is a full-featured local-first and enterprise-ready AI presentation platform. It turns prompts, uploaded documents, URLs, slide images, and legacy `.pptx` files into **native, fully editable PowerPoint (`.pptx`) decks** with native charts, native tables, speaker notes, live preview, an in-browser visual editor, and OS-level task sandboxing.

> Slide generation and native PPTX compilation are powered by [PPT Master](https://github.com/hugohe3/ppt-master) (MIT), and headless agent execution is powered by [DeepSeek Harness CLI (`@deepseek-ai/dsh`)](https://github.com/deepseek-ai/deepseek-harness) (MIT). See [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md) for complete attributions, local patch disclosures, and license boundaries.

---

## Visual Walkthrough

### Universal Dual-Engine 2.0 · Multi-Style Native Slide Showcase
5 base themes, 18 visual style palettes, and 19 parametric layouts measured with FreeType metrics and compiled directly into editable SVG + native PowerPoint charts & tables.

![Multi-Style Native Slide Showcase](docs/assets/screenshots/showcase-styles.png)

### Interactive Pyramid Blueprint Planning
In **Standard** mode, align on audience goals first, then inspect and edit slide-by-slide titles, claims, chart/table data, and visual themes before generation.

![Interactive Pyramid Blueprint Planning](docs/assets/screenshots/conversation-blueprint.png)

### Built-in Fullscreen Visual Editor
Edit finished decks directly in the browser with slide thumbnail drag-reordering, 8-handle resize, smart snap guides, inline text editing, live property inspection, and versioned PPTX republishing.

![Fullscreen Visual Slide Editor](docs/assets/screenshots/visual-editor.png)

### Template Marketplace & Composable Presets
Compose narrative playbooks, aspect-ratio layouts, brand design skills, and master decks—or extract reusable templates from existing `.pptx` files.

![Template Marketplace](docs/assets/screenshots/templates-gallery.png)

### Enterprise Multi-Tenant Admin Console (`PPT_STUDIO_AUTH_MODE=wecom`)
Monitor 7-day production trends and model distribution, manage per-user quota overrides, hot-reload model/AI-image policies, govern shared templates, export CSV audit logs, and control graceful drain releases.

![Enterprise Admin Console](docs/assets/screenshots/admin-console.png)

---

## Key Features

- **Full-Spectrum Authoring Workflows**:
  - **Quick** (one-shot direct generation) & **Standard** (two-stage interactive planning: align audience/message → review slide-by-slide outline & theme → generate, with live material add/replace/remove inside conversations).
  - **6 Creation Routes**: Dialog-to-PPTX, Document/URL-to-PPTX (`.md`, `.docx`, `.xlsx`, `.pdf`, web pages), Image-to-Layered Editable PPTX (with local RapidOCR & side-by-side visual checks), Legacy Deck Beautification (1:1 text preservation), Native Deck Editing (byte-identical preservation of untouched slides), and Reusable Template Extraction.
- **Universal Dual-Engine Design System 2.0**:
  - Parametric semantic compiler with **5 base themes**, **18 visual style palettes**, and **19 adaptive layouts** using FreeType font metrics for deterministic line wrapping, overflow prevention, and millisecond compilation into native PowerPoint charts and tables.
  - Seamless fallback to freeform SVG authoring for custom aspect ratios (4:3, 3:4, 9:16, 1:1, A4), corporate master templates, and custom visuals.
- **Auditable Web Research & Fact Provenance**:
  - Supports both closed-book (user materials only) and authorized web research with excerpt verification, slide-level citations, and resumable progress checkpoints.
- **Live Sketch Canvas, Concurrent Visual Inspection & 3-Tier Self-Healing Export**:
  - Shared reference-counted SSE streaming with live outline & slide thumbnails.
  - Concurrent Playwright/Chromium rendering for visual review and isolated PDF / PNG ZIP exports.
  - Deterministic `lxml` SVG sanitization and 3-tier native export recovery to prevent last-mile export failures.
- **Built-in Fullscreen Visual Editor (Zero Frontend Build Step)**:
  - Native ES modules offering selection, group selection, marquee multi-select, drag/8-handle resize, smart alignment guides, inline multi-line text editing, 31-font picker, color palettes, image replacement, layer ordering, drag-to-reorder slide thumbnails, Undo/Redo, native chart/table group protection, single-slide AI redo, and narration synthesis.
- **OS-Level Sandbox Isolation**:
  - **macOS**: Kernel Seatbelt sandboxing plus a controlled per-task HTTP(S) proxy with public-IP verification and TLS-verified DoH fallback to block SSRF / localhost traversal.
  - **Linux**: Unprivileged `bubblewrap` + `slirp4netns` + `libseccomp` namespace and network isolation.
- **Single-User Local Mode & Multi-Tenant WeCom Enterprise Mode**:
  - Runs out-of-the-box on `127.0.0.1:7900` with SQLite WAL persistence and dual-lane FIFO queues (`planning` & `production`).
  - Switch `PPT_STUDIO_AUTH_MODE=wecom` to unlock WeCom OAuth2 SSO / Web QR login, strict per-user tenant isolation, template visibility ACLs, daily quota governance, a 4-tab Admin Console (live drain control, user overrides, hot-reloaded model/capability policies, CSV audit export), and production deployment scripts under `deploy/`.

---

## Quick Start

### Prerequisites

- **OS**: macOS (Apple Silicon / Intel) or Linux (Ubuntu 22.04 / 24.04 recommended)
- **Python**: `3.10` – `3.14`
- **Node.js**: `20+`
- **Linux Only**: `bubblewrap`, `slirp4netns`, `libseccomp` (with unprivileged user namespaces enabled)

### Install & Run

```bash
git clone https://github.com/FlyingAngeryBird/ppt-studio.git
cd ppt-studio

# Install Python venv, PPT Master deps, RapidOCR, and DeepSeek Harness CLI
./setup.sh

# Optional (recommended): install Playwright & Chromium for visual review and PDF/PNG export
./setup.sh --with-visual-review

# Install credential-free default Kimi routing profile
dsh_home="${PPT_STUDIO_DSH_HOME:-$PWD/engine/.dsh-home}"
mkdir -p "$dsh_home/profiles/headless"
test -e "$dsh_home/profiles/headless/cordis.patch.yml" || \
  cp engine/cordis.patch.yml.example "$dsh_home/profiles/headless/cordis.patch.yml"

# Add your API key(s) (e.g., VOLCENGINE_API_KEY or DEEPSEEK_API_KEY) to studio/.env
# and engine/.dsh-home/.env, then start the server:
./start.sh
```

Visit **`http://127.0.0.1:7900`** and verify health with `curl -s http://127.0.0.1:7900/api/health`. See [`.env.example`](.env.example) for all configuration options.

---

## Testing

All automated tests run in isolated temporary directories with a mock engine (zero external API charges):

```bash
# Run full Studio test suite (535 tests)
ppt-master/.venv/bin/python -m unittest discover -s studio/tests -v

# Run upstream PPT Master test suite (1,355 tests)
ppt-master/.venv/bin/python -m unittest discover -s ppt-master/skills/ppt-master/scripts/tests -v
```

---

## Acknowledgments & References

PPT Studio gratefully builds upon and references the following projects, asset libraries, and methodologies (see [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md) for complete copyright notices, versions, local patches, and license boundaries):

- **[PPT Master](https://github.com/hugohe3/ppt-master)** (Hugo He, MIT) — Core presentation authoring workflows, SVG-to-PPTX native exporter, quality gates, and templates.
- **[DeepSeek Harness CLI (`@deepseek-ai/dsh`)](https://github.com/deepseek-ai/deepseek-harness)** (DeepSeek, MIT) — Headless Agent execution harness and Cordis plugin runtime.
- **Bundled Icon & Sound Assets (via PPT Master)**: [CHUNK Icons](https://www.figma.com/community/file/1327310800295849271/chunk-icons) (Noah Jacobus, CC BY 4.0), [Tabler Icons](https://github.com/tabler/tabler-icons) (MIT), [Phosphor Icons](https://github.com/phosphor-icons/core) (MIT), [Simple Icons](https://github.com/simple-icons/simple-icons) (CC0 1.0 + Trademark Notice), [Kenney Audio](https://kenney.nl/) (CC0 1.0), and [BigSoundBank](https://bigsoundbank.com/) (CC0 1.0).
- **Ecosystem Libraries**: `python-pptx`, `lxml`, `Pillow`, `Playwright` & Chromium, `RapidOCR`, `openpyxl`, `python-docx`, `BeautifulSoup4`, `curl_cffi`, `Bubblewrap`, `slirp4netns`, and optional PDF parser `PyMuPDF` (**AGPL-3.0**).
- **Design & Structuring Methodologies**: *The Pyramid Principle* (Barbara Minto) and *CRAP Design Principles* (Robin Williams, via PPT Master).

---

## License

- **PPT Studio** (`studio/`, `engine/policies/`, `deploy/`, `scripts/`, etc.): [MIT License](LICENSE) — Copyright (c) 2026 FlyingAngeryBird.
- **`ppt-master/`**: [MIT License](ppt-master/LICENSE) — Copyright (c) 2025-2026 Hugo He (with two small localized performance patches documented in [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md)).
- **`@deepseek-ai/dsh`**: MIT License — Copyright (c) 2026 DeepSeek.
- **Bundled Assets & Optional Dependencies**: Third-party icons/sounds retain their original licenses (CC BY 4.0 / MIT / CC0 1.0); optional `PyMuPDF` is licensed under **AGPL-3.0**. See [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md).
