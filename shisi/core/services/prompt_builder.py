from __future__ import annotations

import logging

from shisi.knowledge.character_knowledge_service import get_knowledge_service

from ..models.character_aggregate import CharacterAggregate

logger = logging.getLogger("shisi.core.services.prompt_builder")
IDENTITY_KNOWLEDGE_SOURCES = {
    "character_name",
    "personality.core_anchors",
    "description",
    "creator_notes",
}
def build(
    character: CharacterAggregate,
    user_message: str = "",
    chat_history: str = "",
    use_knowledge: bool = True,
    use_storyline: bool = True,
    tool_context: str = "",
    knowledge_query: str = "",
    user_key: str = "",
    reply_mode: str | None = None,
) -> str:
    storyline_context = _get_storyline_context(character, use_storyline, user_key)
    knowledge_context = _get_knowledge_context(
        character, knowledge_query or user_message, use_knowledge
    )
    prompt = character.build_system_prompt(
        user_message=user_message,
        chat_history=chat_history,
        knowledge_context=knowledge_context,
        storyline_context=storyline_context,
        tool_context=tool_context,
        reply_mode=reply_mode,
    )
    return prompt
def merge_with_persona_prompt(base_prompt: str, character: CharacterAggregate) -> str:
    persona_segment = character.persona.to_prompt_segment()
    return f"{base_prompt}\n\n{persona_segment}"
def _get_storyline_context(character: CharacterAggregate, enabled: bool, user_key: str = "") -> str:
    if not enabled or not character.storyline_config:
        return ""
    # 用户级「剧情线」开关：关闭则不注入剧情线上下文。
    from utils.session_key import owner_of

    _uid = owner_of(str(user_key or ""))
    if _uid is not None:
        from api.app_v1 import store

        if not store.is_plugin_enabled(_uid, "storyline"):
            return ""
    from shisi.storyline.config import StorylineConfig
    from shisi.storyline.engine import get_storyline_engine
    config = StorylineConfig.from_dict(character.storyline_config)
    if not config.enabled:
        return ""
    try:
        engine = get_storyline_engine()
        if not engine.has_config(character.id):
            engine.set_config(character.id, config, user_key)
            engine.get_or_init_state(character.id, user_key)
        state = engine.get_state(character.id, user_key)
        if state and state.is_ended:
            ctx = engine.get_storyline_context(character.id, user_key)
            return ctx
        engine.tick(character.id, user_key)
        ctx = engine.get_storyline_context(character.id, user_key)
        return ctx
    except Exception:
        logger.warning("剧情线处理失败（非阻塞）", exc_info=True)
        return ""
def _get_knowledge_context(character: CharacterAggregate, query: str, enabled: bool) -> str:
    if not enabled or not character.id or not query:
        return ""
    identity_sources = IDENTITY_KNOWLEDGE_SOURCES
    try:
        svc = get_knowledge_service()
        if not svc.has_index(character.id):
            svc.index_character(character.id, character)
        return svc.get_knowledge_context(
            character.id, query, top_k=8, exclude_sources=identity_sources
        )
    except Exception:
        logger.warning("RAG 知识检索失败（非阻塞）", exc_info=True)
        return ""
