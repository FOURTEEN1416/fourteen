"""Cordis 风格「万物皆插件」内核。

分段式 capability seam：

- ``Context``：服务注册 / 按 key 解析（provide/inject），父子作用域，可逆 effect 栈；
- ``EventBus``：typed events 五种派发（emit / waterfall / parallel / serial / bail）；
- 配置组合：Profile → Bundle → Patch 深合并 + 叶子来源记录；
- manifest：id/name/version/depends/optional config/schema 校验；
- 持久化：按 user + character 启停覆盖层 + 审计日志（复用 app_v1.sqlite3）；
- 加载器：内置注册表 + 目录发现；Skills / MCP 扩展点注册 / 列举 / 启停。

本包只定义内核与适配器，不直接改聊天主链；主链通过事件观测 / 适配器句柄接入。
"""

from __future__ import annotations

from plugin_kernel.bootstrap import bootstrap, get_kernel
from plugin_kernel.context import Context
from plugin_kernel.events import EventBus
from plugin_kernel.kernel import Kernel

__all__ = ["Kernel", "Context", "EventBus", "bootstrap", "get_kernel"]
