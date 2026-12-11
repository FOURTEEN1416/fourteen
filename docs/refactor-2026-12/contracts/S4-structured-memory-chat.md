# S4 契约卡片 — `structured_memory.py` 事实去重 / 反思 / 聊天记录写入与查询 / 抽取 claim 与积压

> 采集基线：worktree `D:\Desktop\ai-girlfriend-refactor` @ `e128297`（分支 `wt/refactor-legacy-wechat`），2026-12-11 实测。
> 扫描口径：`git grep -n -w <符号>`，排除 `data/archive/`、`大创赛报名以及后期发展/`、`frontend/node_modules/`、`node_modules/`、`.git/`、`backups/`；另显式核查 `__all__`、`getattr` 动态取属性、字符串动态 import（`__import__`/`importlib`）、`try/except ImportError` 四类隐形引用。
> 分片归属：顶层 `def/class`（含类内 `def`，取起始行）落在 1043–1456 区间者归本分片；嵌套 `def _identity_group`（1099）随外层 `dedupe_exact_facts` 归属，不单列。

---

## ① 文件元信息

| 项 | 内容 |
|----|------|
| 路径 | `shisi/memory/legacy/structured_memory.py` |
| 总行数 | 1876 行；本分片区间 **1043–1456**（414 行） |
| 类/模块 | 模块级 `StructuredMemory`（`structured_memory.py:67`），SQLite 结构化记忆唯一写入口（user_facts / chat_history / reflections / reminders / pending_intent 等表 CRUD、身份组与抽取水位） |
| 生产导入链位置 | `MemoryPipeline`（`shisi/memory/legacy/memory_pipeline.py:27`）实例化并持有 `self.sm`；`MemoryService`（`shisi/application/memory_service.py:18`）装配；经 orchestrator `components["memory"].structured_memory` 暴露给编排器、路由与工具层；`api/lifecycle.py` 用于 owner 数据 purge 与计数。包出口见 `shisi/memory/legacy/__init__.py:8`（仅 re-export 类，方法经实例访问） |
| 本分片职责一句话 | 覆盖：事实精确去重与近重复候选、反思条目增查、聊天记录双形态写入（单行 / 会话回合）、会话历史多口径查询、跨会话尾巴组装，以及事实抽取的 claim/finish 租约、积压盘点与待抽轮次计数 |

---

## ② 本分片符号表

引用点口径：代码引用（`.py`，不含 docs/LOG/aoci 历史叙述）；"内部"指同文件内调用。

