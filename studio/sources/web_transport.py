"""Use Studio's managed network transport for a staged PPT Master converter."""

import importlib
import os
import runpy
import shutil
import sys
from pathlib import Path
from types import SimpleNamespace
from urllib.parse import urlsplit


UPSTREAM_NAME = "_studio_upstream_web_to_md.py"


def stage(scripts):
    official = scripts / "source_to_md/web_to_md.py"
    backup = official.with_name(UPSTREAM_NAME)
    if sys.platform == "darwin" and official.is_file():
        if not backup.exists():
            official.rename(backup)
        shutil.copyfile(__file__, official)


def main(backend, args):
    sys.path.insert(0, str(backend.parent))
    if os.environ.get("STUDIO_TASK_HTTP_PROXY") != "1":
        runpy.run_path(str(backend), run_name="__main__")
        return 0

    converter = importlib.import_module(backend.stem)
    proxies = {scheme: os.environ[f"{scheme}_proxy"] for scheme in ("http", "https")}

    def validate_url(url):
        # The converter retains URL syntax and redirect handling. The task
        # bridge checks and pins each connection, including redirected images.
        return converter._prepare_url(url), []

    converter._validate_public_url = validate_url
    if converter.curl_requests is not None:
        curl_get = converter.curl_requests.get

        def proxy_get(url, *, curl_options, **options):
            curl_options.pop(converter.CurlOpt.PROXY, None)
            curl_options.pop(converter.CurlOpt.RESOLVE, None)
            return curl_get(url, proxy=proxies[urlsplit(url).scheme], curl_options=curl_options, **options)

        converter.curl_requests = SimpleNamespace(get=proxy_get)
    else:
        def proxy_get(url, *, headers=None, timeout=None, verify=True, stream=False):
            url, _ = validate_url(url)
            with converter.requests.Session() as session:
                session.trust_env = False
                return session.get(url, headers=headers, timeout=timeout, verify=verify, stream=stream,
                                   proxies=proxies, hooks={"response": converter._validate_response_redirect})

        converter._http_get = proxy_get
    return converter.main(args)


if __name__ == "__main__":
    raise SystemExit(main(Path(__file__).with_name(UPSTREAM_NAME), sys.argv[1:]))
