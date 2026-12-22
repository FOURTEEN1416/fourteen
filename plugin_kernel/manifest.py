"""插件 manifest：id/name/version/依赖/可选配置/schema 声明与校验。

校验失败收集全部原因，不抛单条异常；``ensure_valid`` 抛 :class:`ManifestError`。
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any

_ID_RE = re.compile(r"^[a-z0-9][a-z0-9-_]*$")
VALID_KINDS = frozenset({"core", "adapter", "external"})


class ManifestError(ValueError):
    """manifest 校验失败：``reasons`` 为全部不合规项。"""

    def __init__(self, reasons: list[str]) -> None:
        self.reasons = reasons
        super().__init__("；".join(reasons))


@dataclass
class PluginManifest:
    id: str
    name: str
    version: str
    description: str = ""
    kind: str = "adapter"
    depends: list[str] = field(default_factory=list)
    optional_depends: list[str] = field(default_factory=list)
    config_schema: dict[str, Any] = field(default_factory=dict)
    builtin: bool = False

    def validate(self) -> list[str]:
        reasons: list[str] = []
        if not self.id or not _ID_RE.match(self.id):
            reasons.append(f"id 非法: {self.id!r}（需小写字母/数字开头，可含 -_）")
        if not self.name.strip():
            reasons.append("name 不能为空")
        if not self.version.strip():
            reasons.append("version 不能为空")
        if self.kind not in VALID_KINDS:
            reasons.append(f"kind 非法: {self.kind!r}")
        if not isinstance(self.depends, list) or not all(isinstance(d, str) for d in self.depends):
            reasons.append("depends 必须是字符串列表")
        if not isinstance(self.optional_depends, list):
            reasons.append("optional_depends 必须是字符串列表")
        if not isinstance(self.config_schema, dict):
            reasons.append("config_schema 必须是字典")
        return reasons

    def ensure_valid(self) -> None:
        reasons = self.validate()
        if reasons:
            raise ManifestError(reasons)

    @classmethod
    def from_dict(cls, raw: dict[str, Any]) -> PluginManifest:
        return cls(
            id=str(raw.get("id") or ""),
            name=str(raw.get("name") or ""),
            version=str(raw.get("version") or ""),
            description=str(raw.get("description") or ""),
            kind=str(raw.get("kind") or "adapter"),
            depends=list(raw.get("depends") or []),
            optional_depends=list(raw.get("optional_depends") or []),
            config_schema=dict(raw.get("config_schema") or {}),
            builtin=bool(raw.get("builtin", False)),
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "name": self.name,
            "version": self.version,
            "description": self.description,
            "kind": self.kind,
            "depends": list(self.depends),
            "optional_depends": list(self.optional_depends),
            "config_schema": self.config_schema,
            "builtin": self.builtin,
        }
