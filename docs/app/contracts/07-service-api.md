# 07 · 服务层 API（路由与内核之间的唯一接缝）

> 路由（`api/app_v1/routes_*.py`）**只**调用这里列出的函数，不直接碰 sqlite 或 LLM。
> 两个模块都是「函数式」的：无全局可变单例，`user_id` 每调用必传。

## 1. `world/service.py`

```python
# 写
def append_event(user_id: int, *, actors=(), witnesses=(), loc: str, action: str,
                 cause: str, effect: str, salience: float,
                 visibility: str = "private", source: str = "world",
                 character_id: str | None = None, room_id: str | None = None,
                 ts: int | None = None) -> WorldEvent
def apply_user_message(user_id: int, character_id: str, text: str, ts: int | None = None) -> WorldEvent
def settle(user_id: int, character_id: str, now: int | None = None) -> list[WorldEvent]

# 读
def recent_events(user_id: int, character_id: str | None = None,
                  limit: int = 30, before_ts: int = 0) -> list[WorldEvent]
def get_event(user_id: int, event_id: str) -> WorldEvent | None
def state_of(user_id: int, character_id: str) -> CharacterState
def now_view(user_id: int, character_id: str, now: int | None = None) -> dict   # DTO §2.6
def life_view(user_id: int, character_id: str) -> dict                          # DTO §2.7
def relation_web(user_id: int, character_id: str) -> dict                       # DTO §2.8
def daily(user_id: int, character_id: str, day: str | None = None) -> dict       # DTO §2.10

# 给 LLM 的世界上下文（编排/群聊共用，纯字符串，≤ 400 字）
def prompt_block(user_id: int, character_id: str) -> str
```

约束：

- 全部**同步**（sqlite3），路由里用 `await asyncio.to_thread(...)` 包一层，避免阻塞事件循环。
- `settle` 幂等：同一 `(user_id, character_id, day, slot)` 只生成一次。
- `now_view` / `life_view` / `relation_web` / `daily` **无副作用**（不写库）。
- 任何函数必须 `WHERE user_id=?`；缺了即串用户 bug。

## 2. `group_runtime/service.py`

```python
async def create_room(user_id: int, name: str, member_ids: list[str]) -> dict      # GroupSummary
def list_rooms(user_id: int) -> list[dict]                                        # GroupSummary[]
def get_room(user_id: int, room_id: str) -> dict | None                            # GroupSummary
def transcript(user_id: int, room_id: str, before_id: str = "", limit: int = 50) -> list[dict]  # GroupEvent.as_dict()
async def stream_from_user(user_id: int, room_id: str, text: str, *,
                           client_msg_id: str = "", mentions: list[str] = ()) -> AsyncIterator[dict]
async def simulate(user_id: int, room_id: str, *, rounds: int = 2,
                   seed_text: str = "") -> AsyncIterator[dict]
```

`stream_from_user` / `simulate` 产出的是 **SSE 事件字典**（`{"type": ...}`，字段见 `03-realtime.md §2`），路由直接 `json.dumps` 后写 `data:`。产出的最后一条必须是 `{"type":"done",...}`（错误用 `{"type":"error",...}`）。

约束：

- `stream_from_user` 必须：先 `append` 用户事件 → yield `ack` → 进入 `GroupRuntime` 循环。
- `simulate` 不写用户事件，直接用最近一条事件（或 `system` 种子）触发，用于「她们自己聊几句」。
- 每个角色 `compose()` 用 `api.deps.deps.orch.components["llm"].chat(...)`；无 LLM 时 yield `error` 而非抛异常。
- 记忆写入走 `memory_bridge`（见 §3），不要直接复制记忆逻辑。

## 3. `memory_bridge.py`（事件 → 记忆 / 召回 → 上下文）

```python
def write_event_memory(user_id: int, event, scope: str) -> None
    # scope: "character:<uid>:<cid>" | "group:<uid>:<room>" | "pair:<uid>:<a>|<b>"
    # 仅 salience >= 0.55 才写；按 utils/topic_state.py 的事件话题同口径产出 topic 候选
def recall(user_id: int, character_id: str, query: str, k: int = 5,
           group_id: str | None = None) -> list[str]
def context_block(user_id: int, character_id: str, query: str,
                  group_id: str | None = None, max_chars: int = 600) -> str
```

## 4. `proactive_bridge.py`（配额 / 静默窗 / 离线故事）

```python
def quota_left(user_id: int, character_id: str, now: int | None = None) -> int
def in_silence_window(now: int | None = None) -> bool
def offline_story(user_id: int, character_id: str, since_ts: int, now: int | None = None) -> str | None
def recall_candidate(user_id: int, character_id: str, now: int | None = None) -> dict | None
```

## 5. 路由模板（照抄，别自创）

```python
@router.get("/world/{cid}/now")
async def world_now(cid: str, user: User = Depends(deps.current_user)):
    svc = deps.world_service()
    try:
        data = await asyncio.to_thread(svc.now_view, int(user.id), cid)
    except deps.world_service.UnknownCharacter:      # 模块自定义异常 → 404 语义
        raise deps.app_error(ERR_CHARACTER)
    return data
```
