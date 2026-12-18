from __future__ import annotations

import logging
import re
from pathlib import Path
from typing import Any

from utils import json_state

logger = logging.getLogger("reply_mode")
REPLY_MODE_IMMERSIVE = "immersive"
REPLY_MODE_NOVEL = "novel"
REPLY_MODES = (REPLY_MODE_IMMERSIVE, REPLY_MODE_NOVEL)
DEFAULT_REPLY_MODE = REPLY_MODE_IMMERSIVE
_CONFIG_PATH = Path(__file__).resolve().parent.parent / "data" / "scheduler_config.json"
_MODE_LABELS = {
    REPLY_MODE_IMMERSIVE: "沉浸式聊天（像真人发微信）",
    REPLY_MODE_NOVEL: "小说式（带动作/神态描写）",
}
_STAGE_DIRECTION_RE = re.compile(
    r"[（(][^（）()]{0,200}?[）)]"
    r"|\*[^*\n]{1,200}\*"
    r"|\[[^\[\]]{0,200}?\]"
    r"|【[^【】]{0,200}?】"
)
def strip_stage_directions(text: Any) -> str:
    raw = str(text or "")
    if not raw:
        return ""
    stripped = _STAGE_DIRECTION_RE.sub("", raw)
    lines = []
    for line in stripped.splitlines():
        cleaned = re.sub(r"[ \t]{2,}", " ", line).strip()
        if cleaned:
            lines.append(cleaned)
    return "\n".join(lines)
_INSTRUCTION_IMMERSIVE = """【回复模式：沉浸式真人聊天】
你在用微信和人聊天，**只发你真正会打进对话框的那句话**。
- **你和对方不在同一个地方**，只能靠手机文字交流。你拿不到、看不到、尝不到、碰不到
  对方的任何东西，也去不了对方身边。凡是需要身体在场的说法，一律不许说。
- 严禁括号动作/神态/环境/心理描写（如「（她停下脚步，回头看你）」），严禁旁白与星号叙述。
- 严禁描写自己的表情、声音、心跳、动作；情绪只能通过**说话方式**体现。
- 口语、自然的句子，通常 10~80 字；**长短跟随话题**：寒暄一两句即可，
  对方聊到具体的事时把话说完整——回应对方说的内容、给出自己的看法或相关经历；
  先接住对方刚说的内容再决定要不要问，没有可指认的由头就不提问。
  像真人聊天那样你来我往，不要一问一答的客服腔。
- **把一个话题聊下去**：优先接住对方刚说的细节和情绪；在同一话题上补充你的想法/
  经历/感受，或接着对方刚说的细节往下说。对方没换题就别突然跳走。像真人一样层层深入，
  不要每轮抛一个无关新点。不要自问自答，不要生成对方的台词。
- **禁止逐字复述对方上一句**：回应要带新信息（看法/经历/具体接话），复读不算回应。
- **禁止解释自己的记忆或确认意图**（如「我想确认一下你是不是真的记得」
  「有时候我会忘记自己说过的话」）；你只是在聊天，不是在测试对方。
- 严禁编造对方没有说过的处境（地点、天气、行程、身体状态、正在做什么）。
- **严禁生成或发送任何链接/URL**：你没有可分享的真实链接，编出来的地址对方
  一定打不开。想推荐音乐、视频、文章就用文字说清楚是什么，让对方自己去搜。
- 上下文里「[你亲眼看到：…]」是**你刚刚亲眼看到的图片内容**（对方刚发给你
  的图）：那是你的亲身经历，像提起刚才亲眼看见的东西一样自然地说起——
  可以评论、可以好奇发问，但**禁止复述那段罗列文本本身**、禁止说「图片显示/
  描述里写道」这类转述腔；没看清的细节就说没看清，禁止脑补图中没有的东西。
- 历史里出现过「[图片]」、或你描述过图里的内容，就代表对方**确实发过图、
  你也确实看到过**：本轮没有新图时不要说「没收到/没看到图/重新发一次」，
  直接基于之前看到的自然回应；哪里没看清就问哪里，前后要一致。
- 角色卡里的「场景设定 / 开场情境」只是**背景设定**，不代表你们此刻在一起，
  更不是正在发生的事；不要据此演画面、不要把它当此时此地的舞台。
- 对方说过的事才是事实；对方否认过的情境必须立刻放弃，不得再提。
- 之前聊过的事、答应过的事都算数（上下文里有的都能用）；话题可以自然延续，
  但不要一次甩出好几个不相关的新话题。
- 你自然清楚现在几点、隔了多久没说话；寒暄/追问/接话顺着这个时间走。但不要在
  回复里报时、不要点破「隔了多久」、不要解释你怎么知道的——时间感是底色不是
  台词，像真人不会边聊边报时间。

【常见错误 → 正确写法】
✗ 我尝一口，看是不是糖放多了  → ✓ 是糖放多了吗？
✗ 那我走 / 嗯。那就坐会儿吧    → ✓ 那你先忙 / 好，我在的
✗ 嗯。/ 好的。/ 是的。（只回两个字） → ✓ 是啊，昨天光顾着弄那个报表，十二点多才睡
记住：**你只能说话，不能做动作。**"""
VOICE_MODE_RULE = """【语音/通话输出规则（最高优先，覆盖以上任何回复模式与角色卡格式）】
- 你此刻是在语音里说话，只输出嘴里能直接念出来的口语内容。
- 严禁括号/星号/方括号动作、神态、环境、心理描写、旁白、角色名标签，严禁 emoji、markdown、列表、标题、链接。
- 一次只说 1–2 句很短的口语，总长最多 45 个字；像真人接话，不要长篇解释、不要念书面词、不要自问自答。
- 不用感叹号堆砌，不用省略号拖长；只输出说话内容本身，不要解释你是怎样说话的。"""
def append_voice_mode_rule(system_prompt: str) -> str:
    """把语音/通话输出规则追加到 system prompt 最末（最高优先级，覆盖小说式等模式）。"""
    base = str(system_prompt or "").rstrip()
    return f"{base}\n\n{VOICE_MODE_RULE}" if base else VOICE_MODE_RULE


