"""Convert user-supplied links in a cancellable batch and retain their source snapshots."""
import hashlib
import json
import shutil
import stat
from pathlib import Path
from urllib.parse import urlsplit

from sources import snapshots, web_capture
from sources.materials import SourceReadError


class WebSourceReadError(SourceReadError):
    pass


def _source_label(url):
    parts = urlsplit(url)
    return (parts.netloc.rsplit("@", 1)[-1] + parts.path)[:160]


def prepare(job, work, scripts, cache, python, run_tool):
    """Return readable paths and archivable inputs, reusing captures across one conversation."""
    urls = list(dict.fromkeys(job.get("urls") or []))
    if not urls:
        return {}, []
    scope = job.get("conversationRoot") or job.get("webScope") or job.get("retryOf") or job["id"]
    scope_cache = cache / hashlib.sha256(scope.encode()).hexdigest()
    if cache.is_symlink() or scope_cache.is_symlink():
        raise WebSourceReadError("网页转换缓存目录不能是链接。")
    scope_cache.mkdir(mode=0o700, parents=True, exist_ok=True)
    area = work / "tmp" / "web-sources"
    area.mkdir(parents=True, exist_ok=True)
    instructions, receipt = (area / name for name in ("capture.json", "result.json"))
    sources = []
    slots = {}
    no_images = "none" in ((job.get("options") or {}).get("imageUsage") or [])
    for url in urls:
        fingerprint = hashlib.sha256(f"{url}\0{no_images}".encode()).hexdigest()
        stem = f"web-{fingerprint[:20]}"
        sources.append({"url": url, "folder": str(area / stem), "stem": stem, "noImages": no_images})
        slots[url] = scope_cache / fingerprint
    ready = {row["url"]: slots[row["url"]] for row in sources
             if snapshots.usable(slots[row["url"]], row["stem"] + ".md")}
    pending = [row for row in sources if row["url"] not in ready]
    if pending:
        try:
            worker = area / "web_capture.py"
            shutil.copyfile(web_capture.__file__, worker)
            instructions.write_text(json.dumps(pending), encoding="utf-8")
            run_tool([str(python), str(worker), str(scripts / "source_to_md.py"),
                      str(instructions), str(receipt)])
            info = receipt.lstat()
            if not stat.S_ISREG(info.st_mode) or info.st_size > 4096:
                raise ValueError("网页资料回执不是常规文件。")
            flags = json.loads(receipt.read_text(encoding="utf-8"))
        except InterruptedError:
            raise
        except (ValueError, OSError, shutil.Error) as exc:
            raise WebSourceReadError("网页资料转换未完成，请重试。") from exc
        if not isinstance(flags, list) or len(flags) != len(pending):
            raise WebSourceReadError("网页资料转换结果不完整，请重试。")
        failed = []
        for row, ok in zip(pending, flags):
            url, local = row["url"], Path(row["folder"])
            if ok is True:
                try:
                    ready[url] = snapshots.publish(local, slots[url], row["stem"] + ".md")
                except (OSError, ValueError, shutil.Error):
                    pass
            if url not in ready:
                failed.append(_source_label(url))
        if failed:
            raise WebSourceReadError("以下网页资料未能读取：" + "、".join(failed) + "。请检查链接，或上传文档。")

    readable, imports = {}, []
    for row in sources:
        url, local, stem = row["url"], Path(row["folder"]), row["stem"]
        snapshot = ready[url]
        if snapshot != local:
            if local.exists():
                shutil.rmtree(local, ignore_errors=True)
            try:
                shutil.copytree(snapshot, local)
            except (OSError, shutil.Error) as exc:
                raise WebSourceReadError(f"网页缓存读取失败：{_source_label(url)}。") from exc
        markdown = local / (stem + ".md")
        readable[row["url"]] = str(markdown.relative_to(work))
        imports.extend(path for path in sorted(local.iterdir()) if path.is_file() and path.stem == stem)
    return readable, imports


def main():
    web_capture.main()