| # | 符号名 | 类型 | 起始行 | 行数 | 全仓引用点（file:line） | 引用数 |
|---|--------|------|--------|------|--------------------------|--------|
| 1 | `fact_semantic_similarity` | 实例方法（`@staticmethod`，1041/1042 重复装饰器） | 1043 | 12 | `structured_memory.py:1079`（内部自调） | 1（内 1） |
| 2 | `find_semantic_duplicate_candidates` | 实例方法 | 1055 | 32 | 无 | 0 |
| 3 | `dedupe_exact_facts` | 实例方法 | 1087 | 69 | `shisi/memory/legacy/memory_pipeline.py:690`（字符串名，`:692` `getattr` 派发） | 1（外 1） |
| 4 | `add_facts_batch` | 实例方法 | 1156 | 14 | 无 | 0 |
| 5 | `add_reflection` | 实例方法 | 1170 | 11 | `shisi/memory/legacy/reflection_engine.py:147`（`:146` `hasattr` 守卫） | 1（外 1） |
| 6 | `get_reflections` | 实例方法 | 1181 | 15 | `shisi/memory/legacy/reflection_engine.py:187` | 1（外 1） |
| 7 | `search_reflections` | 实例方法 | 1196 | 7 | 无 | 0 |
| 8 | `add_chat` | 实例方法 | 1203 | 12 | `shisi/memory/legacy/memory_pipeline.py:341` | 1（外 1） |
| 9 | `add_chat_turn` | 实例方法 | 1215 | 39 | `shisi/memory/legacy/memory_pipeline.py:299` | 1（外 1） |
| 10 | `chat_turn_last_id` | 实例方法 | 1254 | 6 | `shisi/application/memory_service.py:365`；`tools/builtin/profile_agent_tools.py:137,305,520` | 4（外 4） |
| 11 | `chat_last_id` | 实例方法 | 1260 | 8 | `shisi/application/memory_service.py:369`；`tools/builtin/profile_agent_tools.py:309` | 2（外 2） |
| 12 | `get_recent_chats` | 实例方法 | 1268 | 6 | 无 | 0 |
| 13 | `get_chats_by_session` | 实例方法 | 1274 | 6 | 无 | 0 |
| 14 | `get_chats_by_session_limit` | 实例方法 | 1280 | 17 | `shisi/memory/legacy/memory_pipeline.py:745,749`；`tools/builtin/profile_agent_tools.py:519`（`hasattr` 守卫）,`521`（`asyncio.to_thread` 调用） | 4（外 4） |
| 15 | `get_session_rows` | 实例方法 | 1297 | 21 | `structured_memory.py:1335`（内部自调，被 `get_cross_session_tail` 复用） | 1（内 1） |
| 16 | `get_cross_session_tail` | 实例方法 | 1318 | 38 | `orchestrator/optimized_orchestrator.py:1269,1273`；`shisi/application/memory_service.py:223`；`shisi/memory/legacy/memory_pipeline.py:734`（`:731` `hasattr` 守卫） | 4（外 4） |
| 17 | `claim_extraction` | 实例方法 | 1356 | 28 | `shisi/memory/legacy/memory_pipeline.py:922`（`getattr` 取方法，`:926` 调用） | 1（外 1） |
| 18 | `finish_extraction` | 实例方法 | 1384 | 8 | `shisi/memory/legacy/memory_pipeline.py:935` | 1（外 1） |
| 19 | `extraction_backlog` | 实例方法 | 1392 | 14 | `shisi/memory/legacy/memory_pipeline.py:944` | 1（外 1） |
| 20 | `extraction_pending_turns` | 实例方法 | 1406 | 10 | `shisi/memory/legacy/memory_pipeline.py:409` | 1（外 1） |
| 21 | `get_chats_today` | 实例方法（薄别名） | 1416 | 2 | `structured_memory.py:1417`（内部委托 `get_chats_for_day`） | 1（内 1） |
| 22 | `get_chats_for_day` | 实例方法 | 1418 | 17 | `shisi/memory/legacy/memory_pipeline.py:663`；`structured_memory.py:1417`（内部经别名） | 1（外 1） |
| 23 | `count_chats_today` | 实例方法 | 1435 | 9 | `api/routers/misc_routes.py:135`；`orchestrator/console_chat.py:48` | 2（外 2） |
| 24 | `count_facts` | 实例方法 | 1444 | 12 | `api/routers/misc_routes.py:136`（`hasattr` 守卫）,`138`（`asyncio.to_thread` 调用，`owner_prefix=scope`） | 2（外 2） |

---

## ③ 内部依赖

### 3.1 本文件 import 了谁

**模块级（`structured_memory.py:1-21`）**

| 来源 | 符号 |
|------|------|
| 标准库 | `atexit`、`contextlib`、`json`、`logging`、`os`、`sqlite3`、`threading`、`contextlib.contextmanager`、`datetime.datetime`、`datetime.timedelta`、`typing.Any` |
| 本仓 | `utils.session_key as session_key_mod`（`:14`，本分片内未直接使用，引用点在 562，属 S2/S3 区间） |
| 本仓 | `utils.local_time`：`local_day_utc_bounds`、`local_text_to_utc_text`、`now_utc_naive`、`to_utc_naive`、`utc_text_to_local_text`（`:15-21`） |

**本分片方法内延迟导入**

| 符号 | 位置 | 用途 |
|------|------|------|
| `uuid.uuid4` | `structured_memory.py:1220`（`add_chat_turn`）、`:1357`（`claim_extraction`） | 回合 id / claim token 生成 |
| `utils.deletion_guard.is_session_blocked` | `structured_memory.py:1222` | 已删账号迟到写入守卫 |
| `utils.local_time.beijing_wall` | `structured_memory.py:1348` | 尾巴行北京墙钟前缀 |

### 3.2 被谁 import（全仓 file:line）

