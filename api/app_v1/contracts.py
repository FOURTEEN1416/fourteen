"""App BFF 的请求体与错误信封（冻结契约）。

字段顺序、默认值、长度上限改动 = 改契约，必须同步
docs/app/contracts/02-app-v1-rest.md 与 app/src/shared/contracts.ts。
"""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, Field

# ── 错误码 ────────────────────────────────────────────

ERR_AUTH = "APP_AUTH_REQUIRED"
ERR_CONSENT = "APP_CONSENT_REQUIRED"
ERR_CHARACTER = "APP_CHARACTER_NOT_FOUND"
ERR_RATE = "APP_RATE_LIMITED"
ERR_OFFLINE = "APP_OFFLINE"
ERR_TIMEOUT = "APP_LLM_TIMEOUT"
ERR_INPUT = "APP_INVALID_INPUT"
ERR_DUPLICATE = "APP_DUPLICATE"
ERR_INTERNAL = "APP_INTERNAL"
ERR_MODULE = "APP_MODULE_NOT_FOUND"

_HTTP_BY_CODE = {
    ERR_AUTH: 401,
    ERR_CONSENT: 403,
    ERR_CHARACTER: 404,
    ERR_MODULE: 404,
    ERR_RATE: 429,
    ERR_OFFLINE: 503,
    ERR_TIMEOUT: 504,
    ERR_INPUT: 422,
    ERR_INTERNAL: 500,
}

# 用户可见文案：永不出现「权限」「admin」「403」。
_MESSAGE_BY_CODE = {
    ERR_AUTH: "登录已过期，请重新登录",
    ERR_CONSENT: "需要先同意用户协议",
    ERR_CHARACTER: "她暂时不在",
    ERR_MODULE: "这个能力还没装上",
    ERR_RATE: "说得有点快，缓一下",
    ERR_OFFLINE: "她这边连不上网",
    ERR_TIMEOUT: "她走神了一下",
    ERR_INPUT: "这句话没法发出去",
    ERR_INTERNAL: "刚才没接上，再试一次。",
}


class AppError(Exception):
    """统一错误：路由里 raise，handler 转成 App 信封。"""

    def __init__(
        self,
        code: str,
        detail: str = "",
        *,
        retryable: bool = False,
        retry_after_sec: int = 0,
        status_code: int | None = None,
    ) -> None:
        self.code = code
        self.detail = detail or _MESSAGE_BY_CODE.get(code, "出错了")
        self.retryable = retryable
        self.retry_after_sec = retry_after_sec
        self.status_code = status_code or _HTTP_BY_CODE.get(code, 400)
        super().__init__(self.detail)

    def envelope(self) -> dict[str, Any]:
        return {
            "detail": self.detail,
            "error_code": self.code,
            "retryable": bool(self.retryable),
            "retry_after_sec": int(self.retry_after_sec),
        }


# ── 请求体 ────────────────────────────────────────────


class DeviceRegisterRequest(BaseModel):
    device_id: str = Field(..., min_length=8, max_length=128)
    platform: str = Field(..., pattern="^(ios|android|web)$")
    push_token: str = Field("", max_length=512)
    app_version: str = Field("", max_length=32)
    model: str = Field("", max_length=64)


class ConsentBody(BaseModel):
    agreement_version: str = Field(..., max_length=32)


class MessageBody(BaseModel):
    client_msg_id: str = Field("", max_length=64)
    # 多模态消息：text 允许空，但 text / media_id / sticker_id 至少一项非空（路由层校验）。
    text: str = Field("", min_length=0, max_length=10000)
    message_type: str = Field("text", pattern="^(text|image|voice|sticker|video|file)$")
    # 会话连续性（P0-1）：带上服务端上次回传的 session_id，同一线程不再每轮新建会话。
    session_id: str = Field("", max_length=128)
    # 引用回复（P0-5）：被引用消息的 message_id（历史行 id 或 client_msg_id）。
    reply_to: str = Field("", max_length=128)
    # 媒体消息：/media/upload 返回的 media_id；表情包：/stickers 目录内 sticker_id。
    media_id: str = Field("", max_length=128)
    sticker_id: str = Field("", max_length=64)
    # 语音 / 视频时长（毫秒）。
    duration_ms: int = Field(0, ge=0)


class MediaUploadBody(BaseModel):
    """媒体上传请求（契约 §2）；``kind="file"`` 承载聊天文档（txt/md/csv/json/pdf/docx/doc）。"""

    kind: str = Field(..., pattern="^(image|voice|video|file)$")
    mime: str = Field(..., max_length=128)
    data_base64: str = Field(..., min_length=1)
    duration_ms: int = Field(0, ge=0)
    # 原始文件名（含扩展名）；file 类型用于解析判定与上下文展示。
    filename: str = Field("", max_length=255)


class VoicePayload(BaseModel):
    """回复语音负载（SSE voice 事件 / done.voice / AppMessage.voice 共用）。"""

    media_id: str
    mime: str = ""
    duration_ms: int = 0


