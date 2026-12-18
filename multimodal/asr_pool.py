"""常驻 ASR worker 进程池：模型只加载一次，跨轮次复用。

生产环境设置了 ``AGF_ASR_SUBPROCESS=1`` 把 SenseVoice 隔离到子进程（防内存/线程
影响 API 进程）。旧实现每次转写都 ``subprocess.run`` 重新起进程、重新加载模型，
冷启动单次 30s+。本模块按 ``model_dir`` 维护一个常驻 worker：

* 由后台读线程把 worker stdout 放进 ``queue.Queue``，调用方按 ``timeout`` 等待；
* 多个请求由 worker 级锁串行化（单模型串行解码本来就是最优）；
* worker 超时/崩溃：kill 并在下一轮自动重启（一次失败不诱发级联）。
"""

from __future__ import annotations

import atexit
import contextlib
import json
import os
import queue
import subprocess
import sys
import tempfile
import threading
import time

_LOCK = threading.Lock()
_WORKERS: dict[str, _PersistentASRWorker] = {}


class _PersistentASRWorker:
    def __init__(self, model_dir: str):
        self.model_dir = model_dir
        self._lock = threading.Lock()
        self._proc: subprocess.Popen[str] | None = None
        self._lines: queue.Queue[str | None] = queue.Queue()
        self._ready = False
        self._next_id = 0

    # ── 生命周期 ──────────────────────────────────────────
    def _spawn(self) -> None:
        env = dict(os.environ)
        env["AGF_ASR_MODEL_DIR"] = self.model_dir
        self._lines = queue.Queue()
        self._proc = subprocess.Popen(
            [sys.executable, "-m", "multimodal.asr_worker", "--server"],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            text=True,
            bufsize=1,
            env=env,
        )
        proc = self._proc

        def _reader() -> None:
            try:
                if proc.stdout is not None:
                    for line in proc.stdout:
                        self._lines.put(line.strip())
            except Exception:  # noqa: BLE001
                pass
            finally:
                self._lines.put(None)

        threading.Thread(target=_reader, name="asr-worker-reader", daemon=True).start()

    def _kill(self) -> None:
        proc = self._proc
        self._proc = None
        self._ready = False
        if proc is not None:
            with contextlib.suppress(Exception):
                proc.kill()
            with contextlib.suppress(Exception):
                proc.wait(timeout=3)

    def ensure_ready(self, timeout: float = 90.0) -> bool:
        if self._proc is not None and self._proc.poll() is None and self._ready:
            return True
        if self._proc is not None and self._proc.poll() is None:
            # 已启动但 ready 行还没到（并发 warm）：等它。
            pass
        else:
            self._kill()
            self._spawn()
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            remain = max(0.05, deadline - time.monotonic())
            try:
                line = self._lines.get(timeout=min(remain, 1.0))
            except queue.Empty:
                if self._proc is None or self._proc.poll() is not None:
                    break
                continue
            if line is None:
                break
            try:
                payload = json.loads(line)
            except json.JSONDecodeError:
                continue
            if "ready" in payload:
                self._ready = bool(payload.get("ready"))
                if not self._ready:
                    self._kill()
                return self._ready
        self._kill()
        return False

    def request(self, wav_path: str, timeout: float = 30.0) -> str:
        with self._lock:
            if not self.ensure_ready(timeout=max(timeout, 30.0)):
                return ""
            assert self._proc is not None and self._proc.stdin is not None
            self._next_id += 1
            req_id = self._next_id
            try:
                self._proc.stdin.write(
                    json.dumps({"id": req_id, "path": wav_path}, ensure_ascii=False) + "\n"
                )
                self._proc.stdin.flush()
            except Exception:  # noqa: BLE001
                self._kill()
                return ""
            deadline = time.monotonic() + timeout
            while time.monotonic() < deadline:
                try:
                    line = self._lines.get(timeout=min(0.5, max(0.05, deadline - time.monotonic())))
                except queue.Empty:
                    if self._proc is None or self._proc.poll() is not None:
                        break
                    continue
                if line is None:
                    break
                try:
                    payload = json.loads(line)
                except json.JSONDecodeError:
                    continue
                if payload.get("id") != req_id:
                    continue
                return str(payload.get("text") or "").strip()
            self._kill()
            return ""


def _worker_for(model_dir: str) -> _PersistentASRWorker:
    with _LOCK:
        worker = _WORKERS.get(model_dir)
        if worker is None:
            worker = _PersistentASRWorker(model_dir)
            _WORKERS[model_dir] = worker
        return worker


def warm(model_dir: str, timeout: float = 90.0) -> bool:
    """启动并预热常驻 worker（应用启动后台调用，首通电话不再等模型加载）。"""
    worker = _worker_for(model_dir)
    with worker._lock:
        return worker.ensure_ready(timeout=timeout)


def transcribe_wav(wav: bytes, model_dir: str, timeout: float = 30.0) -> str:
    tmp_path: str | None = None
    try:
        with tempfile.NamedTemporaryFile(suffix=".wav", delete=False) as tf:
            tf.write(wav)
            tmp_path = tf.name
        return _worker_for(model_dir).request(tmp_path, timeout=timeout)
    except Exception:  # noqa: BLE001
        return ""
    finally:
        if tmp_path:
            with contextlib.suppress(OSError):
                os.unlink(tmp_path)


def shutdown_all() -> None:
    with _LOCK:
        workers = list(_WORKERS.values())
        _WORKERS.clear()
    for worker in workers:
        with contextlib.suppress(Exception):
            worker._kill()


atexit.register(shutdown_all)

__all__: list[str] = ["warm", "transcribe_wav", "shutdown_all"]
