from __future__ import annotations

import logging
import re
from typing import Any

from .models import StyleVector

logger = logging.getLogger("style_vectorizer")
EMOJI_PATTERN = re.compile(
    r'[～~❤️😊😝🥰✨😘😳🤔💕🥺😏😭😤💪😌😋🤗😉🙃😎🤩😢😣😖😫😩🥱😴😪🤤😈]'
    r'|[\U0001F300-\U0001FFFF]|[\u2600-\u27BF]'
)
EXCLAMATION_PATTERN = re.compile(r'[！!]{1,}')
QUESTION_PATTERN = re.compile(r'[？?]{1,}')
ELLIPSIS_PATTERN = re.compile(r'[。.。]{2,}|\.{2,}')
COLON_EMOJI = re.compile(r'[：:]\s*[）\)\]DdPp]')
FORMAL_MARKERS = [
    '您好', '请问', '感谢', '抱歉', '不好意思', '麻烦',
    '请', '您', '贵', '可否', '能否',
]
INFORMAL_MARKERS = [
    '啦', '嘛', '呀', '呢', '哈', '嘿嘿', '嘻嘻',
    '好滴', 'ok', '嗯嗯', '哦哦', '嗷',
]
HUMOR_MARKERS = [
    '哈哈', '嘿嘿', '嘻嘻', 'hhh', '笑死', '哈哈哈',
    '开玩笑', '逗你', '调皮', 'ww', 'hhhh',
]
DIRECT_MARKERS = [
    '我觉得', '我认为', '我要', '我想', '就是',
    '肯定', '绝对', '一定', '必须', '别',
]
INDIRECT_MARKERS = [
    '可能', '也许', '大概', '应该', '或许',
    '有点', '稍微', '不太', '不一定',
]
POSITIVE_WORDS = [
    '开心', '高兴', '喜欢', '爱', '好棒', '赞', '不错',
    '幸福', '感动', '美好', '快乐', '享受', '期待',
    '舒服', '满意', '厉害', '优秀', '可爱', '好看',
]
NEGATIVE_WORDS = [
    '难过', '伤心', '生气', '讨厌', '烦', '累', '无聊',
    '失望', '焦虑', '担心', '害怕', '痛苦', '不开心',
    '郁闷', '委屈', '难受', '崩溃', '受不了',
]
class StyleVectorizer:
    def __init__(self):
        self._history: list[dict[str, Any]] = []
    def analyze(self, messages: list[str]) -> StyleVector:
        if not messages:
            return StyleVector()
        total = len(messages)
        all_text = " ".join(messages)
        formal_count = sum(1 for m in messages
                           for marker in FORMAL_MARKERS if marker in m)
        informal_count = sum(1 for m in messages
                             for marker in INFORMAL_MARKERS if marker in m)
        total_markers = formal_count + informal_count
        formality = formal_count / total_markers if total_markers > 0 else 0.3
        emoji_count = len(EMOJI_PATTERN.findall(all_text))
        exclaim_count = len(EXCLAMATION_PATTERN.findall(all_text))
        expression_density = (emoji_count + exclaim_count * 0.5) / max(1, total)
        expressiveness = min(1.0, expression_density * 2)
        humor_count = sum(1 for m in messages
                          for marker in HUMOR_MARKERS if marker in m)
        colon_emoji_count = len(COLON_EMOJI.findall(all_text))
        humor = min(1.0, (humor_count + colon_emoji_count) / max(1, total))
        direct_count = sum(1 for m in messages
                           for marker in DIRECT_MARKERS if marker in m)
        indirect_count = sum(1 for m in messages
                             for marker in INDIRECT_MARKERS if marker in m)
        total_di = direct_count + indirect_count
        directness = direct_count / max(1, total_di) if total_di > 0 else 0.5
        pos_count = sum(1 for w in POSITIVE_WORDS if w in all_text)
        neg_count = sum(1 for w in NEGATIVE_WORDS if w in all_text)
        total_pn = pos_count + neg_count
        sentiment = pos_count / total_pn if total_pn > 0 else 0.6
        return StyleVector(
            formality=formality,
            expressiveness=expressiveness,
            humor=humor,
            directness=directness,
            sentiment=sentiment,
        )
    def update(self, new_message: str, current: StyleVector,
              weight: float = 0.3) -> StyleVector:
        new_vec = self.analyze([new_message])
        return StyleVector(
            formality=current.formality * (1 - weight) + new_vec.formality * weight,
            expressiveness=current.expressiveness * (1 - weight) + new_vec.expressiveness * weight,
            humor=current.humor * (1 - weight) + new_vec.humor * weight,
            directness=current.directness * (1 - weight) + new_vec.directness * weight,
            sentiment=current.sentiment * (1 - weight) + new_vec.sentiment * weight,
        )
    def to_tone_mimic_profile(self, style: StyleVector) -> dict[str, Any]:
        return {
            "formality": style.formality,
            "emotion_expr": style.expressiveness,
            "humor": style.humor,
            "directness": style.directness,
            "sentiment": style.sentiment,
            "emoji_freq": style.expressiveness * 0.8 + 0.2,
        }
    @staticmethod
    def batch_analyze(messages: list[str], window: int = 20) -> list[float]:
        if not messages:
            return [0.5, 0.5, 0.5, 0.5, 0.5]
        recent = messages[:window]
        vec = StyleVectorizer().analyze(recent)
        return [vec.formality, vec.expressiveness, vec.humor,
                vec.directness, vec.sentiment]
