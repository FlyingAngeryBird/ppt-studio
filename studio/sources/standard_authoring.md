# Studio Standard 制作开局

以下是一页自由设计、无配图和原生数据对象的有效格式示例。把示例中的值换成已确认方案和资料，在上下文中完成整份文档后直接写入任务提示指定的文件。保留英文栏名、标题和首行版本标记。先完成设计规格与确认内容的核对，再从设计规格投射锁定值。适用的条件字段仍按本任务的 Design Spec / Execution Lock 权威原文处理。

## design_spec.md

```markdown
<!-- ppt-master-schema: design-spec/v1 -->
# 周报复盘 - Design Spec

## I. Project Information

| Item | Value |
| --- | --- |
| Project Name | 周报复盘 |
| Canvas Format | PPT 16:9 (1280×720) |
| Page Count | 1 |
| Primary Language | zh-CN |
| Target Audience | 运营负责人 |
| Communication Intent | 比较完成量和返工量 |
| Desired Audience Outcome | 能区分两个指标并决定下周优先复查返工 |
| Core Message / Ask / Action | 完成 30 件，返工 3 件，下周优先复查返工 |
| Delivery Context | 周会投屏 |
| Artifact Afterlife | 会后归档供复盘 |
| Reading Mode | balanced |
| Content Strategy | 保留运营记录的事实和计量口径 |
| Design Style | swiss-minimal |
| AI Image Acquisition Path | not applicable |
| Generation Mode | continuous |
| Spec Refinement | disabled |
| Speaker Notes | enabled — explicit user instruction |
| Custom Animations | disabled — workflow default |
| Narration Audio | disabled — workflow default |
| Created Date | 2026-12-07 |

## II. Canvas Specification

| Property | Value |
| --- | --- |
| Format | PPT 16:9 |
| Dimensions | 1280 × 720 |
| viewBox | `0 0 1280 720` |
| Margins | 64 px |
| Content Area | 1152 × 592 |

## III. Visual Theme

### Theme Style

- **Mode**: briefing
- **Visual style**: swiss-minimal
- **Theme**: 指标清晰对比
- **Tone**: 克制、直接

### Color Scheme

| Role | HEX | Purpose |
| --- | --- | --- |
| Background | #FFFFFF | 画布 |
| Secondary background | #F1F5F9 | 次级区域 |
| Primary | #17365D | 主要指标 |
| Accent | #A04909 | 返工提示 |
| Secondary accent | #20645B | 补充提示 |
| Body text | #192536 | 正文 |
| Secondary text | #475569 | 口径和注释 |
| Divider | #CBD5E1 | 分隔线 |

## IV. Typography System

### Font Plan

| Role | Character (Reference) | Primary | English if non-English | Fallback tail |
| --- | --- | --- | --- | --- |
| Title | 清晰稳重 | Microsoft YaHei | Arial | sans-serif |
| Body | 平实易读 | Microsoft YaHei | Arial | sans-serif |

- **Title stack**: Microsoft YaHei, Arial, sans-serif
- **Body stack**: Microsoft YaHei, Arial, sans-serif

### Font Size Hierarchy

| Purpose | Anchor Size (px) |
| --- | ---: |
| Body | 26 |
| Title | 48 |
| Subtitle | 30 |
| Annotation | 20 |

## V. Layout Principles

### Deck-wide Direction

- **Hierarchy direction**: 先见结论，再看数量与复查建议
- **Composition tendency**: 两项数据并排，建议收尾
- **Cross-page continuity**: 通用标题和指标样式
- **Spacing posture**: 留白突出独立指标
- **Spacing anchors**: page margin 64 px, block gap 32 px, column gutter 24 px, corner radius 0 px, body leading 36 px

## VI. Icon Usage Specification

- **Primary bundled library**: none

| Icon Path | Suitable Scenarios |
| --- | --- |

## VIII. Image Resource List

| Filename | Dimensions | Ratio | Purpose | Type | Image pattern | Crop Policy | Acquire Via | Status | Reference | text_policy | page_role |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |

## IX. Content Outline

### Part 1: 周报复盘

#### Slide 01 - 完成 30 件，返工 3 件

- **Audience move**: 从不知道本周完成和返工情况，到能分辨两个指标并确定复查重点。
- **Relationships**: 本周运营记录并列报告完成量与返工量，返工是下周复查的对象。
- **Title**: 完成 30 件，返工 3 件
- **Core message**: 下周优先复查返工。
- **Content**: 完成 30 件 · 返工 3 件 · 下周优先复查返工
- **Cover impact**: 原样给出两个指标，先读数量，再读行动建议。

## X. Speaker Notes Requirements

- **Generation**: enabled
- **Filename**: match each SVG filename under `notes/`
- **Content**: 沿用运营记录中的两项计数，并说明复查动作。
- **Total duration**: 20 秒
- **Notes style**: conversational
- **Presentation purpose**: 比较完成量和返工量
```

## spec_lock.md

```markdown
<!-- ppt-master-schema: spec-lock/v1 -->
# Execution Lock

## canvas
- viewBox: 0 0 1280 720
- format: PPT 16:9

## communication
- primary_language: zh-CN
- audience: 运营负责人
- objective: 比较完成量和返工量，帮助负责人区分两个指标并决定下周优先复查返工。
- core_message: 完成 30 件，返工 3 件，下周优先复查返工
- consumption_mode: balanced

## mode
- mode: briefing

## visual_style
- visual_style: swiss-minimal

## colors
- bg: #FFFFFF
- secondary_bg: #F1F5F9
- primary: #17365D
- accent: #A04909
- secondary_accent: #20645B
- text: #192536
- secondary_text: #475569
- divider: #CBD5E1

## typography
- font_family: Microsoft YaHei, Arial, sans-serif
- title_family: Microsoft YaHei, Arial, sans-serif
- body_family: Microsoft YaHei, Arial, sans-serif
- body: 26
- title: 48
- subtitle: 30
- annotation: 20

## icons
- library: none
- inventory: none

## page_rhythm
- P01: anchor

## pptx_structure
- mode: flat

## forbidden
- `mask`, `<style>`, `class`, external CSS, `<foreignObject>`, `textPath`, `@font-face`, `<animate*>`, `<set>`, `<script>` / event attributes, `<iframe>`
- HTML named entities in text; write typography as raw Unicode and escape XML reserved characters
```

多页时为每页写一个按顺序编号的 `#### Slide NN - ...` 块、一行 `Pnn` 节奏及一张同序 SVG。启用备注时，SVG `01_周报.svg` 对应 `notes/total.md` 中的 `# 01_周报` 和拆分后的 `notes/01_周报.md`。相邻页的段落以独占一行的 `---` 分隔，讲稿写自然段。关闭备注时，§X 仅保留 `- **Generation**: disabled`。带模板、配图、图表表格、数学内容或其他条件的任务须填本轮命中的权威字段。`Fact IDs` 只写本页实际使用的查证事实编号。
