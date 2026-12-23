"""群聊运行时状态机（契约 04 §5）。

- consider 用 asyncio.gather 并发；compose 串行（一轮一人）。
- 一轮只出一人；说完把这句作为新事件递归进下一轮；maxTurns 兜底。
- 没有中心选人：每个角色独立 consider，winner 只是 impulse 最高且达标者。
"""

from __future__ import annotations

import asyncio
import logging
import re
import time
from collections.abc import AsyncIterator
from dataclasses import replace
from typing import Any

from group_runtime import compose, drive, room_store
from group_runtime import prompt as prompt_mod
from group_runtime.models import (
    DEFAULT_MAX_TURNS,
    Consideration,
    GroupEvent,
    Participant,
    RoomState,
    new_event_id,
    now_ts,
)

try:  # 与单聊共用同一套确定性风格引擎；缺失时退回原文本，不阻塞群聊。
    from api.app_v1.style import plan_bubbles as _plan_bubbles
    from api.app_v1.style import strip_meta as _strip_meta
except Exception:  # pragma: no cover - 只用 import 环境异常兜底
    _plan_bubbles = None  # type: ignore[assignment]
    _strip_meta = None  # type: ignore[assignment]

logger = logging.getLogger("group_runtime.runtime")

_MENTION_RE = re.compile(r"@([A-Za-z0-9_一-龥]{1,20})")
_COMPOSE_TIMEOUT = 25.0
_CONSIDER_TIMEOUT = 3.0


class _DeltaBatcher:
    """群流 token 无损合批器：按字符阈值/短句标点/最大等待时间切批。"""

    def __init__(self, max_chars: int = 18, max_wait: float = 0.15) -> None:
        self._max_chars = max_chars
        self._max_wait = max_wait
        self._buf: list[str] = []
        self._chars = 0
        self._since = time.monotonic()

    def add(self, delta: str) -> str:
        self._buf.append(delta)
        self._chars += len(delta)
        last = self._buf[-1]
        if (
            self._chars >= self._max_chars
            or (last.endswith(("\n", "。", "！", "？", "!", "?")) and self._chars >= 6)
            or time.monotonic() - self._since >= self._max_wait
        ):
            return self.flush()
        return ""

    def flush(self) -> str:
        if not self._buf:
            return ""
        piece = "".join(self._buf)
        self._buf.clear()
        self._chars = 0
        self._since = time.monotonic()
        return piece


def _parse_mentions(text: str, members: list[str], name_map: dict[str, str]) -> tuple[str, ...]:
    out: list[str] = []
    for tok in _MENTION_RE.findall(text or ""):
        if tok in members:
            out.append(tok)
        else:
            for cid, name in name_map.items():
                if name == tok and cid not in out:
                    out.append(cid)
    return tuple(dict.fromkeys(out))


def _fake_chunks(text: str, size: int = 2) -> list[str]:
    text = text or ""
    return [text[i : i + size] for i in range(0, len(text), size)] or []


