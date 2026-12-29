"""Prepare reusable readable copies of uploaded documents for Studio jobs."""

import hashlib
import shutil
import tempfile
from pathlib import Path

from delivery import digest, inside
from sources import snapshots


CONVERTIBLE = {".doc", ".docx", ".pdf", ".ppt", ".pptx", ".xlsx", ".xls", ".rtf", ".html"}
TEXT_NORMALIZE = {".txt", ".csv", ".tsv", ".md"}
_MACOS_SOFFICE = Path("/Applications/LibreOffice.app/Contents/MacOS/soffice")


def _find_soffice():
    office = shutil.which("soffice") or shutil.which("libreoffice")
    if office:
        return office
    if _MACOS_SOFFICE.is_file():
        return str(_MACOS_SOFFICE)
    return None


def _normalize_text_encoding(path):
    """Ensure non-UTF8 text/CSV uploads (e.g. GB18030/UTF-16) become clean UTF-8."""
    try:
        raw = path.read_bytes()
    except OSError:
        return
    try:
        raw.decode("utf-8")
        return
    except UnicodeDecodeError:
        pass
    for encoding in ("utf-16", "gb18030", "big5", "cp1252"):
        try:
            text = raw.decode(encoding)
            path.write_text(text, encoding="utf-8")
            return
        except UnicodeDecodeError:
            continue
    path.write_text(raw.decode("utf-8", errors="replace"), encoding="utf-8")


def _canonical_md_digest(path):
    try:
        text = path.read_text(encoding="utf-8-sig", errors="replace")
    except OSError:
        return None
    normalized = text.replace("\r\n", "\n").replace("\r", "\n").strip()
    return hashlib.sha256(normalized.encode("utf-8")).hexdigest()


class SourceReadError(ValueError):
    pass


def prepare(job, work, scripts, cache, python, run_tool):
    """Reuse a successful conversion for an unchanged upload and converter."""
    originals = [work / name for name in dict.fromkeys(job["sources"])]
    converter = scripts / "source_to_md.py"
    converter_version = None
    readable = {}
    imports = []
    used_stems = set()
    for original in originals:
        relative = str(original.relative_to(work))
        label = (job.get("sourceNames") or {}).get(relative, original.name)
        source = original
        counter = 2
        while source.stem.casefold() in used_stems:
            source = original.with_name(f"{original.stem}_{counter}{original.suffix}")
            counter += 1
        used_stems.add(source.stem.casefold())
        try:
            if source != original:
                shutil.copy2(original, source)
            if source.suffix.lower() in TEXT_NORMALIZE:
                _normalize_text_encoding(source)
            imports.append(source)
            if source.suffix.lower() not in CONVERTIBLE:
                continue
            if converter_version is None:
                components = [converter, *sorted((scripts / "source_to_md").glob("*.py"))]
                converter_version = "".join(digest(path) for path in components)
                if cache.is_symlink():
                    raise ValueError("转换缓存目录不能是链接。")
                cache.mkdir(mode=0o700, parents=True, exist_ok=True)
            target = source.with_suffix(".md")
            key = f"{relative}\0{target.name}\0{digest(source)}\0{converter_version}"
            slot = cache / hashlib.sha256(key.encode()).hexdigest()
            copied_from_cache = False
            if snapshots.usable(slot, target.name):
                try:
                    shutil.copytree(slot, source.parent, dirs_exist_ok=True)
                    copied_from_cache = True
                except (OSError, shutil.Error):
                    copied_from_cache = False
            if not copied_from_cache:
                scratch_root = work / "tmp"
                scratch_root.mkdir(exist_ok=True)
                with tempfile.TemporaryDirectory(prefix=".convert-", dir=scratch_root) as temp:
                    scratch = Path(temp)
                    prepared = scratch / "prepared"
                    prepared.mkdir()
                    output = prepared / target.name
                    input_file = source
                    suffix = source.suffix.lower()
                    if suffix in {".xls", ".ppt"}:
                        office = _find_soffice()
                        target_ext = "xlsx" if suffix == ".xls" else "pptx"
                        kind_label = "Excel" if suffix == ".xls" else "PowerPoint"
                        if not office:
                            raise SourceReadError(f"当前服务无法读取旧版 {kind_label}「{label}」。请另存为 .{target_ext} 后上传。")
                        profile = (scratch / "office").as_uri()
                        run_tool([office, f"-env:UserInstallation={profile}", "--headless", "--convert-to",
                                  target_ext, "--outdir", str(scratch), str(source)])
                        input_file = scratch / f"{source.stem}.{target_ext}"
                        if not input_file.is_file():
                            raise ValueError(f"没有生成可读的 {kind_label} 文件")
                    run_tool([str(python), str(converter), str(input_file), "-o", str(output)])
                    snapshot = snapshots.publish(prepared, slot, target.name)
                    shutil.copytree(snapshot, source.parent, dirs_exist_ok=True)
        except (InterruptedError, SourceReadError):
            raise
        except (OSError, ValueError, shutil.Error) as exc:
            detail = ""
            raw_out = getattr(exc, "output", "")
            if isinstance(raw_out, str) and raw_out.strip():
                last = [ln.strip() for ln in raw_out.splitlines() if ln.strip()][-1][:140]
                detail = f"（{last}）"
            raise SourceReadError(f"无法读取上传的「{label}」。请确认能打开该文件，或重新上传可读版本。{detail}") from exc
        readable[relative] = str(target.relative_to(work))
        imports.append(target)
    return readable, imports


def verify_archive(project, expected):
    """Require every submitted original in the published project's source directory."""
    sources = project / "sources"
    archived_paths = ([path for path in sources.iterdir()
                       if path.is_file() and inside(path, sources)] if sources.is_dir() else [])
    archived = {digest(path) for path in archived_paths}
    archived_md_canonical = None
    missing = []
    for name, checksum in expected:
        if checksum in archived:
            continue
        if isinstance(name, str) and name.lower().endswith(".md"):
            if archived_md_canonical is None:
                archived_md_canonical = {
                    _canonical_md_digest(p) for p in archived_paths if p.suffix.lower() == ".md"
                }
            # Allow canonical dedup when project_manager skipped an equivalent Markdown copy.
            if any(p.name == Path(name).name for p in archived_paths):
                continue
        missing.append(name)
    if missing:
        raise SourceReadError("以下提交资料未进入本次作品的来源目录：" + "、".join(missing))
