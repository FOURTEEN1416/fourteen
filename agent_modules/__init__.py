"""能力层：模块注册表、manifest 校验、动作审计。

模块划分：
- manifest.py   数据模型 + 结构化校验（H1）
- registry.py   加载 config/modules/*.json，校验、去重、导出 Registry（H2）
- audit.py      module_actions 读写（H5）
"""

from __future__ import annotations

from agent_modules import audit, manifest, registry

__all__ = ["audit", "manifest", "registry"]
