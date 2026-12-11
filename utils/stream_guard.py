from __future__ import annotations

import logging
import re
from collections.abc import Callable
from pathlib import Path
from typing import Any

from utils.outbound_quality import (
    is_repeated_fragment,
    strip_repeated_template_fragment,
)
from utils.project_paths import project_path
from utils.prompt_sanitize import (
    _ATTRIBUTION_FLIP_RE,
    _META_MEMORY_RE,
    _RECIPROCAL_QUESTION_RE,
    _SURVEY_QUESTION_RE,
    _TIME_WORD_AGE_THRESHOLD_SECONDS,
    SENTENCE_TERMINATORS,
    _guard_log,
    _history_gap_note_re,
    _recalibrate_time_words,
    _strip_attribution_flip,
    _strip_immersive_stage_directions,
    _strip_meta_memory_talk,
    _strip_system_markers,
    _strip_verbatim_echo,
    strip_emoji_echo,
    strip_format_noise,
    strip_time_prefixes,
)

logger = logging.getLogger("stream_guard")
DEFAULT_SOFT_FLUSH_CHARS = 24
_SOFT_BOUNDARY_CHARS = "，,；;：:、 \t"
_OTHER_LABEL_RE = re.compile(r"^(?:用户|User|Human|对方)\s*[:：]", re.IGNORECASE)
_OWN_LABELS = ("助手", "Assistant", "AI", "角色", "我")
def _own_label_re(character_name: str = "") -> re.Pattern[str]:
    labels = list(_OWN_LABELS)
    if character_name:
        labels.append(character_name)
    return re.compile(
        r"^(?:" + "|".join(re.escape(x) for x in labels) + r")\s*[:：]\s*",
        re.IGNORECASE,
    )
STREAM_MODE_TRUE = "true"
STREAM_MODE_BUFFERED = "buffered"
STREAM_MODES = (STREAM_MODE_TRUE, STREAM_MODE_BUFFERED)
DEFAULT_STREAM_MODE = STREAM_MODE_TRUE
_CONFIG_PATH: Path | None = project_path("config", "system.yaml")
def _normalize_mode(value: Any) -> str | None:
    if isinstance(value, bool):
        return STREAM_MODE_TRUE if value else STREAM_MODE_BUFFERED
    text = str(value or "").strip().lower()
    if not text:
        return None
    if text in ("1", "yes", "on", "stream", "realtime"):
        return STREAM_MODE_TRUE
    if text in ("0", "no", "off", "buffer", "buffered"):
        return STREAM_MODE_BUFFERED
    return text if text in STREAM_MODES else None
def _mode_from_config_manager(config_manager: Any) -> str | None:
    getter = getattr(config_manager, "get_config_dict", None)
    if not callable(getter):
        return None
    try:
        data = getter(resolve_env=False) or {}
    except TypeError:
        try:
            data = getter() or {}
        except Exception:  # noqa: BLE001
            return None
    except Exception:  # noqa: BLE001
        return None
    chat = data.get("chat") if isinstance(data, dict) else None
    if isinstance(chat, dict):
        return _normalize_mode(chat.get("stream_mode"))
    return None
def _mode_from_yaml(path: Path | None) -> str | None:
    if path is None:
        return None
    try:
        import yaml
        with open(path, encoding="utf-8") as f:
            raw = yaml.safe_load(f) or {}
    except Exception:  # noqa: BLE001
        return None
    chat = raw.get("chat") if isinstance(raw, dict) else None
    if isinstance(chat, dict):
        return _normalize_mode(chat.get("stream_mode"))
    return None
def read_stream_mode(config_manager: Any = None) -> str:
    mode = _mode_from_config_manager(config_manager)
    if mode is None:
        mode = _mode_from_yaml(_CONFIG_PATH)
    return mode or DEFAULT_STREAM_MODE
def true_streaming_enabled(config_manager: Any = None) -> bool:
    return read_stream_mode(config_manager) == STREAM_MODE_TRUE
