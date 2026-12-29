"""Catalogs, template registration, verification and published template lookup."""

import json
import os
import re
import secrets
import sqlite3
from pathlib import Path
from urllib.parse import quote

from services.publication import move_dir_atomic


def _canvas_catalog(runtime, raw):
    return [
        {
            "id": item["id"],
            "label": item.get("label_zh") or item.get("label") or item["id"],
            "dim": item.get("dim", ""),
            "use": item.get("use_zh") or item.get("use_en") or "",
        }
        for item in (raw.get("canvas") or [])
        if isinstance(item, dict) and item.get("id")
    ] or runtime.FALLBACK_CANVAS


def _requested_canvas(runtime, job):
    if job.get("mode") not in {"dialog", "doc"} or job.get("delivery") or not (ratio := job.get("ratio")):
        return None
    for item in runtime._canvas_catalog(runtime.read_json(runtime.CATALOG_PATH)):
        dim = item["dim"]
        if (item["id"] == ratio and isinstance(dim, str)
                and (size := re.fullmatch(r"([1-9]\d*)\s*[x×]\s*([1-9]\d*)", dim, re.I))):
            return tuple(map(int, size.groups()))
    return None


def _catalogs(runtime):
    """汇总 PPT Master 官方选项字典与实时服务能力，供前端可视化控件消费。"""
    raw = runtime.read_json(runtime.CATALOG_PATH)
    caps = runtime._capabilities()
    canvas = runtime._canvas_catalog(raw)
    visual_styles = []
    for group in (raw.get("visual_styles") or []):
        if not isinstance(group, dict):
            continue
        items = []
        for item in (group.get("items") or []):
            if not isinstance(item, dict) or not item.get("id"):
                continue
            sid = item["id"]
            has_preview = (runtime.STYLE_PREVIEWS_DIR / f"{sid}.svg").is_file()
            items.append({
                "id": sid,
                "label": item.get("label_zh") or item.get("label") or sid,
                "desc": item.get("desc_zh") or item.get("desc_en") or "",
                "preview": f"/api/style-preview?id={quote(sid)}" if has_preview else None,
            })
        if items:
            visual_styles.append({
                "group": group.get("group_zh") or group.get("group") or "",
                "items": items,
            })
    delivery_purposes = [
        {
            "id": item["id"],
            "label": item.get("label_zh") or item.get("label") or item["id"],
            "desc": item.get("desc_zh") or item.get("desc_en") or "",
        }
        for item in (raw.get("delivery_purpose") or [])
        if isinstance(item, dict) and item.get("id")
    ] or [
        {"id": "presentation", "label": "演示型 · 远看", "desc": "大字少文，强视觉冲击"},
        {"id": "balanced", "label": "均衡 · 商务", "desc": "主结论配精炼要点与证据"},
        {"id": "text", "label": "文字型 · 近读", "desc": "独立可读，信息完整详实"},
    ]
    narrative_modes = [
        {
            "id": item["id"],
            "label": item.get("label_zh") or item.get("label") or item["id"],
            "desc": item.get("desc_zh") or item.get("desc_en") or "",
        }
        for item in (raw.get("modes") or [])
        if isinstance(item, dict) and item.get("id")
    ] or [
        {"id": "pyramid", "label": "金字塔", "desc": "结论先行、逐层论证"},
        {"id": "narrative", "label": "叙事", "desc": "情境、冲突与解决故事弧"},
        {"id": "instructional", "label": "教学", "desc": "概念拆解、循序渐进"},
        {"id": "showcase", "label": "展示", "desc": "大图大数、视觉领衔"},
        {"id": "briefing", "label": "简报", "desc": "中立完整、便于速览"},
    ]
    icons = [
        {
            "id": item["id"],
            "label": item.get("label_zh") or item.get("label") or item["id"],
            "desc": item.get("desc_zh") or item.get("desc_en") or "",
        }
        for item in (raw.get("icons") or [])
        if isinstance(item, dict) and item.get("id")
    ] or [
        {"id": "tabler-outline", "label": "现代线框图标", "desc": "清爽现代"},
        {"id": "phosphor-duotone", "label": "双色图标", "desc": "层次丰富"},
        {"id": "chunk-filled", "label": "几何实心图标", "desc": "科技硬朗"},
        {"id": "tabler-filled", "label": "圆润实心图标", "desc": "亲和现代"},
        {"id": "emoji", "label": "Emoji 表情", "desc": "轻松活泼"},
        {"id": "none", "label": "不使用图标", "desc": "纯版式与图表"},
    ]
    image_usage = [
        {"id": "ai", "label": "AI 生成配图", "desc": "为主视觉与概念页生成定制插画",
         "available": caps["image_gen"]["ready"],
         "hint": "" if caps["image_gen"]["ready"] else "需在环境配置 IMAGE_BACKEND 及生图 API Key"},
        {"id": "web", "label": "网络高清搜图", "desc": "从商业/免版权图库检索配图",
         "available": True,
         "hint": "" if (caps["image_search"]["pexels"] or caps["image_search"]["pixabay"]) else "未配 Pexels/Pixabay Key，将用 Openverse 兜底"},
        {"id": "provided", "label": "使用上传素材", "desc": "优先采用文档或附件自带图片", "available": True, "hint": ""},
        {"id": "placeholder", "label": "保留图片占位", "desc": "预留图片框以便后续手动替换", "available": True, "hint": ""},
        {"id": "none", "label": "无图纯排版", "desc": "仅用矢量形状、图表与文字", "available": True, "hint": ""},
    ]
    return {
        "canvas": canvas,
        "visualStyles": visual_styles,
        "deliveryPurposes": delivery_purposes,
        "narrativeModes": narrative_modes,
        "icons": icons,
        "imageUsage": image_usage,
        "animations": runtime.ANIMATION_OPTIONS,
        "voices": runtime.VOICE_OPTIONS,
        "models": runtime.MODEL_CATALOG,
        "capabilities": caps,
    }


