"""模块 manifest 数据模型与校验（能力层 H1）。

字段对齐爱语 2.10.5 实测 schema（见 docs/app/teardown/2026-12-14-爱语2.10.5对标拆解.md §2）：
id / name / version / author / description / type / engine / entry / js_entry /
permissions / permissions_on_install / inject_prompt /
instructions[{pattern, description, handler, hide_in_ui}] / execute。

本轮不跑 QuickJS：只保留字段与校验，执行由客户端完成。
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


class ModuleManifest(BaseModel):
    """模块清单（与爱语 manifest 字段一一对应，缺省值仅用于内置模块）。"""

    id: str
    name: str
    description: str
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

    def public_dict(self) -> dict[str, Any]:
        """投影成 App 契约 DTO（AppModule）。"""
        return {
            "id": self.id,
            "name": self.name,
            "description": self.description,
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


def parse_manifest(data: dict[str, Any]) -> ManifestParseResult:
    """解析并校验一份 manifest 字典；不抛裸异常，错误进 ``errors``。"""
    if not isinstance(data, dict):
        return ManifestParseResult(errors=["manifest 不是对象"])

    try:
        manifest = ModuleManifest.model_validate(data)
    except ValidationError as exc:
        return ManifestParseResult(errors=_collect_pydantic_errors(exc))

    errors: list[str] = []

    if not ID_PATTERN.match(manifest.id):
        errors.append("id: 需以小写字母开头，后跟小写字母 / 数字 / 下划线，长度 3–32")
    if not manifest.name.strip():
        errors.append("name: 不能为空")
    if not manifest.description.strip():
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

    if errors:
        return ManifestParseResult(errors=errors)
    return ManifestParseResult(manifest=manifest)