| 引用方 | 行号 | 取的符号 |
|--------|------|----------|
| `shisi/memory/legacy/__init__.py` | 8 | `StructuredMemory`（包出口） |
| `shisi/memory/legacy/memory_pipeline.py` | 27 | `StructuredMemory` |
| `api/lifecycle.py` | 95, 360, 370, 379, 1040, 1044 | 模块 / `StructuredMemory`（owner purge、计数链） |
| `api/routers/training_routes.py` | 292 | `StructuredMemory` |
| `orchestrator/optimized_orchestrator.py` | 1601 | `StructuredMemory`（按需符号） |
| `proactive/target_eligibility.py` | 127 | 模块别名 `sm_mod` |
| `shisi/agent_plane/curator.py` | 45, 68 | `StructuredMemory` |
| `shisi/application/memory_service.py` | 18, 272, 317, 343 | `StructuredMemory` |
| `tools/builtin/profile_agent_tools.py` | 215, 340, 396 | `StructuredMemory` |

**隐形引用核查结论**
- `__all__`：本文件无 `__all__`；包出口仅 `StructuredMemory` 类（`__init__.py:11-16`），本分片方法无字符串名导出。
- `getattr`：全仓 `getattr(...)` 扫描后，落到本分片方法的动态取属性仅为下表已列站点（`memory_pipeline.py:692/731/922`、`memory_service.py:365/369`、`profile_agent_tools.py:137/305/309/519/520`）；其余 `getattr` 均指向记忆/编排器其他属性，与本分片无关。
- 动态 import：全仓 `__import__`/`importlib` 命中均不加载本模块（`profile_agent_tools.py:555` 为 `__import__("asyncio")`；`persona_extractor/web_enricher.py` 为 crawl4ai 探测）。
- `try/except ImportError`：命中站点均为可选依赖降级，无经名字回退取本分片方法的路径。

---

## ④ 可删候选

> 判删口径：除"def"定义行外，代码仓内（`.py` + `frontend/src`）零调用点，且未被 `__all__`/`getattr`/动态 import/ImportError 回退引用。证据模式：`git grep -n -w <符号> -- <排除项>`。

| # | 符号 | 行号区间 | 行数 | 零引用证据（模式 + 命中 + 结论） | 置信度 |
|---|------|----------|------|--------------------------------|--------|
| C1 | `find_semantic_duplicate_candidates` | 1055–1086 | 32 | `git grep -w find_semantic_duplicate_candidates`：1 命中（仅 `structured_memory.py:1055` 定义行）；`frontend/src` 同名 0 命中；无 `getattr` 字符串派发、无 `__all__` 导出。结论：全仓零外部调用点。 | **高** |
| C2 | `fact_semantic_similarity` | 1043–1054 | 12 | `git grep -w fact_semantic_similarity`：2 命中（定义 1043 + 内部自调 1079）；外部 0。唯一调用方即 C1，二者须成对删除；另注意 1041/1042 存在重复 `@staticmethod` 装饰器（缺陷，随删除一并消除）。 | **高**（随 C1 成对） |
| C3 | `add_facts_batch` | 1156–1169 | 14 | `git grep -w add_facts_batch`：1 命中（仅定义 1156）；`frontend/src` 0 命中；无动态取属性。结论：零调用点；其包装的 `add_fact_receipt` 是 S3 活口（`semantic_memory.py:59` getattr 引用），不随本方法删除。 | **高** |
| C4 | `search_reflections` | 1196–1202 | 7 | `git grep -w search_reflections`：1 命中（仅定义 1196）；反思读取的活口是 `get_reflections`（`reflection_engine.py:187`）与 `has_reflection`（S3，`:178` getattr），本方法无任何调用方。 | **高** |
| C5 | `get_chats_by_session` | 1274–1279 | 6 | `git grep -w get_chats_by_session`：1 命中（仅定义 1274）；同族活口 `get_chats_by_session_limit`（1280）有 4 个外部调用点（见②#14）。本方法为无 limit 全量会话查询，零调用点。 | **高** |
| C6 | `get_recent_chats` | 1268–1273 | 6 | `git grep -w get_recent_chats`：1 命中（仅定义 1268）；`memory_pipeline.py:782/793/795/874/876` 的 `recent_chats` 是上下文 dict 键（同名不同物，已排除）；全局窗口历史查询无调用方。 | **中高**（历史接口，删前确认无规划中工具/路由接线） |
| C7 | `get_chats_today` | 1416–1417 | 2 | `git grep -w get_chats_today`：1 命中（仅定义 1416）；内部 1417 委托 `get_chats_for_day`（活口 663）。薄别名，零外部调用点；删别名不影响 `get_chats_for_day` 行为。 | **高** |