def _frontmatter(runtime, spec_path):
    """极简 YAML frontmatter 解析（只取标量键值）。"""
    try:
        txt = Path(spec_path).read_text(encoding="utf-8", errors="ignore")
    except Exception:
        return {}
    if not txt.startswith("---") or txt.count("---") < 2:
        return {}
    out = {}
    for line in txt.split("---", 2)[1].splitlines():
        if ":" in line and not line.startswith((" ", "\t", "#")):
            k, v = line.split(":", 1)
            out[k.strip()] = v.strip().strip('"').strip("'")
    return out


def _dominant_color(runtime, cover):
    """没有声明的品牌色时，从封面 SVG 里取出现最多的非中性色。"""
    if not cover:
        return ""
    try:
        svg = (runtime.ROOT / cover).read_text(encoding="utf-8", errors="ignore")
    except Exception:
        return ""
    import re as _re, collections
    hexes = _re.findall(r"#[0-9A-Fa-f]{6}", svg)
    skip = {"#FFFFFF", "#000000"}
    cnt = collections.Counter(h.upper() for h in hexes if h.upper() not in skip)
    for h, _ in cnt.most_common(12):
        r, g, b = int(h[1:3], 16), int(h[3:5], 16), int(h[5:7], 16)
        if max(r, g, b) - min(r, g, b) > 25:      # 有彩度的才当主色
            return h
    return cnt.most_common(1)[0][0] if cnt else ""


def _template_indexes(runtime, sub):
    """合并内建模板库与用户提取的本地库；同名以内建为准。"""
    merged = {}
    for base, source in ((runtime.TEMPLATES / sub, "builtin"), (runtime.TEMPLATES / "local" / sub, "local")):
        idx = runtime.read_json(base / f"{sub}_index.json")
        if not isinstance(idx, dict):
            continue
        for tid, meta in idx.items():
            if isinstance(meta, dict) and tid not in merged:
                merged[tid] = (meta, source)
    return merged


def _keywords(runtime, value):
    if isinstance(value, str):
        return [word.strip().strip("\"'") for word in value.strip("[]").split(",") if word.strip()]
    return [word for word in value if isinstance(word, str)] if isinstance(value,list) else []


def _studio_template_status(runtime, root, expected_hash=None):
    """Return visibility and install verification for a Studio extraction."""
    marker = root / ".studio-published"
    if not runtime.delivery.inside(marker, runtime.TEMPLATES) or not marker.is_file():
        return False, False
    try:
        receipt = marker.read_text(encoding="utf-8")
        if not receipt:
            return expected_hash is None, False  # Existing registrations predate install verification.
        data = json.loads(receipt)
        expected = data.get("templateHash") if isinstance(data, dict) else None
        verified = (isinstance(expected, str) and (expected_hash is None or expected_hash == expected)
                    and expected == runtime.delivery.template_signature(root))
        return verified, verified
    except (OSError, ValueError):
        return False, False


