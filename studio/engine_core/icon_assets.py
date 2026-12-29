"""Pack the verified public PPT Master icon libraries for isolated jobs."""

from functools import lru_cache
from hashlib import sha256
from io import BytesIO
from pathlib import Path
from threading import Lock
from zipfile import ZIP_DEFLATED, ZipFile

import os
import shutil
import stat


STYLISTIC_LIBRARIES = ("chunk-filled", "phosphor-duotone", "tabler-filled", "tabler-outline")
# SHA-256 over sorted (UTF-8 SVG filename, NUL, raw file SHA-256) records.
SOURCE_DIGESTS = {
    "chunk-filled": "c7811ebd014e860610812924aa48129242062668521f681b1c6e26bc4f3b3c9c",
    "phosphor-duotone": "5aa38dd254d5072fca04edd2190aef3bf7b78700cd23fe510213339d40298673",
    "simple-icons": "d9464c51f00d530c9d8b4e123537826e319ad806e176e7df7b254cb76ebf2886",
    "tabler-filled": "4740e7317ca215fc06c0f59b827b7a43557bb293cd7f2cd6cc5adc5c6401dba9",
    "tabler-outline": "e67b90c6e05a3aeb891a08dda5314c641636387ef1e39228e8e6dbe5aca60059",
}
_ADAPTER = Path(__file__).with_name("icon_sync_adapter.py")
_CACHE_LOCK = Lock()
GUIDE = (
    "公共图标库在本任务内按原库压缩，项目内图标目录及标识不变。"
    "已知完整图标名时照常调用 `python3 skills/ppt-master/scripts/icon_sync.py <项目目录> <库/名称> …`。"
    "若名称不确定，把原规范中的目录搜索换成 "
    "`python3 skills/ppt-master/scripts/icon_sync.py --find <库> <短关键词>`，"
    "只对选定库做窄搜索。搜索显示的条目需要用同步命令复制到项目后才能使用。"
)


_OS_JUNK_FILES = frozenset({".DS_Store", "Thumbs.db", "desktop.ini"})


def _is_os_junk(name):
    return name in _OS_JUNK_FILES or name.startswith("._")


@lru_cache(maxsize=len(SOURCE_DIGESTS))
def _verified_pack(source: Path, digest: str) -> bytes:
    if source.is_symlink() or source.resolve() != source.parent.resolve() / source.name:
        raise ValueError(f"PPT Master 图标库路径无效：{source.name}")
    directory = os.open(source, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    archive_bytes = BytesIO()
    fingerprint = sha256()
    try:
        names = sorted(name for name in os.listdir(directory) if not _is_os_junk(name))
        with ZipFile(archive_bytes, "w", compression=ZIP_DEFLATED, compresslevel=1) as archive:
            for name in names:
                if not name.endswith(".svg"):
                    raise ValueError(f"PPT Master 图标库包含非 SVG 资源：{source.name}")
                descriptor = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=directory)
                with os.fdopen(descriptor, "rb") as asset:
                    if not stat.S_ISREG(os.fstat(asset.fileno()).st_mode):
                        raise ValueError(f"PPT Master 图标库包含非普通文件：{source.name}")
                    content = asset.read()
                fingerprint.update(name.encode("utf-8") + b"\0" + sha256(content).digest())
                archive.writestr(name, content)
    finally:
        os.close(directory)
    if fingerprint.hexdigest() != digest:
        raise ValueError(f"PPT Master 图标库完整性校验失败：{source.name}")
    return archive_bytes.getvalue()


def stage(source: Path, target: Path, style):
    """Expose immutable task-local snapshots of the selected public libraries."""
    target.mkdir(parents=True, exist_ok=True)
    libraries = (style,) if style in STYLISTIC_LIBRARIES else STYLISTIC_LIBRARIES
    for library in (*libraries, "simple-icons"):
        with _CACHE_LOCK:
            archive = _verified_pack(source / library, SOURCE_DIGESTS[library])
        (target / f"{library}.zip").write_bytes(archive)
    script = target.parent.parent / "scripts/icon_sync.py"
    backup = script.with_name("_studio_ppt_master_icon_sync.py")
    if not backup.exists():
        script.rename(backup)
    shutil.copy2(_ADAPTER, script)
