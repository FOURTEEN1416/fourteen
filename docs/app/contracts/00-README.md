# 契约总则（唯一真源）

> 2026-12-13 · 终极架构一次成型批
> 本目录是 `app/`、`api/app_v1/`、`group_runtime/`、`world/` 四个新目录的**唯一跨模块真源**。
> 任何模块间字段、事件、错误码不一致，以本目录为准；实现必须改到契约，禁止反向改契约去迁就实现。

## 0. 五个不可再分的本体

| 本体 | 目录 | 职责 |
|---|---|---|
| 身份 Identity | `api/auth_*`（既有）+ `api/app_v1/routes_identity.py` | 一个账号，App 与 Web 同一 `user_id` |
| 世界 World | `world/` | append-only 事件账本 + 时钟 + 状态投影 + 关系图 |
| 角色 Character | `config/characters/`（既有） + `world/state.py` | 人格/记忆/情绪/需求/关系/声音 |
| 会话 Conversation | `api/routers/chat_routes.py`（既有单聊）+ `group_runtime/`（群聊） | 单聊/群聊/通话都是事件流 |
| 窗口 Window | `app/`（Expo） / `frontend/`（Web） / `wechat_direct/`（iLink） | 同一大脑的三个投影 |

## 1. 硬性禁令（违反即回退）

1. **App 不产生第二套账号**：只调 `POST /api/auth/login`，字段 `login` / `password`，同一 `user_id`。
2. **App 不出现管理端视角**：任何 403/404 一律翻译为产品语义（「她暂时不在」「网络开了小差」），永不显示「无权限」「admin only」。
3. **群聊没有导演器**：生产路径禁止出现 `pickRepliers` / `select_speakers` / `director` 之类中心选人函数；发言权由每个角色自己的 `impulse` 与 `decline()` 决定。
4. **先写事件、再改状态**：`mood / energy / relation / memory / topic` 只能是事件的投影，禁止独立随机写入。
5. **记忆分作用域**：`character:<user_id>:<character_id>`（私有）、`group:<user_id>:<room_id>`（群共享）、`pair:<user_id>:<a>|<b>`（关系共享）。跨作用域读取即串记忆 bug。
6. **不新增 限制性开源条款/Commons Clause 依赖**；Expo/React Native 为 MIT。
7. **不修改 `docs/app/prototype-v2/index.html`**（主控在改 v16 原型）；原型只作视觉参考。
8. **不修改既有端点行为**：`api/app_v1/` 只做 BFF 转发与投影，不改 `orchestrator/`、`context/`、`proactive/`、`voice/`、`wechat_direct/` 的对外语义。

## 2. 目录所有权（并行边界）

| 目录 | 唯一 owner | 允许的写操作 |
|---|---|---|
| `docs/app/contracts/**` | 主控 | 只有主控可改 |
| `world/**`（除 `models.py`） | W-world | 自由 |
| `world/models.py` | 主控冻结 | 只读引用 |
| `group_runtime/**`（除 `models.py`） | W-group | 自由 |
| `group_runtime/models.py` | 主控冻结 | 只读引用 |
| `api/app_v1/routes_*.py` | 各自路由 owner | 只写自己那份 |
| `api/app_v1/contracts.py` | 主控冻结 | 只读引用 |
| `api/app_v1/router.py` | 主控 | 只读引用 |
| `app/src/features/<name>/**` | 各自界面 owner | 只写自己目录 |
| `app/src/shared/**`、`app/src/theme/**`、`app/src/api/**` | 主控冻结 | 只读引用 |
| `tests/app_v1/**` | W-tests | 自由 |

文件归属冲突时先读 `docs/board/BOARD.md`；本批不新开 worktree，全部在 `D:\Desktop\ai-girlfriend` 内按目录隔离。

## 3. 错误码（App 可见的唯一集合）

所有 `/api/app/v1/*` 错误响应统一为：

```json
{"detail": "人话", "error_code": "APP_XXX", "retryable": true, "retry_after_sec": 3}
```

| error_code | HTTP | App 行为 |
|---|---|---|
| `APP_AUTH_REQUIRED` | 401 | 静默 refresh；失败则回登录页 |
| `APP_CONSENT_REQUIRED` | 403 | 弹协议页 |
| `APP_CHARACTER_NOT_FOUND` | 404 | 「她暂时不在」，回角色库 |
| `APP_RATE_LIMITED` | 429 | 显示 `retry_after_sec` 倒计时 |
| `APP_OFFLINE` | 503 | 走本地缓存 + 顶部横幅 |
| `APP_LLM_TIMEOUT` | 504 | 「她走神了一下，重发试试」 |
| `APP_DUPLICATE` | 200 | 幂等命中，直接复用既有 `message_id` |
| `APP_INVALID_INPUT` | 422 | 标红对应输入框 |