**同族重复实现核查结论**
- 去重家族：`dedupe_exact_facts`（S4，精确归并）是活口，经 `memory_pipeline.py:690` 字符串名 + `:692` `getattr` 参与每日维护（`daily_maintenance`），**不得删**；`facts_near_duplicate` / `_dedup_identity_equivalents`（632/638）属 S3 区间，不在本卡裁决。
- 会话查询家族：`get_chats_by_session`（全量、无 limit/角色过滤）与 `get_chats_by_session_limit`（带 `character_id`/`through_id`/`limit`）并存；活口为后者，前者零调用。
- 日查询家族：`get_chats_today`（薄别名）与 `get_chats_for_day`（可传 `day`/`session_id`）并存；活口为后者，前者零调用。

---

## ⑤ 必须保留（生产调用链证据）

下列符号有可点开的生产调用点，删除将直接打断在线链路；其中 claim/finish/backlog 为并发安全闸，按 AGENTS 口径判删需极高证据门槛，当前证据一律保留。

1. **写入主链：`add_chat_turn`（1215）→ `add_chat`（1203）**
   - `memory_pipeline.py:299` `write_chat_history_sync` 调 `add_chat_turn`；`:341` `record_outbound_message` 调 `add_chat`。两者分别承载回合幂等写入与出站单行写入，是 orchestrator 聊天落库的唯一结构化入口。
2. **反思读写：`add_reflection`（1170）/ `get_reflections`（1181）**
   - `reflection_engine.py:147` 写反思（`:146` `hasattr` 守卫）；`:187` 向量检索落空后回结构化表读取，供 `get_insights` 返回洞察。
3. **历史查询与尾巴：`get_chats_by_session_limit`（1280）/ `get_session_rows`（1297）/ `get_cross_session_tail`（1318）**
   - `memory_pipeline.py:745,749` `_load_session_history` 按会话取近史；`profile_agent_tools.py:519,521` 工具层取上下文行（`through_id` 水位续读）。
   - `get_session_rows` 仅被 `get_cross_session_tail:1335` 复用，随父方法保留。
   - `get_cross_session_tail` 经 `memory_pipeline.py:734` → `memory_service.py:223` → orchestrator `optimized_orchestrator.py:1269,1273`：近史不足 2 行时注入跨会话尾巴，是 `_prepare_context` 的 memory 段来源。
4. **水位解析：`chat_turn_last_id`（1254）/ `chat_last_id`（1260）**
   - `memory_service.py:365,369` 与 `profile_agent_tools.py:137,305,309,520` 用回合水位 → 会话水位兜底解析来源消息 id，支撑事实/画像写入的溯源与增量续读。
5. **抽取并发闸：`claim_extraction`（1356）/ `finish_extraction`（1384）/ `extraction_backlog`（1392）/ `extraction_pending_turns`（1406）**
   - `memory_pipeline.py:922` `getattr` 取 `claim_extraction`，`:926` 循环 claim；`:935` `finish_extraction` 结案（成功推水位 / 失败不推）；`:944` `extraction_backlog` 盘点积压对，供 `sweep_extraction_backlog` 派发；`:409` `extraction_pending_turns` 作为进程计数未达阈值时的持久化水位回落判据。四者同表同键同钟，构成多 worker / 重启续跑安全闸，缺一即静默退化。
6. **日界与统计：`get_chats_for_day`（1418）/ `count_chats_today`（1435）/ `count_facts`（1444）**
   - `memory_pipeline.py:663` 每日维护按本地日取对话；`misc_routes.py:135` dashboard 今日对话数、`:136/138` 按 `owner_prefix` 隔离事实计数；`console_chat.py:48` 控制台今日对话打印。`count_facts` 为 v1.60 批 2 NEW-5 落地真源，`hasattr` 守卫后按用户隔离计数，不得回退为全库口径。
