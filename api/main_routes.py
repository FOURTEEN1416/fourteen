from __future__ import annotations

import logging
import os
from pathlib import Path

from pydantic import BaseModel, ConfigDict, Field

logger = logging.getLogger("main_routes")
SENSITIVE_FIELDS = {
    "api_key", "secret", "token", "password", "encryption_key",
    "access_token", "refresh_token", "client_secret",
}
SENSITIVE_SUFFIXES = ("_api_key", "_secret", "_token", "_password", "_key")
UPLOAD_DIR = Path(__file__).parent.parent / "data" / "uploads"
MAX_UPLOAD_SIZE = min(
    int(os.environ.get("MAX_UPLOAD_SIZE", str(50 * 1024 * 1024))),
    100 * 1024 * 1024,
)
MAX_RAG_UPLOAD_SIZE = min(
    int(os.environ.get("MAX_RAG_UPLOAD_SIZE", str(10 * 1024 * 1024))),
    50 * 1024 * 1024,
)
class ChatRequest(BaseModel):
    message: str = Field(..., max_length=10000)
    session_id: str = Field(default="", max_length=128)
    message_type: str = Field(default="text", pattern=r"^(text|image|voice|file)$")
    character_id: str = Field(default="default", max_length=128)
class ChatResponse(BaseModel):
    reply: str
    session_id: str = ""
    trace_id: str = ""
    emotion: dict | None = None
class EmotionStateResponse(BaseModel):
    current_emotion: str = ""
    intensity: float = 0.0
    energy: float = 0.0
    affinity: float = 0.0
class CreateSessionRequest(BaseModel):
    user_id: str = "default"
    channel: str = "web"
class ConfigUpdateRequest(BaseModel):
    config: dict = Field(default_factory=dict, description="Partial config updates to merge")
class DiceGateConfigRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    enabled: bool | None = Field(default=None, description="骰子闸总开关（默认关闭）")
    dry_run: bool | None = Field(default=None, description="干跑：只记账不拦截（默认开启）")
    peak_line: int | None = Field(default=None, ge=0, le=100, description="峰时命中线（%）")
    offpeak_line: int | None = Field(default=None, ge=0, le=100, description="谷时命中线（%）")
    miss_bonus: float | None = Field(default=None, ge=0, le=40, description="连没中每次加成（%）")
    miss_bonus_cap: float | None = Field(default=None, ge=0, le=40, description="连没中加成上限（%）")
    idle_short_minutes: int | None = Field(default=None, ge=0, le=1440, description="短空闲阈值（分钟）")
    idle_long_minutes: int | None = Field(default=None, ge=1, le=10080, description="长空闲阈值（分钟）")
    idle_short_factor: float | None = Field(default=None, ge=0, le=1, description="短空闲命中线乘数")
    idle_long_factor: float | None = Field(default=None, ge=1, le=10, description="长空闲命中线乘数")
class ProactiveConfigRequest(BaseModel):
    threshold: float | None = None
    max_daily: int | None = None
    min_interval_minutes: int | None = None
    cooldown_after_reply_minutes: int | None = None
    quiet_hours_start: int | None = Field(default=None, ge=0, le=23, description="免打扰开始小时")
    quiet_hours_end: int | None = Field(default=None, ge=0, le=23, description="免打扰结束小时")
    reply_mode: str | None = Field(
        default=None, pattern="^(immersive|novel)$",
        description="immersive=沉浸式真人聊天（不写动作神态）；novel=小说式（带动作神态）",
    )
    llm_proactive_enabled: bool | None = Field(default=None, description="是否启用 LLM 主动决策")
    llm_proactive_style_hint: str | None = Field(default=None, max_length=200, description="主动消息风格提示")
    llm_proactive_intensity: str | None = Field(
        default=None, pattern="^(low|normal|high)$",
        description="控制台力度提示：low/normal/high（注入 LLM，非硬闸）",
    )
    llm_proactive_respect_quiet: bool | None = Field(default=None, description="是否将免打扰时段写入 prompt 供 LLM 遵守")
    llm_proactive_character_hint: str | None = Field(default=None, max_length=200, description="角色补充提示")
    llm_proactive_jitter_seconds: int | None = Field(
        default=None, ge=0, le=900,
        description="主动等待窗随机抖动上限（秒）；0=关闭（T-4 仿真人机制）",
    )
    dice_gate: DiceGateConfigRequest | None = Field(
        default=None, description="骰子闸 partial merge（10 键，缺省=不改）",
    )
class ToolToggleRequest(BaseModel):
    enabled: bool
class TopicStateConfigRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    enabled: bool | None = Field(default=None, description="话题状态机总开关")
    llm_judge_enabled: bool | None = Field(default=None, description="稀疏 LLM 判定开关（每 4 轮一次）")
    judge_every_turns: int | None = Field(default=None, ge=4, le=4, description="Q1 固化：每 4 轮判定一次")
    daily_llm_budget: int | None = Field(default=None, ge=0, le=0, description="Q5 固化：0=不设每日 LLM 上限")
    active_cap: int | None = Field(default=None, ge=1, le=3, description="Q6：并行 active 上限 1..3")
    retention_days: int | None = Field(default=None, ge=7, le=7, description="Q4 固化：全部状态保留 7 天")
    recall_after_hours: int | None = Field(default=None, ge=6, le=168, description="Q3：parked 复提间隔下限 6 小时")
    recall_max: int | None = Field(default=None, ge=1, le=2, description="Q3：单次最多复提 2 条")
    park_idle_hours: int | None = Field(default=None, ge=6, le=6, description="状态机固化：6 小时无活动转 parked")
    switch_theta1: float | None = Field(default=None, ge=0.0, le=1.0, description="接续判定阈值 θ1")
    switch_theta2: float | None = Field(default=None, ge=0.0, le=1.0, description="复提判定阈值 θ2（不得小于 θ1）")
def _is_sensitive_config_key(key: str) -> bool:
    normalized = key.lower()
    return normalized in SENSITIVE_FIELDS or normalized.endswith(SENSITIVE_SUFFIXES)
def _sanitize_config(value):
    if isinstance(value, dict):
        return {
            key: "****" if _is_sensitive_config_key(key) else _sanitize_config(item)
            for key, item in value.items()
        }
    if isinstance(value, list):
        return [_sanitize_config(item) for item in value]
    return value