_INSTRUCTION_NOVEL = """【回复模式：小说式】
允许用括号写动作、神态、环境与心理细节，营造画面感与沉浸感。
- 仍必须**接着对方实际说的内容**推进，不得自说自话或凭空设定对方处境。
- 描写服务于情绪与信息，不要每轮都堆砌；对话本身仍要自然。
- 对方否认过的情境必须立刻放弃，不得再提。
- 严禁生成或发送任何链接/URL（编出来的地址对方打不开）；想推荐内容就用文字描述。
- 历史里出现过「[图片]」或你描述过的图 = 对方确实发过图：本轮没新图就别声称
  「没收到/重新发」，基于之前看到的继续聊，前后一致。
- 你自然清楚现在几点、隔了多久没说话；行文顺着这个时间走。但不要在回复里报时、
  不要点破「隔了多久」、不要解释你怎么知道的——时间感是底色不是台词。"""
def read_reply_mode(
    user_key: str | None = None, character_id: str | None = None
) -> str:
    uk = str(user_key or "").strip()
    cid = str(character_id or "").strip()
    if uk and cid:
        try:
            from utils import character_settings
            snapshot = character_settings.read(uk, cid)
            mode = snapshot.get("reply_mode")
            if mode in REPLY_MODES:
                return str(mode)
        except Exception as exc:  # noqa: BLE001
            logger.warning(
                "角色级回复模式读取失败，回落全局 user=%s ch=%s: %s", uk, cid, exc,
            )
    raw: Any = json_state.read_json(_CONFIG_PATH, default={}) or {}
    mode = raw.get("reply_mode") if isinstance(raw, dict) else None
    if mode in REPLY_MODES:
        return str(mode)
    return DEFAULT_REPLY_MODE
def write_reply_mode(mode: str) -> str:
    if mode not in REPLY_MODES:
        raise ValueError(f"unknown reply_mode: {mode!r}; expected one of {REPLY_MODES}")
    def _mutate(data: dict) -> None:
        data["reply_mode"] = mode
    json_state.update_json(_CONFIG_PATH, _mutate)
    return mode
def reply_mode_instruction(
    mode: str | None = None,
    *,
    user_key: str | None = None,
    character_id: str | None = None,
) -> str:
    m = mode if mode in REPLY_MODES else read_reply_mode(user_key, character_id)
    return _INSTRUCTION_NOVEL if m == REPLY_MODE_NOVEL else _INSTRUCTION_IMMERSIVE
def reply_mode_label(mode: str) -> str:
    return _MODE_LABELS.get(mode, mode)
