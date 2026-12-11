from __future__ import annotations

import logging

from .vital_engine import get_vital_engine, vital_state_key

logger = logging.getLogger("shisi.vital_signs.vital_prompt")
NON_MEDICAL_NOTE = (
    "以上为本角色模拟的生理读数，非真实医疗信号，"
    "仅供神态与氛围描写参考，不得据此编造病情、体检结论或就医建议。"
)
def novel_vital_prompt_section(
    session_key: str = "",
    character_id: str = "",
    *,
    mode: str | None = None,
    engine=None,
) -> str:
    from utils.reply_mode import REPLY_MODE_NOVEL, read_reply_mode
    effective = mode if mode in ("novel", "immersive") else read_reply_mode()
    if effective != REPLY_MODE_NOVEL:
        return ""
    key = vital_state_key(session_key, character_id)
    if not key:
        return ""
    eng = engine if engine is not None else get_vital_engine()
    state = eng.current_or_none(key)
    if state is None:
        return ""
    return (
        "# 此刻的生理读数（角色模拟，供描写参考）\n"
        f"心率 {state.heart_rate}bpm｜体温 {state.temperature}℃｜"
        f"呼吸 {state.breath_rate}次/分｜最近情绪：{state.last_emotion}\n"
        f"⚠️ {NON_MEDICAL_NOTE}"
    )
