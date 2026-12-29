#!/usr/bin/env python3
"""Reclaim terminal tasks' run/ workspaces while Studio is stopped."""

import argparse
import json
import os
import shutil
import sqlite3
import stat
import sys
from contextlib import closing, nullcontext
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "studio"))
import config


TERMINAL = {"done", "failed", "cancelled"}
RECOVERY_FIELDS = ("exportCheckpoint", "exportSource")


def read_jobs(db_path):
    with closing(sqlite3.connect(db_path.as_uri() + "?mode=ro", uri=True)) as conn:
        rows = conn.execute("SELECT id, state, data FROM jobs").fetchall()
    jobs = {}
    for job_id, state, raw in rows:
        job = json.loads(raw)
        if not isinstance(job, dict) or job.get("id") != job_id or job.get("state") != state:
            raise ValueError(f"任务状态不一致：{job_id}")
        jobs[job_id] = job
    return jobs


def storage_bytes(run):
    total = 0
    for folder, _, filenames in os.walk(run, followlinks=False, onerror=raise_walk_error):
        for name in filenames:
            metadata = (Path(folder) / name).lstat()
            if stat.S_ISREG(metadata.st_mode):
                total += metadata.st_blocks * 512
    return total


def raise_walk_error(error):
    raise error


def candidates(jobs_dir, jobs):
    protected = {job[key] for job in jobs.values() for key in RECOVERY_FIELDS if isinstance(job.get(key), str)}
    for folder in sorted(jobs_dir.iterdir()):
        run, status = folder / "run", folder / "status.json"
        job = jobs.get(folder.name)
        if (folder.is_symlink() or run.is_symlink() or status.is_symlink()
                or not run.is_dir() or not job or job["state"] not in TERMINAL or folder.name in protected
                or any(job.get(key) for key in RECOVERY_FIELDS)):
            continue
        if (any(os.path.lexists(folder / name) for name in ("export-checkpoint.json", "prepared.json"))
                or any(folder.glob("export-inputs-*"))):
            continue
        try:
            record = json.loads(status.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if (not isinstance(record, dict) or record.get("id") != folder.name
                or record.get("state") != job["state"] or any(record.get(key) for key in RECOVERY_FIELDS)):
            continue
        yield run, storage_bytes(run)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--dry-run", action="store_true", help="Preview reclaimable directories (default).")
    mode.add_argument("--apply", action="store_true", help="Remove the listed run/ directories offline.")
    args = parser.parse_args(argv)
    paths = config.resolve_paths()
    jobs_dir, db_path = paths.JOBS_DIR, paths.DB_PATH

    try:
        if jobs_dir.is_symlink() or not jobs_dir.is_dir() or not db_path.is_file():
            raise ValueError("任务目录或 SQLite 数据库不存在，无法安全清理。")
        with config.runtime_lock(jobs_dir) if args.apply else nullcontext():
            selection = list(candidates(jobs_dir, read_jobs(db_path)))
            for run, size in selection:
                if args.apply:
                    shutil.rmtree(run)
                action = "Removed" if args.apply else "Would remove"
                print(f"{action} {run.relative_to(jobs_dir)} ({size:,} bytes)")
            print(f"{len(selection)} run/ directories, {sum(size for _, size in selection):,} bytes")
    except (OSError, RuntimeError, sqlite3.Error, ValueError) as exc:
        parser.exit(1, f"{exc}\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
