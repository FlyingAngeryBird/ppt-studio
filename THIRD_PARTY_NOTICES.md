# Third-Party Notices, Attributions & References

PPT Studio's own source code (`studio/`, `engine/policies/`, `engine/dsh.sh`, `deploy/`, `scripts/`, `setup.sh`, `start.sh`, and top-level documentation) is released under the [MIT License](LICENSE).

PPT Studio builds upon and integrates several outstanding open-source projects, creative asset libraries, runtime dependencies, and design methodologies. The MIT license of PPT Studio **does not** override the respective licenses, copyright notices, attribution obligations, or trademark boundaries of the third-party components listed below.

---

## 1. Core Upstream Projects & Execution Engines

### 1.1 PPT Master
- **Project**: [hugohe3/ppt-master](https://github.com/hugohe3/ppt-master)
- **Copyright**: Copyright (c) 2025-2026 Hugo He
- **License**: MIT License (full text preserved at [`ppt-master/LICENSE`](ppt-master/LICENSE))
- **Role in PPT Studio**: Provides the core presentation authoring workflows (`SKILL.md`), source-to-Markdown converters, SVG-to-native-PPTX compiler (`svg_to_pptx.py`), native charts/tables specification, SVG quality checker, built-in templates, icon library, sound library, and post-processing utilities under `ppt-master/`.
- **Local Modifications Disclosure**: Consistent with the MIT License, PPT Studio ships the upstream `ppt-master/` tree intact with its original license and documentation, plus two minor localized performance patches in `ppt-master/skills/ppt-master/scripts/`:
  1. `project_management/cli.py` (and `tests/test_project_startup.py`): Defers page-projection imports until required by context subcommands to reduce CLI startup latency.
  2. `svg_to_pptx/drawingml/elements.py` & `utils.py` (and `tests/test_text_measure.py`): Reuses exact glyph advances for uniform Han runs and single-script text frames during text measurement.

### 1.2 DeepSeek Harness CLI (`@deepseek-ai/dsh`)
- **Project**: [deepseek-ai/deepseek-harness](https://github.com/deepseek-ai/deepseek-harness) (`apps/cli`)
- **Package**: `@deepseek-ai/dsh` (pinned in `engine/package.json`)
- **Copyright**: Copyright (c) 2026 DeepSeek
- **License**: MIT License
- **Role in PPT Studio**: Serves as the headless Agent execution harness invoked by `engine/dsh.sh` and governed by PPT Studio's Cordis policy modules (`engine/policies/*.mjs`).

```text
MIT License

Copyright (c) 2026 DeepSeek

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all
copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
SOFTWARE.
```

---

## 2. Bundled Creative Assets (via PPT Master)

### 2.1 Icon Libraries (12,027 SVG Icons)
Full provenance, snapshot commits, compatibility aliases, and full license notices are maintained in [`ppt-master/skills/ppt-master/templates/icons/THIRD_PARTY_NOTICES.md`](ppt-master/skills/ppt-master/templates/icons/THIRD_PARTY_NOTICES.md).

| Asset Pack | Upstream Source | Author / Copyright | License | Notes |
| --- | --- | --- | --- | --- |
| **CHUNK Icons** (`chunk-filled`, 641 icons) | [CHUNK Icons (Figma)](https://www.figma.com/community/file/1327310800295849271/chunk-icons) / [SVG Repo](https://www.svgrepo.com/collection/chunk-16px-thick-interface-icons/) / [Wikimedia Commons](https://commons.wikimedia.org/wiki/Category:Chunk_Icons) | Noah Jacobus | **CC BY 4.0** | Normalized to 24×24 `currentColor` by PPT Master; attribution required |
| **Tabler Icons v3.46.0** (`tabler-filled` & `tabler-outline`, 6,193 icons) | [tabler/tabler-icons](https://github.com/tabler/tabler-icons) | Copyright (c) 2020-2026 Paweł Kuna | **MIT** | Includes legacy compatibility aliases |
| **Phosphor Icons Core v2.1.1** (`phosphor-duotone`, 1,518 icons) | [@phosphor-icons/core](https://github.com/phosphor-icons/core) | Copyright (c) 2023 Phosphor Icons | **MIT** | `-duotone` filename suffixes normalized locally |
| **Simple Icons 16.28.0** (`simple-icons`, 3,675 icons) | [simple-icons/simple-icons](https://github.com/simple-icons/simple-icons) | Simple Icons Contributors | **CC0 1.0** + Trademark Notice | Brand marks may carry separate trademarks & usage guidelines; inclusion does not grant trademark rights |

### 2.2 Sound Effects Libraries (186 WAV Clips)
Full provenance, SHA-256 digests, and license text are maintained in [`ppt-master/skills/ppt-master/templates/sounds/THIRD_PARTY_NOTICES.md`](ppt-master/skills/ppt-master/templates/sounds/THIRD_PARTY_NOTICES.md).

| Asset Pack | Upstream Source | Author | License | Notes |
| --- | --- | --- | --- | --- |
| **Kenney Interface Sounds v1.0** (100 clips) | [kenney.nl/assets/interface-sounds](https://kenney.nl/assets/interface-sounds) | Kenney Vleugels | **CC0 1.0** | Transcoded to PCM 16-bit 44.1 kHz WAV |
| **Kenney UI Audio** (51 clips) | [kenney.nl/assets/ui-audio](https://kenney.nl/assets/ui-audio) | Kenney Vleugels | **CC0 1.0** | Transcoded to PCM 16-bit 44.1 kHz WAV |
| **BigSoundBank** (35 clips) | [bigsoundbank.com](https://bigsoundbank.com/) | Joseph Sardin | **CC0 1.0** | Resampled to PCM 16-bit 44.1 kHz WAV |

---

## 3. Runtime, Document Processing & Browser Dependencies

Installed separately via `./setup.sh` (not vendored into the Git repository):

| Component | Project / Website | License | Purpose |
| --- | --- | --- | --- |
| **python-pptx** | [scanny/python-pptx](https://github.com/scanny/python-pptx) | MIT | Native PowerPoint (`.pptx`) generation & editing |
| **lxml** | [lxml.de](https://lxml.de/) | BSD-3-Clause | High-performance XML/SVG parsing, sanitization & validation |
| **Pillow** | [python-pillow/Pillow](https://github.com/python-pillow/Pillow) | MIT-CMU (HPND) | Image processing, cropping & format normalization |
| **NumPy** | [numpy.org](https://numpy.org/) | BSD-3-Clause | Image array processing |
| **openpyxl** | [openpyxl](https://openpyxl.readthedocs.io/) | MIT | Excel (`.xlsx`/`.xlsm`) source conversion |
| **python-docx** | [python-openxml/python-docx](https://github.com/python-openxml/python-docx) | MIT | Word (`.docx`) source conversion |
| **BeautifulSoup4** | [crummy.com/software/BeautifulSoup](https://www.crummy.com/software/BeautifulSoup/) | MIT | HTML/Web source extraction |
| **Requests** | [psf/requests](https://github.com/psf/requests) | Apache-2.0 | HTTP client for web capture & API adapters |
| **curl_cffi** | [lexiforest/curl_cffi](https://github.com/lexiforest/curl_cffi) | MIT | Optional TLS-fingerprint-impersonating web fetcher |
| **RapidOCR & ONNX Runtime** | [RapidAI/RapidOCR](https://github.com/RapidAI/RapidOCR) / [microsoft/onnxruntime](https://github.com/microsoft/onnxruntime) | Apache-2.0 / MIT | Local OCR for Image-to-PPTX layered reconstruction |
| **Playwright & Chromium** | [microsoft/playwright-python](https://github.com/microsoft/playwright-python) | Apache-2.0 / BSD | Visual inspection rendering, PDF & PNG ZIP export |
| **google-genai** | [googleapis/python-genai](https://github.com/googleapis/python-genai) | Apache-2.0 | Optional Gemini image generation backend |
| **Flask** | [pallets/flask](https://github.com/pallets/flask) | BSD-3-Clause | Upstream PPT Master standalone SVG editor dependency |

> [!WARNING]
> **Optional Copyleft Dependency — PyMuPDF (`fitz`)**:
> The optional PDF-to-Markdown source converter in `ppt-master` uses [PyMuPDF](https://pymupdf.readthedocs.io/), which is licensed under **AGPL-3.0** (not MIT). It is only required when converting PDF source files. If you redistribute PPT Studio bundled with PyMuPDF or run a hosted network service exposing PyMuPDF, review AGPL-3.0 compliance or consult Artifex's commercial licensing terms (see [`ppt-master/skills/ppt-master/scripts/docs/conversion.md`](ppt-master/skills/ppt-master/scripts/docs/conversion.md)).

---

## 4. OS Sandbox & Infrastructure Integrations

- **macOS Seatbelt** (`sandbox-exec`): Apple macOS kernel sandboxing facility used to isolate per-task execution on macOS.
- **Linux Bubblewrap** ([containers/bubblewrap](https://github.com/containers/bubblewrap), LGPL-2.0+), **slirp4netns** ([rootless-containers/slirp4netns](https://github.com/rootless-containers/slirp4netns), GPL-2.0), and **libseccomp** ([seccomp/libseccomp](https://github.com/seccomp/libseccomp), LGPL-2.1): Unprivileged namespace and network isolation stack for Linux deployments.
- **Nginx** (2-clause BSD), **systemd** (LGPL-2.1+), and **WeCom / 企业微信 OpenAPI**: Optional production reverse-proxy, process supervision, and enterprise SSO/notification integration templates under `deploy/`.

---

## 5. Optional External Services (Bring Your Own Key)

PPT Studio does not bundle or redistribute any proprietary model weights or paid media assets. Users connect their own credentials for optional services:

- **LLM Providers**: Volcengine Ark / Kimi (`Kimi K3.1 Pro`), DeepSeek (`DeepSeek V4 Pro` / `DeepSeek Flash`), and other OpenAI-compatible endpoints configured through DeepSeek Harness.
- **Stock Image Search**: [Pexels](https://www.pexels.com/), [Pixabay](https://pixabay.com/), and [Openverse](https://openverse.org/). When CC BY / CC BY-SA imagery is selected via Openverse, PPT Master's attribution workflow inserts slide-level credit automatically (or supports `--strict-no-attribution` for CC0/public-domain-only mode).
- **AI Image Generation & TTS Narration**: Optional adapters for OpenAI, Google Gemini, Qwen / DashScope, Volcengine, Zhipu, MiniMax, Tencent, Edge TTS, ElevenLabs, and CosyVoice.

---

## 6. Methodologies & Design References

- **The Pyramid Principle (金字塔原理)** — *Barbara Minto*: Referenced in PPT Studio's Universal Dual-Engine semantic blueprint (`studio/design_system/blueprint.py`) for conclusion-first chapter structuring, top-down argumentation, and evidence roles.
- **CRAP Design Principles (Contrast, Repetition, Alignment, Proximity)** — *Robin Williams*, *The Non-Designer's Design Book*: Referenced via PPT Master's layout aesthetics, typography hierarchy, and visual review criteria.
