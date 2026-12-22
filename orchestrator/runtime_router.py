"""任务路由（指南 §6 W6：heavy → 端侧引擎优先 → 云端备援 → 自然降级）。

纯函数、无 IO，便于定向测试。

``provider_id`` 取值：

- ``native``：宿主内置轻工具 / 对话；
- ``dsh_engine``：端侧 DSH 引擎（设备操控、文件、自动化、安装执行等重任务）；
- ``academic_mcp``：学术工作流 sidecar。

图程（dscript）分支按用户裁决暂缓，默认不启用；命中关键词也不路由到 dscript，
落入 ``native`` 并在 ``detail.reason`` 标注 disabled。
"""

from __future__ import annotations

from typing import Any

# 设备 / 文件 / 自动化 / 安装执行类关键词 → dsh_engine。
_DSH_KEYWORDS = frozenset(
    {
        "手机",
        "设备",
        "屏幕",
        "截图",
        "点按",
        "点击",
        "打开应用",
        "打开app",
        "安装",
        "卸载",
        "文件",
        "目录",
        "下载",
        "通知",
        "权限",
        "蓝牙",
        "wi-fi",
        "wifi",
        "自动化",
        "执行命令",
        "shell",
        "剪贴板",
        "联系人",
        "短信",
        "相机",
        "应用",
        "应用列表",
        "投屏",
        "录屏",
    }
)

# 学术流程类关键词 → academic_mcp。
_ACADEMIC_KEYWORDS = frozenset(
    {
        "论文",
        "文献",
        "综述",
        "期刊",
        "竞赛",
        "建模",
        "公式",
        "摘要",
        "引用",
        "参考文献",
        "选题",
        "大纲",
        "数模",
        "综述写作",
    }
)

# 暂缓路由：命中后仍落 native，不主动启用对应运行时。
_DISABLED_KEYWORDS = frozenset({"工程制图", "图程", "图纸", "判分"})

_HINT_TO_PROVIDER = {
    "native": "native",
    "dsh": "dsh_engine",
    "dsh_engine": "dsh_engine",
    "academic": "academic_mcp",
    "academic_mcp": "academic_mcp",
}


def route_task(task: dict[str, Any]) -> str:
    """返回 provider_id（精简接口）。"""
    return route_task_detail(task)["provider"]


def route_task_detail(task: dict[str, Any]) -> dict[str, Any]:
    """返回 ``{"provider": str, "reason": str}``。

    路由优先级：显式 ``provider`` > 路由 ``routing.hint`` > 关键词分类 > 默认 native。
    """
    explicit = task.get("provider")
    if isinstance(explicit, str) and explicit.strip():
        return {"provider": explicit.strip(), "reason": "explicit provider"}

    hint = (task.get("routing") or {}).get("hint")
    if isinstance(hint, str) and hint.lower() in _HINT_TO_PROVIDER:
        return {"provider": _HINT_TO_PROVIDER[hint.lower()], "reason": "routing hint"}

    text = str(task.get("text") or "").lower()

    if any(kw in text for kw in _DISABLED_KEYWORDS):
        return {"provider": "native", "reason": "dscript route disabled by decision"}
    if any(kw in text for kw in _ACADEMIC_KEYWORDS):
        return {"provider": "academic_mcp", "reason": "academic keywords"}
    if any(kw in text for kw in _DSH_KEYWORDS):
        return {"provider": "dsh_engine", "reason": "device/file/automation keywords"}
    return {"provider": "native", "reason": "default native"}


# 仅这些重任务意图交给端侧 DSH；普通设备操控（打开应用/蓝牙）继续走原生客户端工具链。
_HEAVY_KEYWORDS = (
    "最大文件", "列出下载", "列出文件", "列表文件", "下载目录",
    "写脚本", "写一个脚本", "生成脚本", "运行脚本", "执行脚本",
    "整理文件", "整理下载", "整理目录", "归类", "批处理",
    "本地文件批量", "执行命令", "shell命令", "清理文件",
)