def _degenerate_name_forms(character_name: str) -> tuple[str, ...]:
    name = str(character_name or "").strip()
    if not name:
        return ()
    return (name, name + "。", name + "！", name + "!")
def _split_fragments(text: str) -> tuple[list[str], bool]:
    out: list[str] = []
    start = 0
    depth = 0
    star_open = False
    for i, ch in enumerate(text):
        if ch in "（(":
            depth += 1
        elif ch in "）)":
            depth = max(0, depth - 1)
        elif ch == "*":
            star_open = not star_open
        if ch in SENTENCE_TERMINATORS and depth == 0 and not star_open:
            out.append(text[start:i + 1])
            start = i + 1
    closed = start >= len(text)
    if not closed:
        out.append(text[start:])
    return out, closed
class IncrementalReplyGuard:
    def __init__(
        self,
        *,
        user_msg: Any = "",
        character_name: str = "",
        reply_mode: str = "",
        last_turn_age_seconds: float | None = None,
        legal: str = "你",
        forbidden: frozenset[str] | set[str] = frozenset(),
        safety_check: Callable[[str], str | None] | None = None,
        soft_flush_chars: int = DEFAULT_SOFT_FLUSH_CHARS,
        recent_assistant_messages: list[str] | tuple[str, ...] | None = None,
    ) -> None:
        self.user_msg = str(user_msg or "")
        self.character_name = str(character_name or "").strip()
        self.reply_mode = str(reply_mode or "")
        self.last_turn_age_seconds = last_turn_age_seconds
        self.legal = str(legal or "你")
        self.forbidden = frozenset(t for t in (forbidden or ()) if t)
        self._safety_check = safety_check
        self._soft_flush_chars = max(1, int(soft_flush_chars))
        self.recent_assistant_messages: tuple[str, ...] = tuple(
            str(t).strip() for t in (recent_assistant_messages or ()) if str(t).strip()
        )
        self._pending = ""
        self._held = ""
        self._emitted = ""
        self._raw_text = ""
        self._received = False
        self._at_line_start = True
        self._first_line_open = True
        self._own_label = _own_label_re(self.character_name)
        self._time_gate = (
            last_turn_age_seconds is not None
            and float(last_turn_age_seconds) > _TIME_WORD_AGE_THRESHOLD_SECONDS
        )
        self.stop_requested = False
        self.safety_replacement: str | None = None
    @property
    def emitted_text(self) -> str:
        return self._emitted
    @property
    def raw_text(self) -> str:
        return self._raw_text
    def has_received(self) -> bool:
        return self._received or bool(self._pending) or bool(self._held)
    def feed(self, chunk: str) -> list[str]:
        text = str(chunk or "")
        if not text or self.stop_requested:
            return []
        self._received = True
        self._raw_text += text
        self._pending += text
        released: list[str] = []
        while True:
            pieces, closed = _split_fragments(self._pending)
            complete = pieces if closed else pieces[:-1]
            if not complete:
                break
            self._pending = "" if closed else pieces[-1]
            for fragment in complete:
                released.extend(self._process(fragment))
                if self.stop_requested:
                    self._pending = ""
                    return released
            if closed:
                break
        soft = self._soft_flush()
        if soft:
            released.extend(self._process(soft))
        return released
    def finish(self) -> str:
        if self.stop_requested:
            self._pending = ""
            self._held = ""
            return ""
        remainder = self._held + self._pending
        self._held = ""
        self._pending = ""
        return remainder
    def _soft_flush(self) -> str:
        pending = self._pending
        if len(pending) < self._soft_flush_chars:
            return ""
        if self._unsafe_to_split(pending):
            return ""
        cut = -1
        for idx in range(min(len(pending), self._soft_flush_chars * 2) - 1, 0, -1):
            if pending[idx] in _SOFT_BOUNDARY_CHARS:
                cut = idx
                break
        if cut <= 0:
            return ""
        fragment = pending[: cut + 1]
        self._pending = pending[cut + 1:]
        return fragment
    def _unsafe_to_split(self, text: str) -> bool:
        from llm_provider.multi_provider_gateway import _is_error_reply
        from utils.prompt_sanitize import _is_extra_error_sentinel
        if _is_extra_error_sentinel(text) or _is_error_reply(text):
            return True
        if text.count("（") != text.count("）") or text.count("(") != text.count(")"):
            return True
        if (
            _META_MEMORY_RE.search(text)
            or _SURVEY_QUESTION_RE.search(text)
            or _RECIPROCAL_QUESTION_RE.search(text)
            or _ATTRIBUTION_FLIP_RE.search(text)
        ):
            return True
        if text.count("**") % 2 == 1:
            return True
        from my_character.consistency_checker import _HARD_AI_MARKERS
        if any(marker in text for marker in _HARD_AI_MARKERS):
            return True
        if not self._emitted:
            from utils.prompt_sanitize import _normalize_for_echo
            cur = _normalize_for_echo(text)
            user = _normalize_for_echo(self.user_msg)
            if cur and user and (user.startswith(cur) or cur.startswith(user)):
                return True
        return False
    def _process(self, fragment: str) -> list[str]:
        if not fragment:
            return []
        at_line_start = self._at_line_start
        is_first_line = self._first_line_open
        self._at_line_start = bool(fragment.endswith("\n"))
        if "\n" in fragment:
            self._first_line_open = False
        tail_nl = "\n" if fragment.endswith("\n") else ""
        if not fragment.strip():
            if self._held:
                self._held += "\n"
                return []
            if not self._emitted:
                return []
            self._emitted += "\n"
            return ["\n"]
        s = fragment
        if at_line_start:
            s = strip_time_prefixes(s)
            if _OTHER_LABEL_RE.match(s):
                _guard_log("speaker_label", fragment, "")
                return []
            while True:
                stripped = self._own_label.sub("", s, count=1)
                if stripped == s:
                    break
                s = stripped
            if not s.strip():
                _guard_log("speaker_label", fragment, "")
                return []
        before = s
        s = (
            _strip_system_markers(s)
            if at_line_start
            else _history_gap_note_re().sub("", s)
        )
        _guard_log("system_marker", before, s)
        if not s.strip():
            return []
        before = s
        s = _strip_immersive_stage_directions(s, self.reply_mode)
        _guard_log("immersive_stage_direction", before, s)
        if not s.strip():
            return []
        before = s
        s = strip_format_noise(s)
        _guard_log("format_noise", before, s)
        if not s.strip():
            return []
        if is_first_line:
            before = s
            s = _strip_verbatim_echo(s, self.user_msg)
            _guard_log("verbatim_echo", before, s)
            if not s.strip():
                return []
        if self._time_gate:
            s = self._recalibrate_with_left_context(s)
        before = s
        s = _strip_meta_memory_talk(s)
        _guard_log("meta_memory_talk", before, s)
        if not s.strip():
            return []
        before = s
        s = _strip_attribution_flip(s)
        _guard_log("attribution_flip", before, s)
        if not s.strip():
            return []
        if self.recent_assistant_messages:
            before = s
            s = strip_repeated_template_fragment(s, self.recent_assistant_messages)
            _guard_log("template_repeat", before, s)
            if not s.strip():
                return []
            candidates = list(self.recent_assistant_messages)
            if self._emitted:
                candidates.append(self._emitted)
            if is_repeated_fragment(s, candidates):
                _guard_log("history_repeat", s, "")
                return []
        s, stopped = self._truncate_reciprocal(s)
        if stopped:
            self.stop_requested = True
        if not s.strip():
            return []
        if not self._emitted:
            before = s
            s = strip_emoji_echo(s, self.user_msg)
            _guard_log("emoji_echo", before, s)
            if not s.strip():
                return []
        if not self._emitted:
            forms = _degenerate_name_forms(self.character_name)
            if forms and s in forms:
                self._held += s + tail_nl
                return []
        s = self._strip_self_as_ai(s)
        if not s.strip():
            return []
        before = s
        s = self._strip_vocatives(s)
        _guard_log("forbidden_vocative", before, s)
        if not s.strip():
            return []
        if self._safety_check is not None:
            replacement = self._safety_check(s)
            if replacement is not None:
                self.safety_replacement = replacement
                self.stop_requested = True
                return []
        from llm_provider.multi_provider_gateway import _is_error_reply
        from utils.prompt_sanitize import _is_extra_error_sentinel
        if not self._emitted and (_is_error_reply(s) or _is_extra_error_sentinel(s)):
            self._held += s + tail_nl
            return []
        if self._held:
            s = self._held + s
            self._held = ""
        if tail_nl and not s.endswith("\n"):
            s += tail_nl
        self._emitted += s
        return [s]
    def _recalibrate_with_left_context(self, text: str) -> str:
        prefix = self._emitted
        if not prefix:
            return _recalibrate_time_words(text)
        combined = _recalibrate_time_words(prefix + text)
        if combined.startswith(prefix):
            return combined[len(prefix):]
        return _recalibrate_time_words(text)
    def _truncate_reciprocal(self, text: str) -> tuple[str, bool]:
        user = self.user_msg.strip()
        if not text or not user:
            return text, False
        from utils.prompt_sanitize import _USER_QUESTION_RE
        if _USER_QUESTION_RE.search(user):
            return text, False
        m = _RECIPROCAL_QUESTION_RE.search(text)
        if not m:
            return text, False
        hit = text[m.start():m.end()].strip()
        if hit in {"你呢", "那呢", "可是你呢", "不过你呢"}:
            kept = [
                line
                for line in text.splitlines()
                if _RECIPROCAL_QUESTION_RE.fullmatch(line.strip() or "x") is None
            ]
            return "\n".join(kept).strip(), False
        head = text[: m.start()].rstrip(" \t，,；;、")
        _guard_log("ungrounded_reciprocal", text, head)
        return head.strip(), True
    def _strip_self_as_ai(self, text: str) -> str:
        try:
            from my_character.consistency_checker import (
                _HARD_AI_MARKERS,
                light_sanitize_hard_violation,
            )
        except Exception:  # noqa: BLE001
            return text
        if not any(marker in text for marker in _HARD_AI_MARKERS):
            return text
        cleaned = light_sanitize_hard_violation(text)
        _guard_log("self_as_ai", text, cleaned)
        return cleaned
    def _strip_vocatives(self, text: str) -> str:
        if not self.forbidden:
            return text
        if not any(tok in text for tok in self.forbidden):
            return text
        from utils.address_terms import strip_forbidden_vocatives
        stripped = strip_forbidden_vocatives(text, self.legal, self.forbidden)
        if not stripped and len(text.strip()) < 2:
            return "" if text.strip() in self.forbidden else text
        return stripped or text
def build_safety_check(safety: Any) -> Callable[[str], str | None] | None:
    if safety is None:
        return None
    def _check(text: str) -> str | None:
        try:
            result = safety.check_output(text)
        except Exception:  # noqa: BLE001
            return None
        if getattr(result, "is_safe", True):
            return None
        try:
            return safety.safe_alternative(result.category)
        except Exception:  # noqa: BLE001
            return None
    return _check
__all__ = [
    "DEFAULT_SOFT_FLUSH_CHARS",
    "DEFAULT_STREAM_MODE",
    "IncrementalReplyGuard",
    "STREAM_MODES",
    "STREAM_MODE_BUFFERED",
    "STREAM_MODE_TRUE",
    "build_safety_check",
    "read_stream_mode",
    "true_streaming_enabled",
]
