from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class CapabilityModel:
    text: bool = True
    voice: bool = False
    image: bool = False
    @classmethod
    def detect(cls, *, voice_available: bool = False) -> CapabilityModel:
        return cls(text=True, voice=bool(voice_available), image=False)
    def prompt_block(self) -> str:
        lines = ["【能力声明】"]
        if self.text and self.voice:
            lines.append("- 你可以发送文字消息，也可以发送语音消息。")
        elif self.text:
            lines.append("- 你只能发送文字消息。")
            lines.append("- 你目前不能发送语音消息。")
        elif self.voice:
            lines.append("- 你只能发送语音消息。")
        else:
            lines.append("- 你当前不能发送文字消息，也不能发送语音消息。")
        if self.image:
            lines.append("- 你也可以发送图片。")
        else:
            lines.append("- 你不能发送文件、链接或图片。")
        lines.append(
            "- 在承诺交付任何内容之前，先确认当前能力是否支持；"
            "不支持就直说，不要假装已经发送。"
        )
        return "\n".join(lines)