def is_heavy_task(text: str) -> bool:
    """是否属于应下沉到端侧引擎的文件/脚本/批处理重任务。"""
    low = (text or "").lower()
    if any(kw in low for kw in _DISABLED_KEYWORDS):
        return False
    return any(kw in low for kw in _HEAVY_KEYWORDS)


def engine_reachable(base_url: str = "", timeout: float = 1.0) -> bool:
    """健康探针：确认本机端口上确实是 DSH bridge（/aiy/health ok），避免任意占用端口误判。"""
    import json
    import os
    import urllib.request

    url = (base_url or os.environ.get("DSH_ENGINE_URL", os.environ.get("AGF_DSH_ENGINE_URL", "http://127.0.0.1:3080"))).rstrip("/")
    if "://" not in url:
        url = f"http://{url}"
    try:
        with urllib.request.urlopen(f"{url}/aiy/health", timeout=timeout) as resp:
            if resp.status != 200:
                return False
            data = json.loads(resp.read(4096).decode("utf-8", "replace"))
        return bool(isinstance(data, dict) and data.get("ok"))
    except Exception:  # noqa: BLE001 —— 探针任何失败都视为不可达
        return False


def collect_events(client: Any, session_id: str, timeout_s: float = 30.0) -> dict[str, Any]:
    """消费 SSE 直到 done/error/approval；返回 ``{status,text,approval_id,events}``。"""
    import time

    events: list[dict[str, Any]] = []
    chunks: list[str] = []
    deadline = time.monotonic() + timeout_s
    for ev in client.stream_events(session_id):
        events.append(ev)
        kind = ev.get("type")
        payload = ev.get("payload")
        if kind == "delta" and isinstance(payload, dict):
            chunks.append(str(payload.get("text") or ""))
        elif kind == "approval" and isinstance(payload, dict):
            return {"status": "approval", "approval_id": payload.get("approval_id"), "text": "".join(chunks), "events": events}
        elif kind == "done":
            text = payload.get("text") if isinstance(payload, dict) else None
            return {"status": "done", "text": str(text or "".join(chunks)), "events": events}
        elif kind == "error":
            msg = payload.get("message") if isinstance(payload, dict) else str(payload)
            return {"status": "error", "text": str(msg or "task failed"), "events": events}
        if time.monotonic() > deadline:
            return {"status": "timeout", "text": "".join(chunks), "events": events}
    return {"status": "closed", "text": "".join(chunks), "events": events}


def execute_heavy_task(
    client: Any,
    session_id: str,
    text: str,
    *,
    timeout_s: float = 30.0,
    cloud_fallback: Any = None,
) -> dict[str, Any]:
    """端侧 DSH → 云备援 → 降级文案 三级执行。

    返回 ``{provider, ok, text, detail}``；任一环失败如实标注，不伪造成功。
    """
    try:
        client.submit_task(session_id, text)
        result = collect_events(client, session_id, timeout_s=timeout_s)
        if result["status"] == "done":
            return {"provider": "dsh_engine", "ok": True, "text": result["text"], "detail": {"events": len(result["events"])}}
        if result["status"] == "approval":
            return {
                "provider": "dsh_engine",
                "ok": True,
                "text": result["text"] or "端侧任务等待确认",
                "detail": {"status": "approval", "approval_id": result.get("approval_id")},
            }
        detail = f"端侧任务未完成: {result['status']} {result['text']}"
    except Exception as exc:  # noqa: BLE001
        detail = f"端侧引擎不可用: {exc}"
    if cloud_fallback is not None:
        try:
            text_out = cloud_fallback(text)
            if text_out:
                return {"provider": "cloud_fallback", "ok": True, "text": str(text_out), "detail": {"reason": detail}}
        except Exception as exc:  # noqa: BLE001
            detail = f"{detail}; 云备援失败: {exc}"
    return {
        "provider": "degraded",
        "ok": False,
        "text": "端侧引擎暂不可用，已降级处理：可以先描述目标，我在云端继续帮你拆解步骤。",
        "detail": {"reason": detail},
    }
