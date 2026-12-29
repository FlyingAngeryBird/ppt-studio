"""Adapt only task-local PPT Master narration WebSockets to the managed bridge."""

import importlib
import os
import shutil
import sys
from pathlib import Path
from urllib.parse import urlsplit


UPSTREAM = "_studio_upstream_notes_to_audio"


def stage(scripts):
    """Keep the stock CLI and backend code verbatim inside the staged skill."""
    official = scripts / "notes_to_audio.py"
    backup = scripts / f"{UPSTREAM}.py"
    if sys.platform == "darwin" and official.is_file():
        if not backup.exists():
            official.rename(backup)
        shutil.copyfile(__file__, official)


def _managed_proxy(environ):
    if environ.get("STUDIO_TASK_HTTP_PROXY") != "1":
        return None
    proxy = environ.get("https_proxy") or environ.get("HTTPS_PROXY") or ""
    parsed = urlsplit(proxy)
    if (parsed.scheme != "http" or parsed.hostname not in {"127.0.0.1", "::1"} or not parsed.port
            or parsed.username is not None or parsed.password is not None or parsed.path or parsed.query or parsed.fragment):
        raise ValueError("The Studio task's managed narration proxy is invalid.")
    return proxy


def _upstream():
    return importlib.import_module(UPSTREAM)


def main():
    official_main = _upstream().main
    proxy = _managed_proxy(os.environ)
    if not proxy:
        return official_main()
    try:
        import aiohttp
    except ModuleNotFoundError as exc:
        if exc.name != "aiohttp":
            raise
        return official_main()

    connect = aiohttp.ClientSession.ws_connect

    def connect_through_bridge(session, url, **kwargs):
        # OpenAI leaves proxy unset and Edge explicitly passes None.
        # Supply the broker at the request boundary for either backend.
        kwargs["proxy"] = proxy
        return connect(session, url, **kwargs)

    aiohttp.ClientSession.ws_connect = connect_through_bridge
    try:
        return official_main()
    finally:
        aiohttp.ClientSession.ws_connect = connect


if __name__ == "__main__":
    raise SystemExit(main())
elif Path(__file__).name == "notes_to_audio.py":
    sys.modules[__name__] = _upstream()
