from __future__ import annotations

import logging
import os
import threading
from pathlib import Path

logger = logging.getLogger("metrics")
_DEFAULT_MULTIPROC_DIR = Path(__file__).parent.parent / "data" / "cache" / "prom_multiproc"
if not os.environ.get("PROMETHEUS_MULTIPROC_DIR"):
    try:
        _DEFAULT_MULTIPROC_DIR.mkdir(parents=True, exist_ok=True)
        os.environ["PROMETHEUS_MULTIPROC_DIR"] = str(_DEFAULT_MULTIPROC_DIR)
    except OSError:
        pass
try:
    from prometheus_client import CollectorRegistry, Counter, Gauge, Histogram, start_http_server
    HAS_PROMETHEUS = True
except ImportError:
    HAS_PROMETHEUS = False
_metrics: dict = {}
_lock = threading.Lock()
_REGISTRY = CollectorRegistry() if HAS_PROMETHEUS else None
def _gauge_kwargs() -> dict:
    if os.environ.get("PROMETHEUS_MULTIPROC_DIR"):
        return {"multiprocess_mode": "livesum"}
    return {}
def _aggregated_registry():
    if os.environ.get("PROMETHEUS_MULTIPROC_DIR"):
        from prometheus_client import multiprocess
        registry = CollectorRegistry()
        multiprocess.MultiProcessCollector(registry)
        return registry
    assert _REGISTRY is not None
    return _REGISTRY
def _init_metrics():
    if not HAS_PROMETHEUS:
        return
    _metrics["chat_request_duration"] = Histogram(        "chat_request_duration_seconds",
        "Chat request total duration",
        ["model"],
        registry=_REGISTRY,
    )
    _metrics["chat_token_usage"] = Counter(        "chat_token_usage_total",
        "Total tokens used",
        ["model", "type"],
        registry=_REGISTRY,
    )
    _metrics["emotion_analysis_duration"] = Histogram(        "emotion_analysis_duration_seconds",
        "Emotion analysis duration",
        registry=_REGISTRY,
    )
    _metrics["memory_retrieval_duration"] = Histogram(        "memory_retrieval_duration_seconds",
        "Memory retrieval duration",
        ["memory_type"],
        registry=_REGISTRY,
    )
    _metrics["tool_call_duration"] = Histogram(        "tool_call_duration_seconds",
        "Tool call duration",
        ["tool_name"],
        registry=_REGISTRY,
    )
    _metrics["tool_call_total"] = Counter(        "tool_call_total",
        "Tool call count",
        ["tool_name", "status"],
        registry=_REGISTRY,
    )
    _metrics["proactive_message_sent"] = Counter(        "proactive_message_sent_total",
        "Proactive messages sent",
        ["trigger_type"],
        registry=_REGISTRY,
    )
    _metrics["error_total"] = Counter(        "error_total",
        "Total errors",
        ["module", "error_type"],
        registry=_REGISTRY,
    )
    _metrics["active_sessions"] = Gauge(        "active_sessions",
        "Currently active sessions",
        registry=_REGISTRY,
        **_gauge_kwargs(),
    )
    _metrics["llm_provider_status"] = Counter(
        "llm_provider_status_total",
        "LLM provider call outcomes in multi-provider gateway",
        ["provider", "status"],
        registry=_REGISTRY,
    )
def setup_metrics(port: int = 9090):
    if not HAS_PROMETHEUS:
        logger.warning("prometheus_client not installed, metrics disabled")
        return
    with _lock:
        if not _metrics:
            _init_metrics()
    try:
        start_http_server(port, registry=_aggregated_registry())
        logger.info("Prometheus metrics server started on port %d", port)
    except OSError:
        logger.warning("Metrics port %d already in use", port)
