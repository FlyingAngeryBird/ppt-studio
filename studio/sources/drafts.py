"""Keep completed authoring pages available for an explicit retry."""

import hashlib
import json
import re
import shutil
import tempfile
from pathlib import Path

import delivery


DRAFT_NAME = "retry-draft"
_JOB_ID = re.compile(r"job_\d{8}_\d{6}_[a-f0-9]{4}")
_TRANSIENT = {"exports", "backup", "live_preview", ".preview", ".review", ".studio.json", ".studio-delivery"}


def fingerprint(job, work, imports, templates):
    settings = {key: job.get(key) for key in (
        "mode", "profile", "agentPhase", "targetPages", "ratio", "prompt", "goal", "approved",
        "options", "urls", "templates", "sourceNames",
    )}
    if job["mode"] == "beautify":
        settings.pop("targetPages")  # Derived from the original deck during preparation.
    settings["materials"] = [(str(path.relative_to(work)), delivery.digest(path)) for path in dict.fromkeys(
        [*(work / name for name in job["sources"]), *imports])]
    settings["templateSignatures"] = [delivery.template_signature(path) for path in templates]
    return hashlib.sha256(json.dumps(settings, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


def _pages(project):
    pages = {}
    for page in sorted((project / "svg_output").glob("*.svg")):
        if not delivery.inside(page, project) or not page.is_file() or not delivery.is_svg_page(page):
            continue
        try:
            pages[page.name] = delivery.digest(page)
        except OSError:
            continue
    return pages


def _copy(project, destination, pages):
    def ignored(folder, names):
        parent = Path(folder)
        skip = {name for name in names if (parent / name).is_symlink()}
        if parent == project:
            skip.update(_TRANSIENT)
        if parent == project / "svg_output":
            skip.update(name for name in names if name not in pages)
        return skip

    shutil.copytree(project, destination, ignore=ignored)


def save(project, folder, fingerprint_value):
    destination = folder / DRAFT_NAME
    try:
        if not project or destination.exists() or not (pages := _pages(project)):
            return 0
        with tempfile.TemporaryDirectory(prefix=".draft-", dir=folder) as scratch:
            bundle = Path(scratch) / "bundle"
            bundle.mkdir()
            _copy(project, bundle / "project", pages)
            if _pages(bundle / "project") != pages:
                return 0
            (bundle / "receipt.json").write_text(json.dumps({
                "fingerprint": fingerprint_value, "pages": pages,
            }), encoding="utf-8")
            bundle.rename(destination)
    except (OSError, RuntimeError, shutil.Error):
        return 0
    return len(pages)


def _verified_draft(folder, fingerprint_value=None):
    bundle = folder / DRAFT_NAME
    project = bundle / "project"
    receipt_path = bundle / "receipt.json"
    if not all(delivery.inside(path, folder) for path in (project, receipt_path)):
        return None
    receipt = json.loads(receipt_path.read_text(encoding="utf-8"))
    if not isinstance(receipt, dict) or not isinstance(receipt.get("fingerprint"), str):
        return None
    if fingerprint_value is not None and receipt["fingerprint"] != fingerprint_value:
        return None
    pages = _pages(project)
    if pages and pages == receipt.get("pages"):
        return project, pages
    return None


def saved_pages(jobs, jid):
    folder = jobs / jid
    try:
        if delivery.inside(folder, jobs) and (saved := _verified_draft(folder)):
            return len(saved[1])
    except (OSError, ValueError, RuntimeError):
        pass
    return 0


def restore(jobs, retry_of, destination, fingerprint_value):
    if not isinstance(retry_of, str) or not _JOB_ID.fullmatch(retry_of):
        return 0
    folder = jobs / retry_of
    try:
        if not delivery.inside(folder, jobs) or not (saved := _verified_draft(folder, fingerprint_value)):
            return 0
        project, pages = saved
        destination.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(prefix=".draft-", dir=destination.parent) as scratch:
            copy = Path(scratch) / "project"
            _copy(project, copy, pages)
            if _pages(copy) != pages:
                return 0
            copy.rename(destination)
    except (OSError, ValueError, RuntimeError, shutil.Error):
        return 0
    return len(pages)
