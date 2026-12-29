"""Studio's staged icon_sync entrypoint. The official CLI consumes selected files."""

from contextlib import ExitStack
from pathlib import Path
from tempfile import TemporaryDirectory
from zipfile import ZipFile

import argparse
import sys

import _studio_ppt_master_icon_sync as official


_GLOBAL_ICONS_DIR = Path(__file__).resolve().parents[1] / "templates/icons"
_TEMP = Path(__file__).resolve().parents[3] / "tmp"
_SOURCE_SYNC = official.sync_icons
_MAX_MATCHES = 30


def sync_icons(project_path, icon_names, global_dir=_GLOBAL_ICONS_DIR):
    """Materialize only requested official sources before normal icon sync."""
    selections = [official._split_name(raw) for raw in icon_names]
    libraries = {library for library, _ in selections}
    with ExitStack() as context:
        packs = {}
        for library in libraries:
            path = global_dir / f"{library}.zip"
            if path.is_file():
                packs[library] = context.enter_context(ZipFile(path))
        if not packs:
            return _SOURCE_SYNC(project_path, icon_names, global_dir)
        _TEMP.mkdir(parents=True, exist_ok=True)
        scratch = Path(context.enter_context(TemporaryDirectory(prefix="studio-icons-", dir=_TEMP)))
        for library, name in selections:
            basename = f"{name}.svg"
            packed = packs.get(library)
            if packed is None:
                unpacked = global_dir / library / basename
                if unpacked.is_file():
                    folder = scratch / library
                    folder.mkdir(exist_ok=True)
                    (folder / basename).write_bytes(unpacked.read_bytes())
                continue
            try:
                data = packed.read(basename)
            except KeyError:
                continue
            folder = scratch / library
            folder.mkdir(exist_ok=True)
            (folder / basename).write_bytes(data)
        return _SOURCE_SYNC(project_path, icon_names, scratch)


def _find(argv):
    parser = argparse.ArgumentParser(description="Find matching names in one staged PPT Master icon library.")
    parser.add_argument("--find", nargs=2, required=True, metavar=("LIBRARY", "TERM"))
    library, term = parser.parse_args(argv).find
    if library not in official._SYNC_LIBRARIES or not term.strip():
        parser.error("provide one supported icon library and a non-empty basename fragment")
    source = _GLOBAL_ICONS_DIR / f"{library}.zip"
    if not source.is_file():
        return 1
    term = term.strip().casefold()
    with ZipFile(source) as archive:
        stems = (name.removesuffix(".svg") for name in archive.namelist())
        results = [name for name in stems if term in name.casefold()]
    for name in results[:_MAX_MATCHES]:
        print(f"{library}/{name}")
    if len(results) > _MAX_MATCHES:
        print(f"{len(results)} matches. Showing the first {_MAX_MATCHES}; use a narrower fragment.", file=sys.stderr)
    return 0 if results else 1


def main(argv=None):
    args = sys.argv[1:] if argv is None else argv
    if args[:1] == ["--find"]:
        return _find(args)
    official.sync_icons = sync_icons
    try:
        code = official.main(args)
    finally:
        official.sync_icons = _SOURCE_SYNC
    if code == 1:
        print("For packed catalogs use icon_sync.py --find <library> <basename fragment>.", file=sys.stderr)
    return code


if __name__ == "__main__":
    raise SystemExit(main())
