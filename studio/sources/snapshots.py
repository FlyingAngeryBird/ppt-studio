"""Validate task output and publish reusable conversions from Studio's host process."""

import shutil
import stat
import tempfile
from pathlib import Path


def usable(folder, primary):
    try:
        if not stat.S_ISDIR(folder.lstat().st_mode):
            return False
        primary_path = folder / primary
        output = primary_path.lstat()
        if not stat.S_ISREG(output.st_mode) or not output.st_size:
            return False
        if not primary_path.read_text(encoding="utf-8", errors="replace").strip():
            return False
        for path in folder.rglob("*"):
            mode = path.lstat().st_mode
            if not (stat.S_ISDIR(mode) or stat.S_ISREG(mode)):
                return False
        return True
    except OSError:
        return False


def publish(prepared, slot, primary):
    """Install a complete snapshot atomically, preferring an earlier successful publisher."""
    if not usable(prepared, primary):
        raise ValueError("转换文件缺失、为空或含有不支持的链接。")
    if usable(slot, primary):
        return slot
    if slot.is_symlink():
        return prepared
    if slot.exists() and not usable(slot, primary):
        stale = slot.with_name(f".stale-{slot.name}")
        try:
            if stale.exists():
                shutil.rmtree(stale, ignore_errors=True)
            slot.rename(stale)
            shutil.rmtree(stale, ignore_errors=True)
        except OSError:
            pass
    with tempfile.TemporaryDirectory(prefix=".publish-", dir=slot.parent) as temp:
        staged = Path(temp) / "snapshot"
        shutil.copytree(prepared, staged)
        try:
            staged.rename(slot)
        except OSError:
            if usable(slot, primary):
                return slot
            if slot.exists() or slot.is_symlink():
                return prepared
            raise
    return prepared
