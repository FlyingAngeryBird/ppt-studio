"""Keep the inputs of a completed authoring run until its PPTX is published."""
import json
import os
import shutil
import stat
import tempfile
import time
import uuid
from pathlib import Path

import delivery


RECEIPT = "export-checkpoint.json"


def read(folder):
    path = folder / RECEIPT
    if not delivery.inside(path, folder) or not path.is_file():
        return None
    try:
        receipt = json.loads(path.read_text(encoding="utf-8"))
        generation = uuid.UUID(receipt["generation"]).hex
        if (generation != receipt["generation"] or type(receipt["pages"]) is not int or receipt["pages"] < 1
                or type(receipt["packagedInputs"]) is not bool or not isinstance(receipt["files"], dict)
                or not isinstance(receipt["screenshots"], list) or not isinstance(receipt["sources"], list)):
            return None
        directory = folder / ("export-inputs-" + generation)
        if delivery.inside(directory, folder) and directory.is_dir():
            return receipt
    except (KeyError, TypeError, ValueError, OSError, AttributeError):
        pass
    return None


def clear(folder):
    receipt = read(folder)
    (folder / RECEIPT).unlink(missing_ok=True)
    if receipt:
        shutil.rmtree(folder / ("export-inputs-" + receipt["generation"]), ignore_errors=True)
    try:
        for orphan in folder.glob("export-inputs-*"):
            if orphan.is_dir() and not orphan.is_symlink() and delivery.inside(orphan, folder):
                shutil.rmtree(orphan, ignore_errors=True)
    except OSError:
        pass


def save(folder, project, *, packaged_inputs, screenshots, sources, original_inventory):
    """Publish an immutable copy before the next fallible stage starts."""
    previous = read(folder)
    excluded = {"exports", "live_preview", "backup", ".studio-delivery", ".studio.json"}
    if not packaged_inputs:
        excluded.update(("audio", "svg_final"))

    def ignored(parent, names):
        parent = Path(parent)
        return [name for name in names if (parent / name).is_symlink()
                or (parent == project / ".review" and name == "backup")
                or (parent == project and name in excluded)]

    generation = uuid.uuid4().hex
    destination = folder / ("export-inputs-" + generation)
    with tempfile.TemporaryDirectory(dir=folder, prefix=".saving-export-") as scratch:
        bundle = Path(scratch) / "inputs"
        shutil.copytree(project, bundle, ignore=ignored)
        files = {p.relative_to(bundle).as_posix(): delivery.digest(p)
                 for p in bundle.rglob("*") if p.is_file()}
        pages = len(list((bundle / "svg_output").glob("*.svg")))
        if pages < 1:
            raise ValueError("导出检查点不包含有效幻灯片。")
        receipt = {"generation": generation, "pages": pages,
                   "packagedInputs": packaged_inputs, "files": files, "screenshots": screenshots,
                   "sources": sources, "originalInventory": original_inventory}
        tmp = Path(scratch) / RECEIPT
        tmp.write_text(json.dumps(receipt, ensure_ascii=False), encoding="utf-8")
        bundle.rename(destination)
        try:
            tmp.replace(folder / RECEIPT)
        except OSError:
            shutil.rmtree(destination, ignore_errors=True)
            raise
    if previous:
        shutil.rmtree(folder / ("export-inputs-" + previous["generation"]), ignore_errors=True)
    return receipt


def restore(folder, destination):
    receipt = read(folder)
    if not receipt:
        raise ValueError("已保存的导出草稿不存在。")
    project = folder / ("export-inputs-" + receipt["generation"])
    destination.mkdir(parents=True, exist_ok=False)
    max_source_ns = 0
    for name, digest in receipt["files"].items():
        source, target = project / name, destination / name
        if not delivery.inside(source, project) or not delivery.inside(target, destination):
            raise ValueError("导出草稿包含无效的文件路径。")
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(source, target)
        try:
            mode = target.lstat().st_mode
            if stat.S_ISREG(mode) and not (mode & 0o200):
                os.chmod(target, mode | 0o200)
            info = target.stat()
            max_source_ns = max(max_source_ns, info.st_mtime_ns, info.st_ctime_ns)
        except OSError:
            pass
        if delivery.digest(target) != digest:
            raise ValueError(f"已保存的文件校验失败：{name}")
    # Copying changes inode ctimes. Revalidate the exact reviewed bytes before
    # marking their verified screenshots current in the new working directory.
    fresh_ns = max(time.time_ns(), max_source_ns + 1_000_000)
    for name in receipt["screenshots"]:
        if name not in receipt["files"] or not delivery.inside(destination / name, destination / ".preview"):
            raise ValueError("导出草稿的巡检凭据无效。")
        os.utime(destination / name, ns=(fresh_ns, fresh_ns))
    return receipt
