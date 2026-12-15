# 05 · 世界：事件账本驱动一切

> 一句话：世界不是背景板，是一份 append-only 的事件账本；角色是账本的读者与作者。
> 顺序铁律：**先写事件 → 再改状态**。心情、精力、关系、记忆、话题都是投影。

## 1. 存储

| 项 | 值 |
|---|---|
| 文件 | `data/world/world.sqlite3`（WAL，`sqlite3` 直连，不用 ORM） |
| 作用域 | `user_id` 列，任何查询必须带 `WHERE user_id=?` |
| 表 | `world_event` / `world_state` / `world_relation` / `world_place` / `world_chapter` / `world_offline` |
| 时间 | 全部 epoch 秒；`day` 由 `Asia/Shanghai` 切分（复用 `utils.local_time.now_local`） |

```sql
CREATE TABLE world_event(
  id TEXT PRIMARY KEY,          -- evt_<32hex>
  user_id INTEGER NOT NULL,
  ts INTEGER NOT NULL,
  day TEXT NOT NULL,
  actors TEXT NOT NULL,         -- json ["character:shisi"]
  witnesses TEXT NOT NULL,      -- json
  loc TEXT NOT NULL,
  action TEXT NOT NULL,
  cause TEXT NOT NULL,
  effect TEXT NOT NULL,
  salience REAL NOT NULL,
  visibility TEXT NOT NULL,     -- private | shared | public
  source TEXT NOT NULL,         -- world | user | system | social
  character_id TEXT,            -- 视角归属（谁的账本），群事件为 NULL
  room_id TEXT                  -- 群事件归属
);
CREATE INDEX ix_evt_user_day ON world_event(user_id, day, ts DESC);
```

## 2. 事件生成（谁写账本）

| 来源 | `source` | 触发 | 例子 |
|---|---|---|---|
| 世界自己 | `world` | 时钟推进、日程节点、随机生活事件（有上限） | 「加班到十点，便利店只剩最后一个饭团」 |
| 用户 | `user` | 单聊一条消息、一次通话 | 「他说他今天很累」 |
| 系统 | `system` | 建群、换角色、章节推进 | 「你们三个在一个群里了」 |
| 社交 | `social` | 群聊里某个角色的发言 | 「十四说『行啊，几点』」 |

- 每条事件必须写 `cause` 与 `effect`（人话），否则不落库。
- `salience` 由 `world/appraisal.py` 计算（0..1）：涉及用户 +0.3、涉及关系变化 +0.2、情绪波动大 +0.2、重复事件 -0.3。
- `salience >= 0.55` 才写情景记忆；`>= 0.8` 才可能进长期记忆或主动复提。

## 3. 时钟（`world/clock.py`）

- `tick(user_id, character_id, now)`：按 `now` 补齐从 `last_settled_at` 到现在的事件。
- **离线结算**：离线 < 30 分钟 → 不生成；30 分钟–6 小时 → 至多 2 条；6–72 小时 → 至多 6 条（每天 ≤ 2）；> 72 小时 → 至多 10 条并生成一条「这段时间」摘要事件。
- 日程是约束不是台词：`plan` 给出 `loc/act` 区间；同一 `loc` 连续停留超过 3 小时必须产生一条状态变化或事件，不能原地不动。
- 夜间静音：`23:30–07:00` 不产生主动消息（仍可写事件），除非 `salience >= 0.9`。
- **幂等**：结算按 `(user_id, day, slot)` 去重，重复调用不生成重复事件。

## 4. 状态投影（`world/state.py`）

```python
@dataclass
class CharacterState:
    character_id: str
    loc: str; act: str
    mood: int            # -100..100
    energy: int          # 0..100
    needs: dict[str, int]# rest / social / eat / solitude
    traits: dict[str, float]   # warmth / coldness / playfulness / gloom
    chapter_id: str; chapter_stage: str
    updated_at: int
```

- **只能由事件更新**：`apply_event(state, event)` 是唯一写入口；禁止 `state.mood = random()`。
- 衰减：`energy` 每小时 -4（睡眠时段 +6），`needs` 按时间上升；衰减由 `clock.tick` 作为**状态事件**写入，不直接改内存。
- `traits` 长期漂移（每天至多 ±1.5），由近期事件聚合驱动。

## 5. 关系图（`world/relations.py`）

```python
@dataclass
class RelationEdge:
    from_id: str; to_id: str
    close: float      # 0..100
    tension: float    # 0..100
    shared: int       # 共同事件计数
    last_event_id: str; last_ts: int
    samples: list[dict]   # 至多 5 条 [{ts,text,event_id}]
```

- **有向**：A→B 与 B→A 独立。
- 事件映射：一起吃饭/被安慰 `close +6`；争执/被放鸽子 `tension +8`；任意共同事件 `shared +1`。
- 自然衰减：7 天无互动 `close -3`，`tension -4`。
- 只影响**语气与群内倾向**（帮谁说话、是否主动提对方、是否吃醋），不改用户与角色的亲密度主值。

## 6. 投影（`world/projection.py`）—— 给 App 的只读快照

| 函数 | 返回 | 对应 DTO |
|---|---|---|
| `now_view(user_id, cid, now)` | 此刻：地点/行动/心情/精力/因果卡/下一步/章节 | `02-app-v1-rest.md §2.6` |
| `life_view(user_id, cid)` | 章节 + 今天 + 明天 | §2.7 |
| `relation_web(user_id, cid)` | 节点 + 双向边 | §2.8 |
| `replay(user_id, cid, before_ts, limit)` | 事件列表 | §2.9 |
| `daily(user_id, cid, day)` | 日报 | §2.10 |

- 投影只读、无副作用；不得在投影里生成事件（生成只发生在 `clock.tick` / 用户消息 / 群聊发言）。
- 全部返回 `updated_at`，App 用它判断缓存新鲜度。

## 7. 因果链（端到端必须成立）

```text
World Event → appraise() → CharacterState(mood/energy/needs)
           → memory write (salience 达标)
           → topic state (fresh/parked/resolved, utils/topic_state.py)
           → relation edge
           → reply policy (语气/长度/主动性)
           → 出站（单聊经 orchestrator，群聊经 group_runtime.compose）
           → next Event
```

## 8. 验收

1. 「在干嘛」在「刚被领导骂」与「刚收到花」两种事件下回复不同，`/world/{cid}/now` 能指出 `reason_event_id`。
2. 关闭 App 24h 再开：`/daily` 有事件；她第一句话引用其中一件（不是「好久不见」）。
3. 群聊后 `relation_web` 的 `shared` 增加，且双向边都可读。
4. 用户说「已经过了」→ 话题 `resolved`，之后不再复提（`topic_followup_allowed` 为 False）。
5. 任意一次投影调用前后，`world_event` 行数不变（无副作用）。
6. 所有查询 `user_id` 隔离；A 的事件不出现在 B 的 `/replay`。

## 9. 与既有模块的接线（不重写它们）

| 既有 | 如何用 |
|---|---|
| `utils/topic_state.py` | 事件 `effect` 里含话题 → `update_after_turn` / `save_next_plan`；复提用 `select_proactive_recall` |
| `context/`（工作/情景/长期） | `memory_bridge.py` 把事件写情景层；召回结果拼进 `compose()` 上下文 |
| `proactive/` | 配额与静音窗复用 `proactive/frequency.py`；离线故事由 `world/clock` 生成后再交主动线 |
| `orchestrator/` | 单聊回复前注入 `now_view` 摘要（只读字符串），不改编排主流程签名 |
| `shisi/affinity` | 关系主值仍归 shisi；`world` 关系图只做角色间（非用户）的关系 |
