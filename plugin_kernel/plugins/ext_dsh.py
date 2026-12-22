"""可选外部引擎适配器：DSH headless / ACP / JSON-RPC。

可用性探测优先级：

1. 环境变量 ``DSH_BIN`` 指向可执行文件（路径存在即可）；
2. node 包 ``@deepseek-ai/dsh`` 可被 ``require.resolve``；
3. 探测不到时 ``available=false`` 并给出原因，**绝不假装已调用**。

真实提交 / 流式事件 / 审批 / 取消通道待引擎接入后补；当前只做如实能力探测与状态投影。
"""

from __future__ import annotations

import logging
import os
import shutil
import subprocess
from typing import Any

from plugin_kernel.context import Context

logger = logging.getLogger("plugin_kernel.plugins.ext_dsh")

MANIFEST: dict[str, Any] = {
    "id": "ext_dsh",
    "name": "DSH 外部引擎",
    "version": "1.0.0",
    "description": "可选接入 DeepSeek Harness（DSH）/ACP 外部引擎；未安装时如实降级",
    "kind": "external",
    "depends": [],
    "optional_depends": [],
    "builtin": True,
}


def _probe() -> dict[str, Any]:
    bin_path = os.environ.get("DSH_BIN", "").strip()
    if bin_path:
        resolved = shutil.which(bin_path) or bin_path
        if os.path.exists(resolved):
            return {"available": True, "reason": "", "mode": "binary", "target": resolved}

    node = shutil.which("node")
    if node:
        try:
            proc = subprocess.run(
                [node, "-e", "try{require.resolve('@deepseek-ai/dsh');console.log('ok')}catch(e){console.log('no')}"],
                capture_output=True,
                text=True,
                timeout=5,
                check=False,
            )
            if "ok" in (proc.stdout or ""):
                return {"available": True, "reason": "", "mode": "npm", "target": "@deepseek-ai/dsh"}
        except Exception:  # noqa: BLE001 —— 探测异常按不可用处理，不抛出
            logger.debug("DSH node 包探测失败")

    return {
        "available": False,
        "reason": "未检测到 DSH/ACP 引擎：未配置 DSH_BIN，node 包 @deepseek-ai/dsh 未安装",
        "mode": "none",
        "target": "",
    }


def setup(ctx: Context) -> None:
    ctx.provide("dsh", _probe())


def dispose(ctx: Context) -> None:
    ctx.retract("dsh")


def capability(ctx: Context, action: str, params: dict[str, Any]) -> dict[str, Any]:
    info = ctx.get("dsh")
    if info is None:
        return {"ok": False, "error": "dsh_unavailable", "data": None}
    if not info["available"]:
        return {"ok": False, "error": "dsh_not_available", "data": info}
    if action == "status":
        return {"ok": True, "data": info, "error": ""}
    # 真实调用通道待接入；当前不伪装成已连通。
    return {"ok": False, "error": f"unknown_action:{action}", "data": None}