class GroupRuntime:
    def __init__(
        self,
        *,
        user_id: int,
        state: RoomState,
        store: room_store.GroupStore,
        llm: Any = None,
        max_turns: int = DEFAULT_MAX_TURNS,
    ) -> None:
        self.user_id = user_id
        self.state = state
        self.store = store
        self.llm = llm
        self.max_turns = max_turns
        self.participants: list[Participant] = []
        self.events: list[GroupEvent] = []
        self.pending_addressed: set[str] = set()
        self.last_spoke_round: dict[str, int] = {}
        self._cards: dict[str, dict[str, Any]] = {}
        self._name_map: dict[str, str] = {}

    @classmethod
    async def load(
        cls,
        user_id: int,
        room_id: str,
        store: room_store.GroupStore,
        llm: Any = None,
        max_turns: int = DEFAULT_MAX_TURNS,
    ) -> GroupRuntime:
        state = store.get_room(user_id, room_id)
        if state is None:
            raise ValueError("ROOM_NOT_FOUND")
        rt = cls(user_id=user_id, state=state, store=store, llm=llm, max_turns=max_turns)
        rt.participants = store.load_participants(user_id, room_id)
        existing = {p.character_id for p in rt.participants}
        for member in state.members:
            if member not in existing:
                p = Participant(
                    character_id=member,
                    private_scope=f"character:{user_id}:{member}",
                    relations={},
                )
                rt.participants.append(p)
                store.upsert_participant(user_id, room_id, p)
        rt.events = store.load_events(user_id, room_id, limit=200)
        # 轮次冷却只在一次回复链内生效；跨消息由 cooldown_until（秒）控制。
        # 否则上一轮说过话的人会被永久卡在 round 1。
        rt.last_spoke_round = {p.character_id: -999 for p in rt.participants}
        rt._load_static()
        return rt

    def _load_static(self) -> None:
        self._cards = {cid: prompt_mod.load_card(cid) for cid in self.state.members}
        self._name_map = {
            cid: prompt_mod.display_name(cid, self._cards.get(cid, {}))
            for cid in self.state.members
        }

    # ── 内部辅助 ───────────────────────────────────────────────────

    def _append(self, evt: GroupEvent) -> None:
        self.store.append_event(self.user_id, evt)
        self.events.append(evt)
        self.state.last_event_id = evt.id
        self.state.last_event_ts = evt.ts
        self.store.upsert_room(self.state)

    def _world_mood(self) -> dict[str, float]:
        mood: dict[str, float] = {}
        try:
            from world import service as ws

            for cid in self.state.members:
                try:
                    mood[cid] = float(ws.state_of(self.user_id, cid).mood)
                except Exception:  # noqa: BLE001
                    mood[cid] = 0.0
        except ImportError:
            pass
        return mood

    def _memory_text(self, cid: str, query: str) -> str:
        try:
            from memory_bridge import context_block  # type: ignore

            return str(
                context_block(
                    self.user_id,
                    cid,
                    query,
                    group_id=self.state.room_id,
                    max_chars=600,
                )
                or ""
            )
        except ImportError:
            return ""
        except Exception:  # noqa: BLE001
            return ""

    def _build_context(self, round_no: int, trigger: GroupEvent) -> drive.ConsiderContext:
        return drive.ConsiderContext(
            user_id=self.user_id,
            name_map=dict(self._name_map),
            cards=self._cards,
            memory_text="",
            world_mood=self._world_mood(),
            pending_addressed=set(self.pending_addressed),
            last_spoke_round=dict(self.last_spoke_round),
            round_no=round_no,
        )

    def _not_cooled(self, p: Participant, now: int, round_no: int) -> bool:
        if now < p.cooldown_until:
            return False
        return (round_no - self.last_spoke_round.get(p.character_id, -999)) >= 2

    def _write_memory(self, evt: GroupEvent, p: Participant) -> None:
        try:
            from memory_bridge import write_event_memory  # type: ignore
        except ImportError:
            return
        try:
            write_event_memory(self.user_id, evt, scope=p.private_scope)
            write_event_memory(
                self.user_id,
                evt,
                scope=f"group:{self.user_id}:{self.state.room_id}",
            )
        except Exception as exc:  # noqa: BLE001
            logger.debug("记忆写入失败: %s", exc)

    def _write_world(self, evt: GroupEvent, participant: Participant | None) -> None:
        """群聊消息回写世界账本（按 sender/成员 character_id 映射，不跨角色串写）。

        - 用户消息：被 @ 的成员优先；未 @ 时落到全体成员账本；
        - 角色发言：只回写到发言人自己的账本；
        - 角色为空 / 不在成员列表：安全跳过并记日志，不写错角色；
        - 任一目标失败只记 debug，绝不阻断群聊回复；turn_id 幂等去重。
        """
        try:
            from world import service as ws
        except ImportError:
            return

        if evt.sender_id == "system":
            return
        if evt.is_character:
            targets = [evt.character_id] if evt.character_id else []
            trigger_text = ""
        else:
            targets = list(evt.mentions) or list(self.state.members)
            trigger_text = evt.text

        members = set(self.state.members)
        for cid in targets:
            cid = str(cid or "").strip()
            if not cid or cid not in members:
                logger.debug("世界账本回写跳过：角色 %r 不在群成员内", cid)
                continue
            try:
                if evt.is_character:
                    ws.apply_group_speech(
                        self.user_id,
                        cid,
                        evt.text,
                        trigger_text=trigger_text,
                        turn_id=evt.id,
                        room_id=self.state.room_id,
                    )
                else:
                    ws.apply_user_message(
                        self.user_id,
                        cid,
                        evt.text,
                        turn_id=evt.id,
                        room_id=self.state.room_id,
                    )
            except Exception as exc:  # noqa: BLE001 —— 回写失败不阻断回复
                logger.debug("世界账本回写跳过（角色 %s）: %s", cid, exc)

    # ── 主循环 ───────────────────────────────────────────────────

    async def run(
        self,
        trigger: GroupEvent,
        *,
        ack_event_id: str = "",
        client_msg_id: str = "",
    ) -> AsyncIterator[dict[str, Any]]:
        now = now_ts()
        yield {
            "type": "ack",
            "room_id": self.state.room_id,
            "event_id": ack_event_id or trigger.id,
            "client_msg_id": client_msg_id,
        }

        # 触发事件（用户消息 / 上一条角色发言）先回写世界账本；失败不阻断后续流程。
        self._write_world(trigger, None)

        spoke_total = 0
        rounds = 0
        evt = trigger

        for round_no in range(1, self.max_turns + 1):
            yield {"type": "round_start", "round": round_no}

            ctx = self._build_context(round_no, evt)
            coros = [drive.consider(p, evt, ctx, now) for p in self.participants]
            settled = await asyncio.gather(*coros, return_exceptions=True)

            considerations: list[Consideration] = []
            for p, res in zip(self.participants, settled, strict=True):
                if isinstance(res, Consideration):
                    considerations.append(res)
                else:
                    considerations.append(
                        Consideration(
                            character_id=p.character_id,
                            impulse=0.0,
                            parts={},
                            decided="silent",
                            reason="判断出错，默认沉默",
                        )
                    )

            for c in considerations:
                yield {"type": "consider", **c.as_dict()}

            eligible = [
                c
                for c in considerations
                if c.decided == "speak"
                and self._not_cooled(
                    next(pp for pp in self.participants if pp.character_id == c.character_id),
                    now,
                    round_no,
                )
            ]

            if not eligible:
                # 用户直接在群里发问时，总得有人接一句；否则体验像"死群"。
                # 只补一个最想说话的人，不改变"没有导演"的其余判断。
                text = (evt.text or "").strip()
                # 只要用户真的说了话，就必须有人接住。群聊不是论坛，
                # 让用户对着空气等 30 秒，比多回一句更伤体验。
                if not evt.is_character and text:
                    candidates = [
                        c
                        for c in considerations
                        if self._not_cooled(
                            next(pp for pp in self.participants if pp.character_id == c.character_id),
                            now,
                            round_no,
                        )
                    ]
                    # 全员冷却时也至少捞一个人回来，避免"刚说完就死群"。
                    if not candidates:
                        candidates = list(considerations)
                    if candidates:
                        forced = max(candidates, key=lambda c: c.impulse)
                        forced = replace(
                            forced,
                            decided="speak",
                            reason=f"{forced.reason}；总得有人接一句",
                        )
                        eligible = [forced]

            if not eligible:
                yield {"type": "silence", "rounds": rounds, "reason": "all_below_threshold"}
                break

            winner_c = max(eligible, key=lambda c: c.impulse)
            winner = next(p for p in self.participants if p.character_id == winner_c.character_id)

            quoted = None
            if evt.reply_to:
                quoted = next(
                    (e for e in self.events if str(e.id) == str(evt.reply_to)),
                    None,
                )
                if quoted is None:
                    # 被引的那句可能在 200 条窗口外，单独捞一次
                    try:
                        quoted = self.store.get_event(
                            self.user_id, self.state.room_id, str(evt.reply_to)
                        )
                    except Exception:  # noqa: BLE001 —— 取不到就当没引用，不阻塞回复
                        quoted = None

            system_prompt, query = compose.build_prompt(
                user_id=self.user_id,
                room_id=self.state.room_id,
                participant=winner,
                members=self.state.members,
                name_map=self._name_map,
                cards=self._cards,
                events=self.events,
                trigger=evt,
                consideration=winner_c,
                quoted=quoted,
            )

            event_id = new_event_id()
            yield {"type": "speech_start", "event_id": event_id, "character_id": winner.character_id}

            chunks: list[str] = []
            # 群流按字符量/标点/时间窗无损合批，避免上游逐字 delta 触发前端逐 token setState；
            # 拼回的 delta 与原流逐字完全一致，正文仍以 speech_end 清洗后文本为准。
            batcher = _DeltaBatcher()

            if self.llm is not None and hasattr(self.llm, "chat_stream"):
                try:
                    async for delta in self.llm.chat_stream(
                        query=query,
                        system_prompt=system_prompt,
                        messages=[],
                    ):
                        if delta:
                            chunks.append(delta)
                            merged = batcher.add(delta)
                            if merged:
                                yield {
                                    "type": "token",
                                    "event_id": event_id,
                                    "character_id": winner.character_id,
                                    "delta": merged,
                                }
                except Exception as exc:  # noqa: BLE001
                    logger.debug("chat_stream 失败: %s", exc)
            elif self.llm is not None:
                try:
                    text = await self.llm.chat(
                        query=query,
                        system_prompt=system_prompt,
                        messages=[],
                    )
                    for chunk in _fake_chunks(text):
                        chunks.append(chunk)
                        merged = batcher.add(chunk)
                        if merged:
                            yield {
                                "type": "token",
                                "event_id": event_id,
                                "character_id": winner.character_id,
                                "delta": merged,
                            }
                except Exception as exc:  # noqa: BLE001
                    logger.debug("chat 失败: %s", exc)
            tail_piece = batcher.flush()
            if tail_piece:
                yield {
                    "type": "token",
                    "event_id": event_id,
                    "character_id": winner.character_id,
                    "delta": tail_piece,
                }

            text = "".join(chunks).strip()
            if text:
                # 多人会话同一套风格：去元话术 → 去标点 → 每人只说一句（≤45 字）。
                if _strip_meta is not None:
                    text = _strip_meta(text).strip()
                if text and _plan_bubbles is not None:
                    bubbles = _plan_bubbles(text, multi=True)
                    text = (bubbles[0] if bubbles else text).strip()
            if not text:
                yield {"type": "round_end", "round": round_no, "spoke": [], "silent": [], "declined": [winner.character_id]}
                continue

            mentions = _parse_mentions(text, self.state.members, self._name_map)
            new_evt = GroupEvent(
                id=event_id,
                room_id=self.state.room_id,
                ts=now,
                sender_id=f"character:{winner.character_id}",
                text=text,
                mentions=mentions,
                reply_to=evt.id,
                impulse=winner_c.impulse,
            )
            self._append(new_evt)
            self._write_memory(new_evt, winner)
            self._write_world(new_evt, winner)

            winner.last_spoke_at = now
            winner.cooldown_until = now + 8
            winner.spoke_count += 1
            self.last_spoke_round[winner.character_id] = round_no
            self.store.upsert_participant(self.user_id, self.state.room_id, winner)

            # 上一句说话者（角色）与 winner 的关系 shared +1
            if evt.is_character:
                edge = winner.relations.setdefault(evt.character_id, {"close": 0, "tension": 0, "shared": 0})
                if isinstance(edge, dict):
                    edge["shared"] = int(edge.get("shared", 0)) + 1
                self.store.upsert_participant(self.user_id, self.state.room_id, winner)

            self.pending_addressed = set(mentions)

            yield {
                "type": "speech_end",
                "event_id": event_id,
                "character_id": winner.character_id,
                "text": text,
                "ts": now,
                "mentions": list(mentions),
            }
            yield {
                "type": "round_end",
                "round": round_no,
                "spoke": [winner.character_id],
                "silent": [c.character_id for c in considerations if c.decided == "silent"],
                "declined": [c.character_id for c in considerations if c.decided == "decline"],
            }

            evt = new_evt
            rounds = round_no
            spoke_total += 1

        yield {
            "type": "done",
            "room_id": self.state.room_id,
            "rounds": rounds,
            "spoke_total": spoke_total,
        }