def _template_permissions(runtime, acl, actor=None):
    actor = runtime._resolve_actor(actor)
    visibility = acl["visibility"] if acl else "public"
    owner = acl["owner_id"] if acl else ""
    return visibility == "public" or runtime._actor_can_access(owner, actor), {
        "visibility": visibility, "ownerId": owner, "canManage": actor.is_admin,
    }


def _template_preview_available(runtime, target, actor=None):
    if not runtime.delivery.inside(target, runtime.TEMPLATES):
        return False
    parts = target.relative_to(runtime.TEMPLATES).parts
    local = bool(parts and parts[0] == "local")
    route = parts[1:] if local else parts
    if len(route) != 4 or route[0] not in {"layouts", "decks"} or route[2] != "templates":
        return False
    kind, tid = route[:2]
    registration = runtime._template_indexes(kind).get(tid)
    if registration is None or registration[1] != ("local" if local else "builtin"):
        return False
    if runtime._is_enterprise_mode():
        acl = runtime.store.get_template_acl(tid)
        if not runtime._template_permissions(acl, actor)[0]:
            return False
    return not (local and tid.startswith("studio_")) or runtime._studio_template_status(target.parent.parent)[0]


def list_templates(runtime, actor=None):
    out = []
    try:
        acls = runtime.store.all_template_acls()
    except (OSError, sqlite3.Error):
        if runtime._is_enterprise_mode():
            raise
        acls = {}
    page_names = runtime.I18N.get("pageTypes", {})
    for kind, sub, label in [("layout", "layouts", "页面版式"),
                             ("style", "styles", "内容打法"),
                             ("deck", "decks", "成套方案"),
                             ("brand", "brands", "设计 Skill")]:
        merged = runtime._template_indexes(sub)
        copy = runtime.I18N.get(kind, {})
        # The catalog order leads with broadly useful choices, then includes any new entries.
        for tid in dict.fromkeys([*copy, *merged]):
            if tid not in merged:
                continue
            visible, permissions = runtime._template_permissions(acls.get(tid), actor)
            if not visible:
                continue
            meta, source = merged[tid]
            root = runtime.TEMPLATES / sub / tid if source == "builtin" else runtime.TEMPLATES / "local" / sub / tid
            if not root.is_dir() or not runtime.delivery.inside(root, runtime.TEMPLATES):
                continue
            verified = False
            if source == "local" and tid.startswith("studio_"):
                visible, verified = runtime._studio_template_status(root)
                if not visible:
                    continue
            spec_path = root / "templates" / "design_spec.md"
            fm = runtime._frontmatter(spec_path)
            local_title = ""
            if source == "local" and spec_path.is_file() and runtime.delivery.inside(spec_path, root):
                with spec_path.open(encoding="utf-8", errors="replace") as spec_file:
                    local_title = next((runtime._clean_title(line) for line in spec_file if line.startswith("# ")), "")
            zh = copy.get(tid, {})
            previews = []
            if kind in {"layout", "deck"} and (root / "templates").is_dir():
                for svg in sorted((root / "templates").glob("*.svg")):
                    if not svg.is_file() or not runtime.delivery.inside(svg, root):
                        continue
                    prefix, _, suffix = svg.stem.partition("_")
                    key = suffix if prefix.isdigit() and suffix else svg.stem
                    previews.append({
                        "key": key, "name": page_names.get(key, key),
                        "path": runtime.delivery._public_ref(svg, runtime.ROOT),
                    })
            cover = previews[0]["path"] if previews else None
            page_types = meta.get("page_types") or [p["key"] for p in previews]
            out.append({
                "id": tid,
                "kind": kind,
                "kindLabel": label,
                "nameZh": zh.get("name") or meta.get("title") or local_title or tid,
                "descZh": zh.get("intro") or meta.get("summary", ""),
                "useCase": zh.get("useCase") or fm.get("use_cases", ""),
                "guideZh": zh.get("guide", ""),
                "installVerified": verified or zh.get("installVerified") is True,
                "summary": meta.get("summary", ""),
                "canvas": meta.get("canvas_format") or fm.get("canvas_format", ""),
                "pages": len(previews) or meta.get("page_count") or 0,
                "pageTypes": page_types,
                "previews": previews,
                "color": fm.get("primary_color") or meta.get("primary_color") or runtime._dominant_color(cover),
                "keywords": runtime._keywords(meta.get("keywords") or fm.get("keywords", "")),
                "source": source,
                "cover": cover,
                "path": str(Path(os.path.relpath(root, runtime.PM_ROOT))),
                **permissions,
            })
    return out


