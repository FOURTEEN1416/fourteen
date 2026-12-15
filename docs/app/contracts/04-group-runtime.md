# 04 · 群聊：不是导演，是她们自己想不想说

> 用户裁决（2026-12-13）：群聊机制**不应是导演模式**。几个 AI 角色发自内心地交流，只是对话对象从「人」变成「人 + AI」。
> 这条契约是硬约束：生产路径**禁止**任何中心选人函数。

## 1. 模型

每一轮，**每个角色**独立地：

1. `appraise(event)` —— 用自己的人格/记忆/关系/状态读懂这句话对她意味着什么；
2. `want_to_speak(event)` —— 算 `impulse`；
3. `decide()` —— `speak` / `decline` / `silent`（低能量可以「想接但不说」）；
4. 若获准 → `compose()` —— 用自己的 LLM 上下文写一句；若拒绝 → 留下 `later_intent`（稍后想说的话题）。

一轮只有**一个**发言者，说完后所有人的 `impulse` 因这句话**重新计算**，进入下一轮。`maxTurns` 兜底防无限对话。

## 2. `impulse` 公式（`group_runtime/drive.py` 唯一实现）

```text
impulse =
    w_addr  * addressed           # 被点名/@ = 100，被「她」指代 = 60，否则 0
  + w_rel   * relevance           # 0..40  与我的章节/专业/记忆/在意的事相关
  + w_ton   * relation            # -30..30 对说话者的亲近(+) / 张力(-)
  + w_mood  * mood_term           # -20..20 当前心情（差心情更容易冷一句或不想说）
  + w_trait * personality         # -15..15 玩心/温度/冷感/表达欲（人格常量 + 章节漂移）
  + w_rand  * randomness          # 0..15  真随机（secrets.randbelow）
  + w_sil   * silence             # -20..0 刚说过/正在忙/低能量/刚被无视
```

- 权重默认 `w_addr=1.0, w_rel=1.0, w_ton=1.0, w_mood=0.8, w_trait=0.9, w_rand=0.5, w_sil=1.0`，可在 `world` 角色 traits 上微调；**不在生产路径按房间写死**。
- `impulse >= threshold(默认 62)` 才有资格；**不按人数截断**——一轮只出一人，但可以连续多个角色轮流说。
- `decline` 概率 = `clamp(0.08 + silence_penalty, 0, 0.7)`：低能量、刚被无视、正在忙 → 更容易拒绝。
- 全员低于阈值时的兜底：若触发来自**用户**且文本非空，强制由 `impulse` 最高者接一句（反死群兜底，避免用户对着空气等）；只有触发来自**系统/角色**时才允许输出 `silence`，不硬凑台词。

## 3. `compose()` 的上下文（每个角色各一份，互不相同）

```text
[她自己的人格卡]              config/characters/<cid>.json 的人格段
[她此刻的状态]                world.state：loc / act / mood / energy / needs / chapter
[她对这个群的看法]            群名、成员、她对每个成员的有向关系边
[群共享 transcript 最近 N 条]  group transcript（含谁说了什么、谁没说话）
[她自己的私人记忆]            scope=character:<uid>:<cid>，含「我在这个群说过什么」
[她对这个群共享记忆]          scope=group:<uid>:<room_id>
[刚刚发生了什么]              当前触发事件 + cause/effect
[她为什么现在说]              impulse 的各项分解（自然语言化，如「你点了我，而且这事我正憋着」）
```

**禁止**注入：导演指令、发言配额、「本轮你是发言人」、其他人的私聊记忆。

## 4. 数据结构（权威定义见 `group_runtime/models.py`）

```python
@dataclass(frozen=True)
class GroupEvent:
    id: str                  # evt_<ulid-ish>
    room_id: str
    ts: int                  # epoch seconds
    sender_id: str           # "user:1" | "character:shisi" | "system"
    text: str
    mentions: tuple[str, ...]           # character_id 列表
    reply_to: str | None
    visibility: str = "group"           # group | private_note
    impulse: float | None = None        # 仅角色发言事件记录，用于回放

@dataclass
class Participant:
    character_id: str
    private_scope: str
    relations: dict[str, RelationEdge]  # to_character_id -> edge
    last_spoke_at: int
    cooldown_until: int
    later_intent: str | None

@dataclass(frozen=True)
class Consideration:
    character_id: str
    impulse: float
    parts: dict[str, float]     # 分解，用于 UI 与回放
    decided: str                # speak | decline | silent
    reason: str
```

## 5. 运行时状态机（`group_runtime/runtime.py`）

```text
on_user_event(evt)
  → append transcript
  → for round in 1..maxTurns(默认 3):
       considerations = await gather(*(p.want_to_speak(evt) for p in participants))   # 并发
       winner = argmax(impulse) 过滤 threshold 与 cooldown
       if winner is None: emit silence; break
       if winner.decide() != "speak": emit consider(declined); winner.cooldown(短); continue(不计入发言)
       text = await winner.compose(evt)      # 自己的 LLM 上下文
       if not text.strip(): continue
       new_evt = GroupEvent(sender=winner, ...)
       append transcript; fan-out 记忆写入（各自作用域）
       emit speech_end
       evt = new_evt                          # 下一轮由这句话触发
```

- `cooldown`：同一角色两次发言至少间隔 `2` 轮或 `8s`（取先满足）；`maxTurns` 后强制停。
- 并发：`consider` 用 `asyncio.gather`；`compose` 串行（一轮只有一人）。
- 超时：单个 `consider` ≤ 3s（纯本地计算，不应超）；`compose` ≤ 25s，超时该轮作废并 `decide=decline`，不阻塞其他人。
- 队列：同一 `room_id` 串行，深度 ≤ 4。

## 6. 验收（缺一不可）

1. 同一句「周末吃什么」连续 5 次，发言者顺序**不完全相同**（`randomness` 与状态必须起作用）。
2. 可能只有一个人说，可能两个角色互相聊 2–3 轮用户不插话；0 人说（`silence`）仅适用于系统/角色触发的轮次，用户触发且文本非空时由反死群兜底保证至少一人接话。
3. 被 @ 的角色**不一定**回复；不回复时她的 `later_intent` 在下一轮或更晚被兑现。
4. 每个角色群聊后记忆里是**不同的**「我说了什么 / 谁对我说了什么」。
5. 代码里搜不到 `pickRepliers` / `select_speakers` / `director` / `assign_speaker`；有即为失败。
6. 说话的角色能解释「为什么是我」：`Consideration.parts` 与 `reason` 可回放。

## 7. 与单聊、iLink 的边界

- 群聊只在 App 内；**不写 iLink**（iLink 是一对一通道，D16）。
- 群聊事件进入每个角色的**情景记忆**（`source=group`），并更新她对其他成员的关系边（`shared +1`）。
- 群聊不影响用户与该角色的单聊阈值，也不改变「当前她」。

## 8. 群出生

```http
POST /api/app/v1/groups {"name":"她们","member_ids":["shisi","linjian","alan"]}
→ {"room_id":"g_7f3a","name":"她们","member_ids":[...],"created_at":...}
```

- 成员 2–6 人，必须都在该用户可见的角色集合内（否则 404 `APP_CHARACTER_NOT_FOUND`）。
- 建群即写入一条 `system` 事件「你们三个在一个群里了」，随后可 `POST /simulate` 让她们自己开口（0 轮用户介入也能有内容）。
