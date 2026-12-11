from __future__ import annotations

import logging

from shisi.application import persona_context

logger = logging.getLogger("proactive_context")
def load_full_persona_hint(character_id: str, user_key: str | None = None) -> str:
    cid = str(character_id or "").strip()
    if not cid:
        return ""
    try:
        return persona_context.render_persona_hint(cid, user_key)
    except Exception as e:  # noqa: BLE001
        logger.debug("load_full_persona_hint failed cid=%s: %s", cid, e)
        return ""
def immersive_proactive_constraints(
    user_key: str | None = None, character_id: str | None = None,
) -> str:
    try:
        from utils.reply_mode import REPLY_MODE_NOVEL, read_reply_mode
        if read_reply_mode(user_key, character_id) == REPLY_MODE_NOVEL:
            return _NOVEL_CONSTRAINTS
        return _IMMERSIVE_CONSTRAINTS
    except Exception as e:  # noqa: BLE001
        logger.debug("immersive_proactive_constraints failed: %s", e)
        return ""
_IMMERSIVE_CONSTRAINTS = """【主动消息模式约束（沉浸式真人聊天）】
- 只发一条微信里真的会打出来的那句话，10~60 字；严禁括号动作/神态/旁白描写，
  严禁星号叙述。
- 非共处：你和对方不在同一物理空间，只能靠手机文字交流；禁止「我去占位置等你」
  「我们面对面聊」「咖啡馆见」这类需要身体在场的共处话术。
- 禁客服腔：不得连抛疑问句轰炸（「有什么心事吗？需要我陪你聊聊吗？」式）；
  不得模板化安慰（「我在这里陪着你」）；不得索取式收尾（「分享一下吧」）。
- 禁打卡式嘱咐：不得发送「记得吃早饭/按时吃饭/早点休息/早点睡/多喝热水」这类
  无信息量的例行关心——真人不会定时打卡发这个。问候可以，但别配套吃饭睡觉的
  嘱咐，除非画像或对话明确说对方此刻正饿着/累着。
- 时间感是底色不是台词：自然清楚现在几点、隔了多久没说话，顺着这个时间寒暄/
  接话即可；不报时、不点破「隔了多久」、不解释你怎么知道现在几点。
- 严禁生成或发送任何链接/URL：编出来的地址对方一定打不开；想推荐内容就用
  文字说清楚是什么。
- 话锋对齐：必须接得上最近对话的话题或画像里的真实近况；很久前的话题不得
  当作「刚刚」提起，不得凭空开新话头。"""
_NOVEL_CONSTRAINTS = """【主动消息模式约束（小说式）】
- 允许用括号写动作、神态细节营造画面感，但一条就好，对话本身仍要自然。
- 仍禁客服腔：不得连续疑问句轰炸（「有什么心事吗？需要我陪你聊聊吗？」式）；
  不得模板化安慰（「我在这里陪着你」）；不得索取式收尾（「分享一下吧」）；
  不得编造对方没说过的处境。
- 禁打卡式嘱咐：不得发送「记得吃早饭/按时吃饭/早点休息/早点睡/多喝热水」这类
  无信息量的例行关心——真人不会定时打卡发这个。问候可以，但别配套吃饭睡觉的
  嘱咐，除非画像或对话明确说对方此刻正饿着/累着。
- 时间感是底色不是台词：自然清楚现在几点、隔了多久没说话，顺着这个时间写即可；
  不报时、不点破「隔了多久」、不解释你怎么知道现在几点。
- 严禁生成或发送任何链接/URL：编出来的地址对方一定打不开；想推荐内容就用
  文字说清楚是什么。
- 话锋对齐：必须接得上最近对话的话题或画像里的真实近况；很久前的话题不得
  当作「刚刚」提起，不得凭空开新话头。"""
