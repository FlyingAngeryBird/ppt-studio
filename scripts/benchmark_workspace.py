"""Measure isolated workspace preparation for the six Studio creation modes.

Run this script with the Studio Python environment, passing a project checkout.
Results are JSON Lines. Each job uses a new temporary directory and no provider.
"""

import argparse
import json
from pathlib import Path
import sys
import tempfile
import time


CASES = (
    ("dialog-goal", "dialog", "goal"),
    ("dialog-design", "dialog", "design"),
    ("dialog-produce", "dialog", "produce"),
    ("dialog-quick", "dialog", None),
    ("doc-quick", "doc", None),
    ("image", "image", None),
    ("beautify", "beautify", None),
    ("edit", "edit", None),
    ("extract", "extract", None),
)


def payload(directory):
    files = 0
    size = 0
    for entry in directory.rglob("*"):
        if entry.is_file():
            files += 1
            size += entry.stat().st_size
    return {"files": files, "bytes": size}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("checkout", type=Path, help="PPT Studio checkout with its tracked asset library")
    args = parser.parse_args()
    studio = args.checkout.resolve() / "studio"
    if not (studio / "engine_core/workspace.py").is_file():
        parser.error("checkout does not contain PPT Studio")
    sys.path.insert(0, str(studio))
    import engine
    from engine_core import workspace

    for name, mode, phase in CASES:
        with tempfile.TemporaryDirectory(prefix="studio-workspace-benchmark-") as folder:
            engine.JOBS_DIR = Path(folder).resolve()
            job = {
                "id": "sample",
                "prompt": "汇报本周进展",
                "sources": [],
                "mode": mode,
                "profile": "standard" if phase else "quick",
                "workspace": None if phase in {"goal", "design"} or mode == "extract" else "benchmark",
                "options": {"speakerNotes": True, "visualReview": True,
                            "narrationAudio": False, "animations": "none"},
            }
            if phase:
                job["agentPhase"] = phase
            if mode == "extract":
                job["templateId"] = "studio_benchmark_sample"
            started = time.monotonic()
            layout = workspace.prepare_workspace(engine, job, phase=phase, redo=None,
                                                 export_source=None, postprocess=None)
            elapsed = time.monotonic() - started
            print(json.dumps({"route": name, "prepareSeconds": round(elapsed, 4),
                              "workspace": payload(layout.path),
                              "templates": payload(layout.skill / "templates")}), flush=True)


if __name__ == "__main__":
    main()
