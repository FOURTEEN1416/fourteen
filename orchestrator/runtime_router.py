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