**禁止**在 App 内出现 `FORBIDDEN`、`admin`、`权限` 字样。

## 4. 幂等

所有写操作携带 `client_msg_id`（App 生成的 UUIDv4）。服务端以 `(user_id, character_id|room_id, client_msg_id)` 去重，重放返回同一 `message_id` 且 `duplicate: true`。同一条用户消息从 App 与 iLink 同时到达 → 只生成一次回复，另一通道镜像（见 `03-realtime.md §4`）。

## 5. 后端实况附录（不要猜，照抄）

### 5.1 既有端点（`api/app_v1` 的上游）

| 用途 | 端点 | 备注 |
|---|---|---|
| 登录 | `POST /api/auth/login` `{login,password}` → `{access_token,refresh_token,token_type,user,needs_consent,agreement_version}` | `api/routers/auth_routes.py` |
| 刷新 | `POST /api/auth/refresh` `{refresh_token}` | 轮换 refresh，旧 token 立即作废 |
| 登出 | `POST /api/auth/logout` `{refresh_token}` | |
| 当前用户 | `GET /api/auth/me` → `user.to_dict()` | |
| 协议 | `POST /api/auth/consent` `{agreement_version}` / `GET /api/auth/consent/status` | |
| 角色列表 | `GET /api/characters?normalize=` | `api/routers/character_routes.py`，prefix `/api` |
| 角色详情 | `GET /api/characters/{id}` | |
| 激活 | `POST /api/characters/{id}/activate` | 同步扫码人绑定（D16） |
| 我的设置 | `GET/PUT/DELETE /api/characters/{id}/my-settings` | `character_settings_routes.py` |
| 记忆事实 | `GET/POST /api/characters/{id}/memory/facts` | `memory_routes.py` |
| 单聊 | `POST /api/chat` `{message,session_id,message_type,character_id}` → `{reply,session_id,trace_id,emotion}` | |
| 单聊流 | `POST /api/chat/stream` → SSE `data: {"token":"..."}` … `data: {"done":true,"session_id","reply","emotion"}` … `data: [DONE]` | 已实现，直接复用 |
| 建会话 | `POST /api/session` `{user_id,channel}` → `{session_id}` | |
| 历史 | `GET /api/chat/history?session_id&limit&before_id` → `{messages[],next_before_id}` | 消息字段 `id,role,content,emotion_tag,created_at,character_id,turn_id` |
| MiMo TTS | `POST /api/mimo/*` | `api/routers/mimo_voice_routes.py`，唯一云引擎（L6） |
| 情感 | `GET /api/emotion/*` | `emotion_routes.py` |
| 话题 | `/api/topic-state/*` | `topic_routes.py` |

### 5.2 内核调用签名（照抄）

```python
# LLM（orch.components["llm"]，多供应商网关）
await llm.chat(query="", system_prompt="", history=None, messages=None,
               temperature=0.85, max_tokens=1024, tools=None, model=None,
               attachments=None, timeout=None) -> str
llm.chat_stream(...) -> AsyncIterator[str]

# 编排（单聊唯一入口，App 不绕过）
await orch.process_message(user_msg, session_id="", message_type="text",
                           character_id="default", user_llm_config=None,
                           user_id=None, attachments=None,
                           reply_sender=None, typing_sender=None) -> dict
orch.process_message_stream(...) -> AsyncIterator[dict]   # {"type":"token"|"done", ...}

# 会话归属
from api.session_manager import resolve_owned_session   # (session_id, user_id) -> session_id
from utils.session_key import owner_of                   # session_id -> int user_id

# 用户 LLM 配置
from api.byok import load_user_llm_config                # (user_id, orch, db) -> dict
from llm_provider import select_request_llm

# 角色卡
from api.routers.character_routes import (
    _load_character, get_active_character_id,
    card_access_allowed, card_owner_key,
)   # 卡文件在 config/characters/*.json（gitignore，本地可能为空）

# 话题状态机
from utils.topic_state import (
    get_topic_snapshot, update_after_turn, select_proactive_recall,
    mark_topic_recalled, topic_followup_allowed, note_topic_followup,
    save_next_plan, take_next_plan, purge_expired, count_owner,
)
```

### 5.3 既有基础设施

- 数据库：`api/database.py`（SQLAlchemy async，`get_db`）。新域**不复用** ORM 模型，走独立 SQLite 文件（理由：账本 append-only、免迁移耦合）。
- 认证依赖：`api.auth_jwt.get_current_user` / `get_current_user_id` / `require_role` / `get_optional_principal`；`api.auth.verify_api_key_dep`。
- 时间口径：`utils.local_time.now_local()` / `to_api_utc()`；一律 Asia/Shanghai。
- 日志：`observability.logging_setup`；按 `_user_id` contextvar 隔离。
- 测试：`python -m pytest tests -q`（现役 `tests/rules`）；新增 `tests/app_v1` 同口径。
