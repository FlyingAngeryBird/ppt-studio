"""Standalone worker copied into the isolated task for a batch of supplied links."""

import json
import os
import subprocess
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path


def _snapshot_exists(folder, stem):
    path = folder / (stem + ".md")
    return path.is_file() and path.stat().st_size > 0


_CAPTURE_TIMEOUT = 60


def _capture(source, converter):
    url, folder, stem = source["url"], Path(source["folder"]), source["stem"]
    if _snapshot_exists(folder, stem):
        return True
    try:
        with tempfile.TemporaryDirectory(prefix=".web-", dir=folder.parent) as temp:
            pending = Path(temp) / "snapshot"
            pending.mkdir()
            output = pending / (stem + ".md")
            env = {key: os.environ[key] for key in (
                "PATH", "HOME", "LANG", "LC_ALL", "TMPDIR", "SYSTEMROOT",
                "SSL_CERT_FILE", "SSL_CERT_DIR", "REQUESTS_CA_BUNDLE", "CURL_CA_BUNDLE",
                "http_proxy", "https_proxy", "no_proxy", "HTTP_PROXY", "HTTPS_PROXY", "NO_PROXY",
            ) if key in os.environ}
            env["PPT_MASTER_FALLBACK_PUBLIC_DNS"] = "1"
            if os.environ.get("STUDIO_TASK_HTTP_PROXY") == "1":
                names = ("STUDIO_TASK_HTTP_PROXY", "http_proxy", "https_proxy", "no_proxy", "NODE_USE_ENV_PROXY")
                env.update({name: os.environ[name] for name in names if name in os.environ})
            attempts = ([["--no-images"]] if source.get("noImages") else [[], ["--no-images"]])
            succeeded = False
            for flags in attempts:
                try:
                    result = subprocess.run(
                        [sys.executable, str(converter), url, "-o", str(output), *flags],
                        env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                        timeout=_CAPTURE_TIMEOUT, check=False,
                    )
                    if result.returncode == 0 and _snapshot_exists(pending, stem):
                        succeeded = True
                        break
                except subprocess.TimeoutExpired:
                    continue
            if not succeeded:
                return False
            try:
                pending.rename(folder)
            except OSError:
                if not _snapshot_exists(folder, stem):
                    raise
    except OSError:
        return False
    return True


def capture_batch(converter, instructions, receipt):
    sources = json.loads(instructions.read_text(encoding="utf-8"))
    with ThreadPoolExecutor(max_workers=4) as pool:
        ok = list(pool.map(lambda source: _capture(source, converter), sources))
    receipt.write_text(json.dumps(ok), encoding="utf-8")


def main():
    capture_batch(*map(Path, sys.argv[1:]))


if __name__ == "__main__":
    main()
