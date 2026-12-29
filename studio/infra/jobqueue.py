#!/usr/bin/env python3
"""Keep planning and production moving in their own bounded FIFO lanes."""

import logging
import os
import threading


class JobQueue:
    def __init__(self, runner, max_concurrent=None, plan_concurrent=None, *, on_crash=None):
        self.runner = runner
        self.on_crash = on_crash
        production = max(1, int((os.environ.get("PPT_STUDIO_CONCURRENCY") or 1)
                                if max_concurrent is None else max_concurrent))
        planning = max(1, int((os.environ.get("PPT_STUDIO_PLAN_CONCURRENCY") or 1)
                              if plan_concurrent is None else plan_concurrent))
        self._limits = {"production":production, "planning":planning}
        self._pending = {lane:[] for lane in self._limits}
        self._running = {lane:set() for lane in self._limits}
        self._changed = threading.Condition()
        self._thread = None
        self._stopped = False

    # ---- 生命周期 ----
    def start(self):
        if self._thread is not None:
            return
        self._thread = threading.Thread(target=self._loop, name="job-queue", daemon=True)
        self._thread.start()

    def stop(self):
        with self._changed:
            self._stopped = True
            self._changed.notify_all()

    def wait_for_running(self, timeout):
        with self._changed:
            return self._changed.wait_for(lambda: not any(self._running.values()), timeout)

    # ---- 操作 ----
    def submit(self, job_id, lane="production"):
        with self._changed:
            if self._stopped or any(job_id in pending or job_id in self._running[name]
                                    for name, pending in self._pending.items()):
                return False
            self._pending[lane].append(job_id)
            self._changed.notify_all()
        return True

    def discard(self, job_id):
        """从等待队列中移除（用于取消排队中的任务）。"""
        with self._changed:
            for pending in self._pending.values():
                if job_id in pending:
                    pending.remove(job_id)
                    return True
        return False

    def position(self, job_id):
        with self._changed:
            for pending in self._pending.values():
                if job_id in pending:
                    return pending.index(job_id) + 1
        return 0

    def running_ids(self):
        with self._changed:
            return [job_id for running in self._running.values() for job_id in running]

    def stats(self):
        with self._changed:
            lanes = {lane:{"pending":len(self._pending[lane]), "running":len(self._running[lane]),
                           "maxConcurrent":limit} for lane, limit in self._limits.items()}
            return {
                "pending": sum(item["pending"] for item in lanes.values()),
                "running": sum(item["running"] for item in lanes.values()),
                "maxConcurrent": sum(self._limits.values()),
                "alive": bool(self._thread and self._thread.is_alive()),
                "lanes": lanes,
            }

    # ---- 内部 ----
    def _loop(self):
        with self._changed:
            while True:
                self._changed.wait_for(lambda: self._stopped or any(
                    self._pending[lane] and len(self._running[lane]) < limit for lane, limit in self._limits.items()))
                if self._stopped:
                    return
                for lane, limit in self._limits.items():
                    if not self._pending[lane] or len(self._running[lane]) >= limit:
                        continue
                    job_id = self._pending[lane].pop(0)
                    thread = threading.Thread(
                        target=self._work, args=(job_id, lane), name=f"job-{job_id}", daemon=True
                    )
                    self._running[lane].add(job_id)
                    try:
                        thread.start()
                    except Exception:
                        logging.exception("任务线程启动失败，将重新放回队列：%s", job_id)
                        self._running[lane].discard(job_id)
                        self._pending[lane].insert(0, job_id)
                        self._changed.wait(timeout=1.0)
                        break

    def _work(self, job_id, lane):
        try:
            self.runner(job_id)
        except Exception as exc:
            logging.exception("任务工作线程未捕获异常：%s", job_id)
            if self.on_crash is not None:
                try:
                    self.on_crash(job_id, exc)
                except Exception:
                    logging.exception("任务异常兜底回调失败：%s", job_id)
        finally:
            with self._changed:
                self._running[lane].discard(job_id)
                self._changed.notify_all()