class StickerItem(BaseModel):
    """表情包目录项（GET /stickers）。"""

    id: str
    label: str
    emoji: str
    url: str


class GroupMessageBody(BaseModel):
    client_msg_id: str = Field("", max_length=64)
    text: str = Field(..., min_length=1, max_length=10000)
    mentions: list[str] = Field(default_factory=list)
    session_id: str = Field("", max_length=128)
    reply_to: str = Field("", max_length=128)


class ProfileBody(BaseModel):
    """账号级用户画像（局部更新；不传的字段保持不变）。"""

    self_intro: str | None = Field(None, max_length=600)
    nickname: str | None = Field(None, max_length=40)
    city: str | None = Field(None, max_length=40)
    occupation: str | None = Field(None, max_length=120)
    rhythm: str | None = Field(None, max_length=200)
    preferences: str | None = Field(None, max_length=600)
    boundaries: str | None = Field(None, max_length=600)
    important_people: str | None = Field(None, max_length=600)
    recent: str | None = Field(None, max_length=600)


class MomentBody(BaseModel):
    """发一条朋友圈（文字 + 可选无脸配图 key）。"""

    text: str = Field(..., min_length=1, max_length=1000)
    image_key: str = Field("", max_length=64)
    place: str = Field("", max_length=40)
    mood: str = Field("", max_length=20)


class CommentBody(BaseModel):
    text: str = Field(..., min_length=1, max_length=300)
    reply_to: str = Field("", max_length=64)


class RecallBody(BaseModel):
    """撤回：无字段，保留空体以兼容后续 reason。"""

    reason: str = Field("", max_length=80)


class CharacterDraftBody(BaseModel):
    """角色草稿（三种创建方式共用，见 A 基座 G01）。"""

    name: str = Field(..., min_length=1, max_length=40)
    description: str = Field("", max_length=2000)
    relationship: str = Field("", max_length=40)
    personality: str = Field("", max_length=2000)
    speaking_style: str = Field("", max_length=1000)
    anchors: list[str] = Field(default_factory=list)
    example_dialogues: list[str] = Field(default_factory=list)
    source: str = Field("ai-chat", pattern="^(ai-chat|wechat-clone|file-import)$")
    avatar_url: str = Field("", max_length=512)


class CharacterPreviewBody(BaseModel):
    """AI 对话生成人设（G02）：一句或多句描述 + 可选对话历史 → 一份可编辑草稿。

    ``history`` 是纯文本对话（role: user|her），多轮时把上下文一起给模型，
    这样「再说说她多大」「别那么黏」这类追加描述才算数。
    """

    description: str = Field(..., min_length=1, max_length=2000)
    archetype: str = Field("温柔", max_length=24)
    history: list[dict[str, str]] = Field(default_factory=list)


class StyleProfileBody(BaseModel):
    """角色级风格配置（H01–H08）。"""

    punctuation_rate: float | None = Field(None, ge=0.0, le=1.0)
    max_chars: int | None = Field(None, ge=8, le=200)
    max_bubbles: int | None = Field(
        None, ge=1, le=4, deprecated=True,
        description="已停用的旧字段：当前气泡严格按 max_chars 上限切分，长回复条数自然增加，不按条数截断",
    )
    multi_max_chars: int | None = Field(None, ge=8, le=200)
    multi_max_bubbles: int | None = Field(
        None, ge=1, le=3, deprecated=True,
        description="已停用的旧字段：群聊气泡严格按 multi_max_chars 上限切分，不按条数截断",
    )
    emoji_rate: float | None = Field(None, ge=0.0, le=1.0)
    particles: list[str] | None = None
    address_terms: list[str] | None = None
    reply_delay: int | None = Field(None, ge=0, le=5000)


class GroupCreateBody(BaseModel):
    name: str = Field("", max_length=40)
    member_ids: list[str] = Field(..., min_length=2, max_length=6)


class SimulateBody(BaseModel):
    rounds: int = Field(2, ge=1, le=4)
    seed_text: str = Field("", max_length=200)


class TtsBody(BaseModel):
    character_id: str = Field(..., max_length=128)
    text: str = Field(..., min_length=1, max_length=1000)
    emotion: str = Field("", max_length=32)


class CallStartBody(BaseModel):
    character_id: str = Field(..., max_length=128)
    mode: str = Field("audio", pattern="^(audio|video)$")


class CallTurnBody(BaseModel):
    text: str = Field("", max_length=2000)
    media_id: str = Field("", max_length=128)
    duration_ms: int = Field(0, ge=0)
    turn_index: int = Field(0, ge=0)


class SettingsBody(BaseModel):
    theme: str = Field("daylight", pattern="^(daylight|ink|paper)$")
    font_scale: float = Field(1.0, ge=0.8, le=1.4)
    reduce_motion: bool = False
    notifications_enabled: bool = True
    language: str = Field("zh", pattern="^(zh|en)$")
    roleplay_mode: str | None = Field(None, pattern="^(guard|unguarded|on|off)$")


class ReplayQuery(BaseModel):
    before_ts: int = 0
    limit: int = 30
