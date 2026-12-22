"""模块 / 插件清单数据模型与校验（能力层 H1）。

支持两套清单：

- **v1（旧）**：字段对齐爱语 2.10.5 实测 schema——id / name / version / author /
  description / type / engine / entry / js_entry / permissions / permissions_on_install /
  inject_prompt / instructions / execute。缺省映射 ``kind=tool``，旧校验全部保留。
- **v2（``aiy.plugin/2``）**：Cordis 风格能力 seam——``kind``（app_link|tool|mcp|skill|
  persona_pack|runtime）、``title/description`` LocalizedText、``install``、``expose``、
  ``inject``、``config``、``permissions``（闭集沿用 :data:`KNOWN_PERMISSIONS`）。

校验失败不抛裸异常，统一返回 :class:`ManifestParseResult`，其中带结构化错误清单。
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any

from pydantic import BaseModel, Field, ValidationError

# ── 权限闭集 ──────────────────────────────────────────────
# 爱语实测引擎权限：第三方模块挂载时向宿主申请的能力（拆解文档 §2）。
AIYU_PERMISSIONS: frozenset[str] = frozenset(
    {
        "inject_system_prompt",
        "register_instruction",
        "access_network",
        "write_chat_history",
        "write_app_files",
        "display_floating_window",
    }
)

# 客户端契约权限：App 侧能力（见 app/src/shared/contracts.ts ModulePermission）。
CLIENT_PERMISSIONS: frozenset[str] = frozenset(
    {
        "notifications",
        "linking",
        "share",
        "camera",
        "microphone",
        "phone_control",
    }
)

KNOWN_PERMISSIONS: frozenset[str] = AIYU_PERMISSIONS | CLIENT_PERMISSIONS

# id：小写字母开头，后跟小写字母 / 数字 / 下划线，长度 3–32。
ID_PATTERN: re.Pattern[str] = re.compile(r"^[a-z][a-z0-9_]{2,31}$")

VALID_EXECUTE: frozenset[str] = frozenset({"client", "server", "planned"})
VALID_TYPES: frozenset[str] = frozenset({"TOOL", "SKILL", "PROVIDER"})
VALID_ENGINES: frozenset[str] = frozenset({"native", "quickjs", "hybrid", "html"})

# ── v2 枚举 ──────────────────────────────────────────────

SCHEMA_V2 = "aiy.plugin/2"

VALID_KINDS_V2: frozenset[str] = frozenset(
    {"app_link", "tool", "mcp", "skill", "persona_pack", "runtime"}
)

VALID_INSTALL_TYPES: frozenset[str] = frozenset(
    {"deep_link", "http_mcp", "bundle", "skill_zip", "persona_card", "builtin"}
)


class Instruction(BaseModel):
    """单条指令：模型输出标签 → 客户端解析出动作卡。"""

    pattern: str
    description: str
    handler: str | None = None
    hide_in_ui: bool = False


class InjectPrompt(BaseModel):
    """AI 侧提示注入：让模型知道这个能力存在。"""

    enabled: bool = False
    content: str = ""


def normalize_localized(value: Any) -> dict[str, str]:
    """把字符串或 ``{zh, en}`` 归一为 LocalizedText 字典。

    非字典值整体落到 ``zh``；缺语言键留空串，不编造译文。
    """
    if isinstance(value, dict):
        return {
            "zh": str(value.get("zh") or "").strip(),
            "en": str(value.get("en") or "").strip(),
        }
    text = str(value or "").strip()
    return {"zh": text, "en": ""}


class ModuleManifest(BaseModel):
    """模块 / 插件清单（v1 字段全保留；v2 字段缺省为空）。"""

    id: str
    name: str
    description: Any = ""
    version: str = "1.0.0"
    author: str = ""
    type: str = "TOOL"
    engine: str = "native"
    entry: str | None = None
    js_entry: str | None = None
    icon: str | None = None
    permissions: list[str] = Field(default_factory=list)
    permissions_on_install: list[str] = Field(default_factory=list)
    inject_prompt: InjectPrompt | None = None
    instructions: list[Instruction] = Field(default_factory=list)
    execute: str = "client"
    # 服务端可执行动作名（note / reminder / call）；为空表示仅客户端执行。
    server_action: str | None = None

    # ── v2（aiy.plugin/2）字段 ─────────────────────────────
    manifest_schema: str = ""
    kind: str = "tool"
    title: dict[str, str] = Field(default_factory=dict)
    expose: dict[str, Any] = Field(default_factory=dict)
    inject: list[str] = Field(default_factory=list)
    config: dict[str, Any] = Field(default_factory=dict)
    install: dict[str, Any] = Field(default_factory=dict)
    # 注册表运行态（不落清单文件）：来源 / 安装方式 / 安装时间。
    source: str = ""
    install_type: str = ""
    installed_at: int | None = None

    @property
    def server_executable(self) -> bool:
        """服务端运行时能否执行：仅 native 由后端跑；其余引擎由客户端/外部环境执行。"""
        return self.engine == "native"

    @property
    def runtime(self) -> str:
        """执行侧标注：``server``=服务端可执行；``client``=客户端/外部环境执行，服务端不可执行。

        quickjs/hybrid/html 目前只保留字段与校验，执行由客户端完成（见 manifest 说明）；
        该字段供前端区分「可服务端运行」与「需客户端环境」，不改变现有引擎枚举。
        """
        return "server" if self.engine == "native" else "client"

    def _description_localized(self) -> dict[str, str]:
        if isinstance(self.description, dict):
            return normalize_localized(self.description)
        return {"zh": str(self.description or "").strip(), "en": ""}

    def public_dict(self) -> dict[str, Any]:
        """投影成 App 契约 DTO（v1 字段 + v2 扩展字段）。"""
        localized = self._description_localized()
        return {
            "id": self.id,
            "name": self.name,
            "description": localized["zh"],
            "description_localized": localized,
            "title": dict(self.title),
            "icon": self.icon or "",
            "permissions": list(self.permissions),
            "instructions": [
                {"pattern": ins.pattern, "description": ins.description}
                for ins in self.instructions
            ],
            "execute": self.execute,
            "server_action": self.server_action or "",
            "engine": self.engine,
            "runtime": self.runtime,
            "server_executable": self.server_executable,
            # v2 扩展
            "schema": self.manifest_schema,
            "kind": self.kind,
            "expose": dict(self.expose),
            "inject": list(self.inject),
            "config": dict(self.config),
            "install": dict(self.install),
            "source": self.source,
            "install_type": self.install_type,
            "version": self.version,
        }


@dataclass
class ManifestParseResult:
    """校验结果：成功带 manifest，失败带结构化错误清单。"""

    manifest: ModuleManifest | None = None
    errors: list[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return self.manifest is not None and not self.errors


def _collect_pydantic_errors(exc: ValidationError) -> list[str]:
    out: list[str] = []
    for err in exc.errors():
        loc = ".".join(str(part) for part in err.get("loc", ()))
        out.append(f"{loc}: {err['msg']}" if loc else str(err["msg"]))
    return out


def _is_v2(data: dict[str, Any]) -> bool:
    return data.get("schema") == SCHEMA_V2 or data.get("kind") in VALID_KINDS_V2


def _validate_v1(manifest: ModuleManifest) -> list[str]:
    errors: list[str] = []
    if not ID_PATTERN.match(manifest.id):
        errors.append("id: 需以小写字母开头，后跟小写字母 / 数字 / 下划线，长度 3–32")
    if not manifest.name.strip():
        errors.append("name: 不能为空")
    desc_text = manifest.description if isinstance(manifest.description, str) else ""
    if not desc_text.strip():
        errors.append("description: 不能为空")
    if manifest.type not in VALID_TYPES:
        errors.append(f"type: 必须是 {sorted(VALID_TYPES)} 之一")
    if manifest.engine not in VALID_ENGINES:
        errors.append(f"engine: 必须是 {sorted(VALID_ENGINES)} 之一")
    if manifest.execute not in VALID_EXECUTE:
        errors.append(f"execute: 必须是 {sorted(VALID_EXECUTE)} 之一")

    unknown = sorted({p for p in manifest.permissions if p not in KNOWN_PERMISSIONS})
    if unknown:
        errors.append(f"permissions: 未知权限 {', '.join(unknown)}")
    unknown_install = sorted(
        {p for p in manifest.permissions_on_install if p not in KNOWN_PERMISSIONS}
    )
    if unknown_install:
        errors.append(f"permissions_on_install: 未知权限 {', '.join(unknown_install)}")

    for index, ins in enumerate(manifest.instructions):
        try:
            re.compile(ins.pattern)
        except re.error as exc:
            errors.append(f"instructions[{index}].pattern: 正则无法编译（{exc}）")
        if not ins.description.strip():
            errors.append(f"instructions[{index}].description: 不能为空")
    return errors


def _validate_v2(manifest: ModuleManifest) -> list[str]:
    errors: list[str] = []
    if not ID_PATTERN.match(manifest.id):
        errors.append("id: 需以小写字母开头，后跟小写字母 / 数字 / 下划线，长度 3–32")
    if manifest.kind not in VALID_KINDS_V2:
        errors.append(f"kind: 必须是 {sorted(VALID_KINDS_V2)} 之一")
    title_text = manifest.title.get("zh") or manifest.name
    if not title_text.strip():
        errors.append("title/name: 不能为空")
    if not isinstance(manifest.inject, list) or not all(isinstance(d, str) for d in manifest.inject):
        errors.append("inject: 必须是字符串列表")
    unknown = sorted({p for p in manifest.permissions if p not in KNOWN_PERMISSIONS})
    # runtime 提供者的 permissions 是引擎能力声明（设备操控 / 文件 / shell），
    # 不纳入安装期 app 权限闭集；其余 kind 仍走闭集校验。
    if unknown and manifest.kind != "runtime":
        errors.append(f"permissions: 未知权限 {', '.join(unknown)}")

    install = manifest.install if isinstance(manifest.install, dict) else {}
    install_type = str(install.get("type") or "")
    if install_type and install_type not in VALID_INSTALL_TYPES:
        errors.append(f"install.type: 必须是 {sorted(VALID_INSTALL_TYPES)} 之一")
    return errors


def parse_manifest(data: dict[str, Any]) -> ManifestParseResult:
    """解析并校验一份 manifest 字典；不抛裸异常，错误进 ``errors``。"""
    if not isinstance(data, dict):
        return ManifestParseResult(errors=["manifest 不是对象"])

    v2 = _is_v2(data)
    try:
        raw = dict(data)
        raw["manifest_schema"] = str(data.get("schema") or "")
        if v2:
            raw["title"] = normalize_localized(data.get("title") or data.get("name") or "")
            raw["description"] = normalize_localized(
                data.get("description") or data.get("title") or data.get("name") or ""
            )
            raw.setdefault("kind", "tool")
        manifest = ModuleManifest.model_validate(raw)
    except ValidationError as exc:
        return ManifestParseResult(errors=_collect_pydantic_errors(exc))

    errors = _validate_v2(manifest) if v2 else _validate_v1(manifest)
    if errors:
        return ManifestParseResult(errors=errors)
    return ManifestParseResult(manifest=manifest)
