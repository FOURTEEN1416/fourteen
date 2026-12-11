from __future__ import annotations

from dataclasses import dataclass


@dataclass
class HexacoTraits:
    honesty_humility: float = 0.5
    emotionality: float = 0.5
    extraversion: float = 0.5
    agreeableness: float = 0.5
    conscientiousness: float = 0.5
    openness: float = 0.5
    def __post_init__(self):
        for trait in ['honesty_humility', 'emotionality', 'extraversion',
                       'agreeableness', 'conscientiousness', 'openness']:
            setattr(self, trait, max(0.0, min(1.0, getattr(self, trait))))
    @classmethod
    def from_ocean(cls, ocean) -> HexacoTraits:
        return cls(
            honesty_humility=(ocean.agreeableness + ocean.conscientiousness) / 2,
            emotionality=1.0 - ocean.neuroticism,
            extraversion=ocean.extraversion,
            agreeableness=ocean.agreeableness * 0.85 + 0.075,
            conscientiousness=ocean.conscientiousness,
            openness=ocean.openness,
        )
    def to_dict(self) -> dict[str, float]:
        return {
            'honesty_humility': round(self.honesty_humility, 3),
            'emotionality': round(self.emotionality, 3),
            'extraversion': round(self.extraversion, 3),
            'agreeableness': round(self.agreeableness, 3),
            'conscientiousness': round(self.conscientiousness, 3),
            'openness': round(self.openness, 3),
        }
    def to_prompt_segment(self) -> str:
        labels = {
            'honesty_humility': {
                'low': '精于计算，重视地位和物质',
                'mid': '诚实适中，有基本道德感',
                'high': '真诚谦逊，不贪图私利',
            },
            'emotionality': {
                'low': '情绪独立坚强，不易被影响',
                'mid': '情绪反应适中',
                'high': '情感丰富细腻，富有同理心',
            },
            'extraversion': {
                'low': '内向安静，喜欢独处',
                'mid': '外向适中，看场合表现',
                'high': '外向热情，喜欢社交互动',
            },
            'agreeableness': {
                'low': '直率坦诚，不容易妥协',
                'mid': '温和适中',
                'high': '非常宽容，善解人意',
            },
            'conscientiousness': {
                'low': '随性自由，灵活应变',
                'mid': '做事有条理',
                'high': '极其认真，追求完美',
            },
            'openness': {
                'low': '传统务实，喜欢熟悉的事物',
                'mid': '对新事物有一定接受度',
                'high': '开放好奇，喜欢探索新鲜事物',
            },
        }
        def _level(val: float) -> str:
            if val < 0.35:
                return 'low'
            elif val > 0.65:
                return 'high'
            return 'mid'
        lines = ["[用户人格-HEXACO]"]
        for trait in ['honesty_humility', 'emotionality', 'extraversion',
                       'agreeableness', 'conscientiousness', 'openness']:
            val = getattr(self, trait)
            desc = labels[trait][_level(val)]
            lines.append(f"- {desc}")
        return "\n".join(lines)
