"""Compare a local Studio preview with the exact Git commit used for acceptance."""

import argparse
from http.client import HTTPConnection, HTTPException
from io import BytesIO
import json
from pathlib import Path
import re
import subprocess
import tarfile


ROOT = Path(__file__).resolve().parents[1]
WEB = "studio/web/"
ENTRY = re.compile(rb'''((?:href|src)=["'])/static/((?:styles|js)/[^"'?#]+\.(?:css|js))(?=["'])''')


def snapshot(root, revision):
    def git(*args):
        return subprocess.check_output(["git", *args], cwd=root, stderr=subprocess.PIPE)

    if not re.fullmatch(r"HEAD|[0-9a-f]{7,40}", revision):
        raise ValueError("请指定 HEAD 或已验收的提交号。")
    commit = git("rev-parse", "--verify", revision + "^{commit}").decode().strip()
    if git("status", "--porcelain", "--untracked-files=all", "--", "studio/web", "studio/tests"):
        raise ValueError("候选目录还有未提交的界面或测试改动，请先核对差异。")
    files = {}
    archive = git("archive", "--format=tar", commit, "studio/web")
    with tarfile.open(fileobj=BytesIO(archive)) as source:
        for item in source:
            name = item.name.removeprefix(WEB)
            if item.isfile() and (name == "index.html" or name.endswith((".js", ".css"))):
                files[name] = source.extractfile(item).read()
    return commit, files


def check_ui(port, commit, files):
    """Only read the local session version and static assets. Do not follow redirects."""
    if not 1 <= port <= 65535:
        raise ValueError("请指定有效端口。")

    def read(path):
        connection = HTTPConnection("127.0.0.1", port, timeout=5)
        try:
            connection.request("GET", path, headers={"Cache-Control": "no-cache"})
            response = connection.getresponse()
            if response.status != 200:
                raise ValueError(f"{path} 返回 HTTP {response.status}，请检查本机测试端口和登录模式。")
            return response.read()
        finally:
            connection.close()

    index = files.get("index.html", b"")
    if not all(marker in index for marker in (b'id="process-live-trail"', b'id="creation-live-thinking"',
                                              b'id="studio-build"')) or "js/conversation-progress.js" not in files:
        raise ValueError("验收提交缺少 v2 制作进度组件或版本标记。")
    info = json.loads(read("/api/me"))
    version = info.get("assetVersion") if isinstance(info, dict) else None
    if not isinstance(version, str) or not re.fullmatch(r"[0-9a-f]{7,40}", version) or not commit.startswith(version):
        raise ValueError(f"服务资源版本与验收提交 {commit[:7]} 不符。请核对端口和启动版本。")
    actual = read("/")
    prefix = "/static/"
    if actual != index:
        prefix = f"/static/v/{version}/"
        expected = ENTRY.sub(lambda m: m[1] + prefix.encode() + m[2], index)
        if actual != expected:
            raise ValueError("服务首页与验收提交不符。")
    for name, content in sorted(files.items()):
        if name != "index.html" and read(prefix + name) != content:
            raise ValueError(f"静态文件与验收提交不符，文件为 {name}。")
    return len(files)


def main():
    parser = argparse.ArgumentParser(description="核对本机单用户 Studio 的前端与验收提交，仅读取版本和界面文件。")
    parser.add_argument("--commit", required=True, help="验收提交的 SHA 或 HEAD")
    parser.add_argument("--port", required=True, type=int, help="本机测试服务端口")
    args = parser.parse_args()
    try:
        commit, files = snapshot(ROOT, args.commit)
        count = check_ui(args.port, commit, files)
    except (ValueError, OSError, HTTPException, subprocess.CalledProcessError) as error:
        parser.exit(1, f"核对未通过。{error}\n")
    print(f"本机 {args.port} 的资源版本和 {count} 个前端文件均符合提交 {commit[:12]}。")


if __name__ == "__main__":
    main()