7. **生命周期维护：`dedupe_exact_facts`（1087）**
   - `memory_pipeline.py:690` 列入 `daily_maintenance` 动态方法名表（`:692` `getattr` 派发），每日对同身份组精确重复事实归并、备份后删除；与 `purge_expired_recycle_bin`、`prune_deletion_watermarks` 同属维护三件套。

---

## ⑥ 行为契约草案（断言式，可直接翻译 pytest）

1. **回合写入幂等**：同一 `session_id + character_id + turn_id + role` 重复调 `add_chat_turn` 不产生重复行；若同一 `turn_id` 已绑定不同 `content`，抛 `ValueError("turn_id already belongs to different message content")`。
2. **删除账号守卫**：`is_session_blocked(session_id)` 为真时，`add_chat_turn` 返回 `False` 且 `chat_history` 不落任何行。
3. **精确去重归并**：`dedupe_exact_facts` 把同身份组、归一化后文本相同的事实归并为一行；保留项取最高 `confidence`，`access_count` 为组内累加，受害者行先写 jsonl 备份再删除；无重复组时返回 `{"groups": 0, "deleted": 0, "backup": None}`。
4. **会话历史口径**：`get_chats_by_session_limit` 先按 `id DESC` 取 `limit` 再反序返回；`character_id`、`through_id` 条件下推 SQL；`session_id` 为空时返回 `[]`；返回行不含被 `through_id` 截掉的更早记录。
5. **跨会话尾巴净化**：`get_cross_session_tail` 同时纳入 `user_key` 与会话键双形态；跳过内容含"处理超时"或以"（处理消息"开头的行；单行超 200 字截断并加"…"；最终返回末 `limit` 行，每条带北京墙钟时间前缀。
6. **抽取租约互斥**：`claim_extraction` 在租约未过期（`lease_until > datetime('now')`）时返回 `None`；成功 claim 返回 `(token, rows)`，`rows` 为 `last_id` 之后的 `id` 升序；`finish_extraction(success=False)` 不得推进 `last_id`，该会话×角色对仍留在积压中。
7. **积压与待抽计数**：`extraction_backlog` 以 `LEFT JOIN memory_extraction_progress` 列出全部存在未抽消息的会话×角色对，含 `pending` 计数与 `oldest_id`，按 `oldest_id` 升序；`extraction_pending_turns` 只数 `role='user'` 的行（不把 assistant 行折半计入阈值）。
8. **本地日界一致**：`get_chats_for_day` 与 `count_chats_today` 均经 `local_day_utc_bounds` 取左闭右开 `[start, end)` 区间；查询行 `role ∈ ('user', 'assistant')`；`get_chats_today` 委托 `get_chats_for_day`，二者同一日界窗口，不得回退 SQLite `date('now')` 的 UTC 日口径。

## ⑦ 阻塞 / 风险

- **R1（删除前复核）**：`get_recent_chats`（C6）为全局窗口历史查询，全仓零调用点，但属历史预留接口；落地删除前需确认无规划中工具/路由/主动模块接线，避免拆掉后续上下文加载的预留出口。
- **R2（装饰器缺陷，随删消除）**：`structured_memory.py:1041-1042` 重复堆叠 `@staticmethod` 装饰器，附着于 `fact_semantic_similarity`（1043）；S3 卡片 R2 已移交本分片。随 C1/C2 成对删除时一并消除，单独修装饰器而保留方法无收益。
- **R3（并发闸联动，不可拆散）**：`claim_extraction` / `finish_extraction` / `extraction_backlog` / `extraction_pending_turns` 同表（`memory_extraction_progress`）同键同钟，构成多 worker 与重启续跑安全闸；任何重构或删除必须四者同评，且不得破坏"失败结案不推水位、积压可重试"语义（见 §⑥-6/7）。
- **R4（跨分片依赖）**：`dedupe_exact_facts` 复用 S3 区间的 `identity_keys`（404）与 `_normalize_fact_text`（626）；`add_facts_batch` 复用 S3 `add_fact_receipt`（669）；删除 C1–C7 候选不影响这些 S3 活口，反之 S3 改动须回查本分片调用方。
- **阻塞项**：无。
