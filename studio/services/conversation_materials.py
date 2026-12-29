"""Apply explicit attachment edits to a conversation's saved source list."""

import re
from pathlib import Path


def request_id(payload):
    token = payload.get("id") if isinstance(payload, dict) else None
    if not isinstance(token, str) or not re.fullmatch(r"[a-zA-Z0-9_-]{1,80}", token):
        raise ValueError("资料更新无效，请重新提交。")
    return token


def apply(runtime, previous, settings, payload, actor):
    edits = payload.get("edits")
    if not isinstance(edits, list) or not edits:
        raise ValueError("请选择要新增、替换或移除的资料。")
    original = list(dict.fromkeys(settings["sources"]))
    replacements = {}
    additions = []
    selected = set(original)
    actions = []
    for edit in edits:
        if not isinstance(edit, dict) or set(edit) != {"from", "to"}:
            raise ValueError("资料更新格式无效。")
        old, new = edit["from"], edit["to"]
        if not any(value is not None for value in (old, new)) or any(
            value is not None and (not isinstance(value, str) or not value.strip()) for value in (old, new)
        ):
            raise ValueError("请选择有效的上传资料。")
        if old is not None:
            if old not in original or old in replacements:
                raise ValueError("原资料已变化，请刷新对话后再试。")
            replacements[old] = new
        else:
            additions.append(new)
        if new is not None:
            if new in selected:
                raise ValueError("这份资料已在列表中。")
            selected.add(new)
        actions.append((old, new))
    sources = [replacements.get(path, path) for path in original] + additions
    sources = [path for path in sources if path is not None]
    names = runtime._source_names(previous["mode"], sources, urls=settings["urls"], actor=actor)
    prior_names = settings["sourceNames"]
    entries = []
    for old, new in actions:
        if old is None:
            entries.append({"action": "add", "name": names[new]})
        elif new is None:
            entries.append({"action": "remove", "name": prior_names.get(old) or Path(old).name})
        else:
            entries.append({"action": "replace", "name": names[new], "previousName": prior_names.get(old) or Path(old).name})
    return sources, entries, bool(replacements)


def since_revision(turns, revision):
    if not revision:
        return turns
    for index, turn in enumerate(turns):
        if turn["jobId"] == revision:
            return turns[index:]
    return []
