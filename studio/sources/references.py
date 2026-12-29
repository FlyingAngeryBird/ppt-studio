"""Validate and stage verbatim PPT Master reads within the tool response limits."""

from functools import lru_cache
import hashlib
import json
from pathlib import Path

from sources import authority


# Harness's native read tool caps each result at 50 KiB and 2,000 lines.
MAX_PACKET_BYTES = 49 * 1024
MAX_PACKET_LINES = 1_900
MAX_SOURCE_LINE = 1_900
MAX_INLINE_ENTRY_BYTES = 96 * 1024
LOCK_PATH = Path(__file__).with_name("ppt_master_authorities.json")
TABLE_PATTERNS = Path(".studio-inputs/table_patterns.md")
STANDARD_AUTHORING_GUIDE = Path(".studio-inputs/standard-authoring.md")


@lru_cache(maxsize=1)
def _catalog():
    return json.loads(LOCK_PATH.read_text(encoding="utf-8"))


def _load(skill, filename, catalog):
    path = skill / filename
    if filename not in catalog or not path.is_file() or path.resolve() != skill.resolve() / filename:
        raise ValueError(f"PPT Master 权威规范缺失或归属无效：{filename}")
    content = path.read_bytes()
    expected = catalog[filename]
    if hashlib.sha256(content).hexdigest() != expected:
        normalized = content.replace(b"\r\n", b"\n").replace(b"\r", b"\n")
        if hashlib.sha256(normalized).hexdigest() != expected:
            raise ValueError(f"PPT Master 权威规范完整性校验失败：{filename}")
        content = normalized
    return content.decode("utf-8")


def _segments(line):
    start = units = 0
    for index, char in enumerate(line):
        char_units = 2 if ord(char) > 0xffff else 1
        if units + char_units > MAX_SOURCE_LINE:
            yield start, index, line[start:index]
            start, units = index, 0
        units += char_units
    yield start, len(line), line[start:]


def _sections(content):
    """Yield contiguous source sections with no omitted or changed characters."""
    lines = content.splitlines(keepends=True)
    part, size, first = [], 0, 1
    for index, line in enumerate(lines, 1):
        encoded = line.encode("utf-8")
        long = len(line.encode("utf-16-le")) // 2 > MAX_SOURCE_LINE
        if part and (long or size + len(encoded) > MAX_PACKET_BYTES - 512 or len(part) >= MAX_PACKET_LINES - 6):
            yield f"lines {first}-{index - 1}", b"".join(part)
            part, size = [], 0
        if long:
            for start, end, segment in _segments(line):
                yield f"line {index}, characters {start + 1}-{end}", segment.encode("utf-8")
            continue
        if not part:
            first = index
        part.append(encoded)
        size += len(encoded)
    if part:
        yield f"lines {first}-{len(lines)}", b"".join(part)


def _write_batch(work, folder, batch, inputs):
    slots, packet, count = [], bytearray(), 0

    def flush():
        nonlocal count
        if packet:
            path = folder / f"{batch.name}-{len(slots) + 1:02}.md"
            path.write_bytes(packet)
            slots.append(f"`{path.relative_to(work)}`")
            packet.clear()
            count = 0

    for name, content in inputs:
        for location, part in _sections(content):
            header = f"\n\n---\nSource: skills/ppt-master/{name}, {location}\n\n".encode("utf-8")
            section = header + part
            lines = section.count(b"\n") + 1
            if len(packet) + len(section) > MAX_PACKET_BYTES or count + lines > MAX_PACKET_LINES:
                flush()
            packet.extend(section)
            count += lines
    flush()
    return slots


def prepare(job, skill: Path, work: Path, *, research=False, template_kinds=(), existing_motion=False,
            inline_entry=False) -> str:
    """Fail closed on a missing authority, then list fulltext packets in stage order."""
    catalog = _catalog()
    batches = authority.select(
        job, catalog, research=research, template_kinds=template_kinds, existing_motion=existing_motion,
    )
    if not batches:
        return ""
    loaded = {}
    inputs = {}
    for batch in batches:
        documents = []
        for name in batch.documents:
            if name not in loaded:
                loaded[name] = _load(skill, name, catalog)
                documents.append((name, loaded[name]))
            elif batch.name.startswith("extract-"):
                # Layout/Deck packets are mutually exclusive; each must be self-contained.
                documents.append((name, loaded[name]))
        if documents:
            inputs[batch] = documents

    folder = work / "tmp" / "reference-batches"
    folder.mkdir(parents=True, exist_ok=True)
    instructions, opening = [], []
    for batch, documents in inputs.items():
        slots = _write_batch(work, folder, batch, documents)
        if inline_entry and batch.name == "entry" and sum(len(body.encode("utf-8")) for _, body in documents) <= MAX_INLINE_ENTRY_BYTES:
            instructions.append(f"- {batch.when}，完整阅读下方已附的入口原文。该批次已在当前消息中，无需从文件再次读取。")
            opening.extend(f"\n\n---\nSource: skills/ppt-master/{name}\n\n{body}" for name, body in documents)
        else:
            instructions.append(f"- {batch.when}，在同一次工具批次读取全部文件 " + "、".join(slots))
    if authority.DESIGN_SPEC in loaded and authority.SPEC_LOCK in loaded:
        guide = work / STANDARD_AUTHORING_GUIDE
        guide.parent.mkdir(parents=True, exist_ok=True)
        guide.write_bytes(Path(__file__).with_name("standard_authoring.md").read_bytes())
    if "references/executor-table.md" in loaded:
        guide = work / TABLE_PATTERNS
        guide.parent.mkdir(parents=True, exist_ok=True)
        guide.write_bytes(Path(__file__).with_name("table_patterns.md").read_bytes())
        instructions.append(f"- 涉及专业表格的选型时，同时读取 Studio 的业务结构示例 `{TABLE_PATTERNS.as_posix()}`。")
    return (
        "以下是本轮路径的必读权威原文。到对应步骤时按编号打开所列全部文件，连续的片段按标注的行号与字符位置衔接。"
        "已读批次替代相同文件的单独全文读取。保持适用的工作流门禁与先后顺序。"
        "由实际页内容或已选方案才能决定的参考，从原工作流按对应触发条件读取。\n"
        + "\n".join(instructions)
        + ("\n\n=== 已校验的入口原文 ===" + "".join(opening) + "\n=== 入口原文结束 ===" if opening else "")
    )
