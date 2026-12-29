"""Draw one private, read-only before/after pair from an already checked draft."""

import base64
import logging
from xml.etree import ElementTree as ET

from design_system import blueprint
from engine_core import universal

_MAX_DRAWING = 256 * 1024


def _pages(deck, usage):
    agenda = universal._cover_agenda(deck)
    reserve = bool({"provided", "ai", "web"}.intersection(usage or ()))
    for source in blueprint.pages_of(deck):
        page = universal._render_fields(universal._visual_fields(source), agenda, deck)
        image = page.pop("image", None)
        placeholder = page["layout"] in ("visual", "cover-image") and (bool(image) or reserve)
        yield page, placeholder


def _draw(deck, item, pm_root):
    page, reserve = item
    svg = universal.compile_slide(page, deck["theme"], page["page"], pm_root, pm_root=pm_root,
                                  visual_style=deck.get("visualStyle"), reserve_image=reserve)
    if len(svg) > _MAX_DRAWING:
        raise ValueError("Preview exceeds size budget")
    # Only use compiler output. Neither supplied SVG nor a path to any original asset
    # is a preview input. Native metadata is unnecessary in the browser comparison.
    root = ET.fromstring(svg)
    for parent in root.iter():
        if (parent.tag.rpartition("}")[2] in {"image", "script", "foreignObject", "a"}
                or any(k.rpartition("}")[2].lower().startswith(("on", "href")) for k in parent.attrib)):
            raise ValueError("Unexpected active content")
        for node in parent.findall("{*}metadata"):
            parent.remove(node)
    return base64.b64encode(ET.tostring(root, encoding="utf-8")).decode("ascii")


def comparison(original, checked, pm_root, requested, *, before_usage=(), after_usage=()):
    """No changes to the queue, approval receipt, image inputs or published files."""
    if type(requested) is not int or requested < 0:
        raise ValueError("请选择有效的预览页。")
    old, new = list(_pages(original, before_usage)), list(_pages(checked, after_usage))
    theme_change = any(original.get(k) != checked.get(k) for k in ("theme", "visualStyle"))
    changed = [i for i, pair in enumerate(zip(old, new, strict=True), 1) if pair[0] != pair[1]]
    pages = list(range(1, 1 + len(new))) if theme_change else changed
    if requested and requested not in pages:
        raise ValueError("该页没有版面修改。")
    if not pages:
        return {"pages": []}
    n = requested or (changed or pages)[0]
    before, after = old[n - 1], new[n - 1]
    result = {"page": n, "pages": pages, "reserved": before[1] or after[1]}
    try:
        result.update(before=_draw(original, before, pm_root), after=_draw(checked, after, pm_root))
    except (ValueError, OSError, ET.ParseError, LookupError, TypeError, ArithmeticError, RuntimeError) as exc:
        # An optional comparison must not strand an otherwise valid confirmation.
        logging.warning("Draft drawing unavailable on page %s (%s)", n, type(exc).__name__)
        result["unavailable"] = True
    return result