def _valid_style_ids(runtime):
    cat = runtime._catalogs()
    return {"auto"} | {item["id"] for g in cat["visualStyles"] for item in g["items"]}


def _validate_templates(runtime, payload, mode, actor=None):
    raw_list = payload.get("templates")
    single = payload.get("template")
    paths = []
    if raw_list is not None:
        if not isinstance(raw_list, list) or any(not isinstance(x, str) for x in raw_list):
            raise ValueError("模板列表参数无效。")
        paths.extend(x.strip() for x in raw_list if x.strip())
    if single:
        if not isinstance(single, str):
            raise ValueError("模板参数无效。")
        if single.strip() not in paths:
            paths.insert(0, single.strip())
    paths = list(dict.fromkeys(paths))
    if not paths:
        return []
    if mode in runtime.NO_TEMPLATE_MODES:
        raise ValueError(f"「{runtime.MODE_RULES[mode][0]}」不套用模板。")
    catalog = {t["path"]: t for t in runtime.list_templates(actor=actor)}
    seen_kinds = set()
    for path in paths:
        item = catalog.get(path)
        if not item:
            if runtime._is_enterprise_mode():
                if any(t["path"] == path for t in runtime.list_templates(actor=runtime.auth.LOCAL_ACTOR)):
                    raise runtime.APIError(403, "forbidden", "无权使用该模板")
                raise runtime.APIError(404, "not_found", "所选模板不可用，请从模板广场重新选择。")
            raise ValueError("所选模板不可用，请从模板广场重新选择。")
        if item["kind"] in seen_kinds:
            raise ValueError(f"同一类别（{item['kindLabel']}）最多选择 1 套模板。")
        seen_kinds.add(item["kind"])
    return paths


def _template_destination(runtime, path):
    target = runtime.PM_ROOT / path
    return target.parent.resolve() / target.name


def _promote_template(runtime, job, record):
    target = runtime._template_destination(record["path"])
    spec = target / "templates/design_spec.md"
    index = target.parent / (target.parent.name + "_index.json")
    temporary = index.with_name(f".{index.name}.{secrets.token_hex(4)}.tmp")
    if not all(runtime.delivery.inside(path, runtime.TEMPLATES) for path in (spec, index, temporary)):
        raise ValueError("模板发布路径无效。")
    if not target.exists():
        base = runtime._staged_workspace(job) / "skills/ppt-master/templates"
        source, item = runtime.delivery.registered(base, job["templateId"])
        if (not runtime.delivery.inside(source, runtime.JOBS) or target != runtime.TEMPLATES / source.relative_to(base)
                or item != record["entry"] or runtime.delivery.digest(source / "templates/design_spec.md") != record["specHash"]):
            raise ValueError("待发布的模板与交付记录不一致。")
        if record.get("templateHash") and runtime.delivery.template_signature(source) != record["templateHash"]:
            raise ValueError("待发布模板的原型或资产与试装记录不一致。")
        if job.get("ownerId"):
            markers = (source / ".studio-published", source / ".studio-published.tmp")
            if any(path.exists() or path.is_symlink() for path in markers):
                raise ValueError("待发布模板包含服务端保留的发布标识。")
        target.parent.mkdir(parents=True, exist_ok=True)
        move_dir_atomic(source, target)
    if not spec.is_file() or runtime.delivery.digest(spec) != record["specHash"]:
        raise ValueError("已登记的模板规格与交付记录不一致。")
    if record.get("templateHash") and runtime.delivery.template_signature(target) != record["templateHash"]:
        raise ValueError("已登记模板的原型或资产与试装记录不一致。")
    items = json.loads(index.read_text(encoding="utf-8")) if index.exists() else {}
    if not isinstance(items, dict) or items.get(job["templateId"], record["entry"]) != record["entry"]:
        raise ValueError("模板索引与交付记录冲突。")
    if job["templateId"] not in items:
        items[job["templateId"]] = record["entry"]
        temporary.write_text(json.dumps(items, ensure_ascii=False, indent=2), encoding="utf-8")
        temporary.replace(index)
