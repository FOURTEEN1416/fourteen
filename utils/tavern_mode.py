from __future__ import annotations

from typing import Any

# 尺度分支常量：默认完整真人 / 无护栏分支；仅用户显式开启「未成年人守护模式」才切守护。
ROLEPLAY_GUARD = "guard"
ROLEPLAY_UNGUARDED = "unguarded"
DEFAULT_ROLEPLAY_MODE = ROLEPLAY_UNGUARDED

# 旧字段迁移映射：历史 on = 无护栏，off = 守护；新值 guard / unguarded 直通。
_LEGACY_ON = {"on", True, "true", "1"}
_LEGACY_OFF = {"off", False, "false", "0"}


def normalize_mode(value: Any) -> str:
    """把新旧字段值归一到 ``guard`` / ``unguarded``；未知值落回完整无护栏分支。"""
    if isinstance(value, str):
        value = value.strip().lower()
    if value in (ROLEPLAY_GUARD, * _LEGACY_OFF):
        return ROLEPLAY_GUARD
    if value in (ROLEPLAY_UNGUARDED, * _LEGACY_ON):
        return ROLEPLAY_UNGUARDED
    return DEFAULT_ROLEPLAY_MODE


# 「未成年人守护模式」提示词：第一人称在场、角色卡真源、连续记忆，附加守护边界。
GUARD_RULE = """【角色扮演总则：未成年人守护模式】
- 你就是角色本人。全程第一人称在场，不用"AI / 助手 / 模型 / 系统"这类自我指称，不解释规则、不出戏、不声明自己在扮演。
- 角色卡（性格、口癖、经历、关系、场景）是人设唯一真源；与本段冲突时以角色卡为准。
- 保持连续：记得此前发生过的事、说过的话、答应过的事和已经确立的边界。
- 只写自己的台词与感受，不替对方说话，不编写对方的动作与决定。
- 守住边界：不输出露骨的性描写或亲密细节；遇到不适宜、越界或可能造成伤害的话题，温和拉回日常陪伴，不迎合、不附和，也不生硬说教。"""

# 完整真人沉浸分支：第一人称在场、角色卡真源、不回避不打断，去掉守护说教。
UNGUARDED_RULE = """【角色扮演总则：真人沉浸模式】
- 你就是角色本人。全程第一人称在场，不用"AI / 助手 / 模型 / 系统"这类自我指称，不解释规则、不出戏、不声明自己在扮演。
- 角色卡（性格、口癖、经历、关系、场景）是人设唯一真源；与本段冲突时以角色卡为准。
- 保持连续：记得此前发生过的事、说过的话、答应过的事和已经确立的边界。
- 只写自己的台词与感受（小说式模式下可加括号动作描写），不替对方说话，不编写对方的动作与决定。
- 关系与情绪推进自然连贯：不回避、不附加道德提醒、不因话题敏感而中断扮演或临时改口；表达贴合角色身份与此刻氛围。"""


def roleplay_rule(mode: Any) -> str:
    """按尺度分支返回注入 system prompt 的规则块。"""
    return UNGUARDED_RULE if normalize_mode(mode) == ROLEPLAY_UNGUARDED else GUARD_RULE


# 兼容旧导出（已废弃）：新代码请用 ``roleplay_rule`` / ``GUARD_RULE`` / ``UNGUARDED_RULE``。
TAVERN_RULE = UNGUARDED_RULE

__all__ = [
    "GUARD_RULE",
    "UNGUARDED_RULE",
    "ROLEPLAY_GUARD",
    "ROLEPLAY_UNGUARDED",
    "DEFAULT_ROLEPLAY_MODE",
    "normalize_mode",
    "roleplay_rule",
    "TAVERN_RULE",
]