def setup_metrics_for_api(multiproc_dir: str | None = None) -> str:
    if not HAS_PROMETHEUS:
        logger.warning("prometheus_client not installed, metrics disabled")
        return ""
    d = Path(multiproc_dir or os.environ.get("PROMETHEUS_MULTIPROC_DIR") or _DEFAULT_MULTIPROC_DIR)
    d.mkdir(parents=True, exist_ok=True)
    os.environ.setdefault("PROMETHEUS_MULTIPROC_DIR", str(d))
    with _lock:
        if not _metrics:
            _init_metrics()
    logger.info("Prometheus 多进程计量已装配（聚合目录 %s，经 /api/metrics 汇总）", d)
    return str(d)
def cleanup_multiproc_dir(multiproc_dir: str | None = None) -> int:
    d = Path(multiproc_dir or os.environ.get("PROMETHEUS_MULTIPROC_DIR") or _DEFAULT_MULTIPROC_DIR)
    if not d.is_dir():
        return 0
    lock_fd: int | None = None
    try:
        import fcntl  # type: ignore[import-not-found,attr-defined]
        lock_path = d / ".cleanup.lock"
        lock_fd = os.open(lock_path, os.O_CREAT | os.O_RDWR)
        try:
            fcntl.flock(lock_fd, fcntl.LOCK_EX | fcntl.LOCK_NB)  # type: ignore[attr-defined,union-attr]
        except OSError:
            os.close(lock_fd)
            return 0
    except ImportError:
        lock_fd = None
    except Exception as e:  # noqa: BLE001 — 清理失败不阻断装配
        logger.warning("multiproc 目录清理失败（忽略）: %s", e)
        return 0
    try:
        removed = 0
        for f in d.iterdir():
            if f.is_file() and f.name != ".cleanup.lock":
                try:
                    f.unlink()
                    removed += 1
                except OSError:
                    continue
        return removed
    finally:
        if lock_fd is not None:
            import fcntl  # type: ignore[import-not-found,attr-defined]
            try:
                fcntl.flock(lock_fd, fcntl.LOCK_UN)  # type: ignore[attr-defined,union-attr]
            finally:
                os.close(lock_fd)
def collect_metrics_text() -> str:
    if not HAS_PROMETHEUS:
        return ""
    from prometheus_client import generate_latest
    return generate_latest(_aggregated_registry()).decode("utf-8", errors="replace")
def record_chat_duration(model: str, duration: float):
    if _metrics.get("chat_request_duration"):
        _metrics["chat_request_duration"].labels(model=model).observe(duration)
def record_token_usage(model: str, token_type: str, count: int):
    if _metrics.get("chat_token_usage"):
        _metrics["chat_token_usage"].labels(model=model, type=token_type).inc(count)
def record_emotion_duration(duration: float):
    if _metrics.get("emotion_analysis_duration"):
        _metrics["emotion_analysis_duration"].observe(duration)
def record_memory_duration(memory_type: str, duration: float):
    if _metrics.get("memory_retrieval_duration"):
        _metrics["memory_retrieval_duration"].labels(memory_type=memory_type).observe(duration)
def record_tool_call(tool_name: str, duration: float, success: bool = True):
    if _metrics.get("tool_call_duration"):
        _metrics["tool_call_duration"].labels(tool_name=tool_name).observe(duration)
    if _metrics.get("tool_call_total"):
        status = "success" if success else "error"
        _metrics["tool_call_total"].labels(tool_name=tool_name, status=status).inc()
def record_proactive_message(trigger_type: str):
    if _metrics.get("proactive_message_sent"):
        _metrics["proactive_message_sent"].labels(trigger_type=trigger_type).inc()
def record_error(module: str, error_type: str):
    if _metrics.get("error_total"):
        _metrics["error_total"].labels(module=module, error_type=error_type).inc()
def set_active_sessions(count: int):
    if _metrics.get("active_sessions"):
        _metrics["active_sessions"].set(count)
def record_provider_fallback(provider: str, status: str):
    if _metrics.get("llm_provider_status"):
        _metrics["llm_provider_status"].labels(provider=provider, status=status).inc()
