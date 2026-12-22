"""进程级内核单例与启动挂载。

``bootstrap()`` 在应用工厂启动时调用：注册内置适配器 + 目录发现 + 全量加载。
单插件失败不阻塞启动；内核整体装配异常只记日志，不拖垮 API 进程。
"""

from __future__ import annotations

import logging
from pathlib import Path

from plugin_kernel.kernel import Kernel

logger = logging.getLogger("plugin_kernel.bootstrap")

_kernel: Kernel | None = None


def get_kernel() -> Kernel:
    global _kernel
    if _kernel is None:
        _kernel = Kernel()
    return _kernel


def bootstrap() -> Kernel:
    """真实加载内核：内置插件注册 → 目录发现 → load_all。"""
    kernel = get_kernel()
    try:
        from plugin_kernel import builtins, skills

        builtins.register_all(kernel)
        plugins_dir = Path(__file__).parent / "plugins"
        kernel.discover(plugins_dir)
        skills.scan_skills(kernel.extensions)
        kernel.load_all()
        loaded = sorted(kernel._loaded.keys())  # noqa: SLF001 —— 启动统计读内部表
        logger.info("插件内核已加载：%d 个插件 %s", len(loaded), loaded)
    except Exception as exc:  # noqa: BLE001 —— 启动挂载失败不得阻断 API
        logger.exception("插件内核启动挂载失败: %s", exc)
    return kernel
