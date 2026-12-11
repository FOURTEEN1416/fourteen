# S2 契约卡 · `structured_memory.py` 身份键 / 身份链接 / legacy 隔离键迁移 / 连接与去重辅助

> 审计范围：`shisi/memory/legacy/structured_memory.py` 第 355–654 行（分片 S2）
> 工作树：`D:\Desktop\ai-girlfriend-refactor`，分支 `wt/refactor-legacy-wechat`，HEAD `e1282977da99af7cebdb97235445d8e3511f0043`
> 口径：只读源码；除本卡片外未改任何文件、未 commit。排除目录：`data/archive/`、`大创赛报名以及后期发展/`、`node_modules/`、`frontend/node_modules/`、`.git/`、`backups/`。
> 基线实测：`py -3.12 -m pytest tests/rules -q` → **12 passed**（PYTHONPATH=worktree 根，2026-12-11）。

---

## ① 文件元信息

| 项 | 值 |
|----|----|
| 路径 | `shisi/memory/legacy/structured_memory.py` |
| 文件总行数 | 1876 |
| 本分片区间 | 355–654（装饰器行随所属方法归入；嵌套函数 `_unique_owner` 552–568） |
| 生产导入链位置 | `StructuredMemory` 由 `shisi/memory/legacy/memory_pipeline.py:193`、`shisi/application/memory_service.py:19` 惰性构造；经 `orchestrator/_init_mixin.py:129` 注入 `components["structured_memory"]`；`api/lifecycle.py:365/375/384/1043/1045` 删号 purge/verify/preview/导出直接实例化；`api/routers/training_routes.py:294` 会话键解析实例化；健康检查注册 `observability/health.py:95`。 |
| 本分片职责一句话 | 派生完整会话键；维护 D15 显式身份组的链接/解除与组解析；一次性迁移 legacy 裸 peer 隔离键；提供写连接上下文与事实文本归一化、近重复判定、组内等价去重辅助。 |

---

## ② 本分片符号表

> 引用数口径：工作树内代码引用点（定义行不计；日志/异常字符串中提及方法名不计入代码引用）。归档 tag `archive-tests-scripts-20261211` 的命中单独标注，不计入工作树引用数。

| 符号名 | 类型 | 起始行 | 行数 | 全仓引用点 (file:line) | 引用数 |
|--------|------|--------|------|------------------------|--------|
| `user_key_from_session` | `@staticmethod` | 355（装饰器 354） | 5 | 内部：`structured_memory.py:1327`；外部：`shisi/application/memory_service.py:274,319,345`；`shisi/agent_plane/curator.py:69`；`shisi/memory/legacy/memory_pipeline.py:86`（包装函数 `_user_key_from_session`，下游 302,335,365,569,799,840,957,1006）；`tools/builtin/profile_agent_tools.py:216,341,397`；`tools/builtin/extra_tools.py:57`（hasattr 守卫 :56）；`orchestrator/optimized_orchestrator.py:1604` | 11（直接方法引用；不含 pipeline 包装下游 8 处） |
| `bare_peer_from_session` | `@staticmethod` | 360（装饰器 359） | 4 | 工作树：无内部、无外部引用（rg 仅命中定义 :360）。归档 tag：`tests/test_memory_upgrade_overhaul.py:110`、`tests/test_session_key_owner.py:71,74`、`tests/test_user_isolation_chain.py:51` | 0（工作树） |
| `iter_active_facts_oldest_first` | 实例方法（生成器） | 363 | 15 | 外部（getattr）：`shisi/memory/legacy/memory_pipeline.py:881,1043,1089` | 3 |
| `get_facts_by_ids` | 实例方法 | 378 | 22 | 外部（getattr）：`shisi/memory/legacy/memory_pipeline.py:547` | 1 |
| `_key_fingerprint` | `@staticmethod` | 401（装饰器 400） | 4 | 内部：`structured_memory.py:502,528`；外部：无 | 2（内部） |
| `identity_keys` | 实例方法 | 404 | 23 | 内部：`structured_memory.py:386,443,453,504,688,734,760,809,820,867,1092,1101`；外部：`shisi/memory/legacy/semantic_memory.py:140`（hasattr :141） | 13 |
| `identity_keys_by_prefix` | 实例方法 | 427 | 21 | 外部：`api/routers/training_routes.py:296` | 1 |
| `link_identities` | 实例方法 | 448 | 57 | 工作树：无调用（仅定义 :448 与 ValueError 文案 :451）。归档 tag：`scripts/link_identities.py`；`tests/test_identity_ops_audit.py:56,78,82,85,93,111,112,115,125,152,153,154`；`tests/test_identity_shared_facts.py:49,55` | 0（工作树） |
| `unlink_identity` | 实例方法 | 505 | 26 | 工作树：无调用（仅定义 :505）。归档 tag：`scripts/link_identities.py`；`tests/test_identity_ops_audit.py:96,115,125,154` | 0（工作树） |
| `migrate_legacy_isolation_keys` | 实例方法（内嵌 `_unique_owner` 552–568） | 531 | 68 | 外部：`shisi/memory/legacy/memory_pipeline.py:230`（hasattr）、`:231`（调用） | 2 |
| `_migrate_reminders_columns` | 实例方法 | 599 | 18 | 内部：`structured_memory.py:239`；外部：无 | 1（内部） |
| `_conn` | `@contextmanager` | 618（装饰器 617） | 4 | 内部：文件内 `self._conn(...)` 调用 64 处（98,367,393,409,432,454,509,539,623,685,730,758,810,821,830,836,846,859,932,982,1004,1013,1033,1070,1093,1134,1174,1193,1197,1208,1230,1257,1263,1269,1275,1293,1314,1359,1385,1393,1407,1420,1437,1445,1474,1483,1497,1508,1528,1544,1552,1566,1583,1606,1645,1660,1668,1683,1756,1780,1801,1854,1871）；外部：无（他模块 `_conn` 为各自类内方法，互不引用） | 64（内部） |
| `get_connection` | `@contextmanager` | 622（装饰器 621） | 4 | 内部：`structured_memory.py:623`；外部：`api/achievement_engine.py:58`（getattr）；`api/routers/chat_routes.py:282`（hasattr）、`:293`（直调）；`api/routers/character_routes.py:1185`（hasattr）、`:1187`（直调）；`shisi/memory/legacy/memory_pipeline.py:1044`（hasattr）、`:1073`（直调）；`shisi/memory/legacy/_legacy_diary_summarizer.py:97,118,138`（直调） | 12（内部 1 + 外部 11） |
| `_normalize_fact_text` | `@staticmethod` | 626（装饰器 625） | 6 | 内部：`structured_memory.py:633,644,1107`；外部：无 | 3（内部） |
| `facts_near_duplicate` | `@classmethod` | 632（装饰器 631） | 6 | 内部：`structured_memory.py:697,816,885`；外部：`shisi/agent_plane/curator.py:46` | 4 |
| `_dedup_identity_equivalents` | `@classmethod` | 638（装饰器 637） | 18 | 内部：`structured_memory.py:755,796,807`；外部：无 | 3（内部） |

---

## ③ 内部依赖

### 3.1 本分片 import 了谁

**文件头顶层 import（1–21 行，全文件共享）：**
- `:14 from utils import session_key as session_key_mod` —— S2 区间内仅 `:562` 调用 `session_key_mod.split_owner`。
- `:15–21 from utils.local_time import local_day_utc_bounds, local_text_to_utc_text, now_utc_naive, to_utc_naive, utc_text_to_local_text` —— S2 区间（355–654）未直接使用（归 S1/S3 分片）。

**S2 方法内局部 import：**
- `:361 from utils.session_key import peer_of`（`bare_peer_from_session`）。
- `:552–568` 内嵌函数 `_unique_owner` 经 `session_key_mod.split_owner` 解析归属头。

### 3.2 本分片被谁 import（精确到 file:line）

**包级 re-export：**
- `shisi/memory/legacy/__init__.py:8` —— `from .structured_memory import StructuredMemory`；`__all__` 仅导出类，不导出任何 S2 方法名。

**模块/函数内 import：**
- `api/lifecycle.py:95,360,370,379,1040,1044`
- `api/routers/training_routes.py:292`
- `orchestrator/optimized_orchestrator.py:1601`
- `proactive/target_eligibility.py:127`
- `shisi/agent_plane/curator.py:45,68`
- `shisi/application/memory_service.py:18,272,317,343`
- `tools/builtin/profile_agent_tools.py:215,340,396`
- `shisi/memory/legacy/memory_pipeline.py:27`

**实例注入（无 import，构造时传入 `structured_memory` 实例）：**
- `shisi/memory/legacy/semantic_memory.py:10–12`
- `shisi/memory/legacy/_legacy_episodic_memory.py:12–14`
- `shisi/memory/legacy/reflection_engine.py:34–39`
- `shisi/memory/legacy/_legacy_diary_summarizer.py:12–15`
- `tools/builtin/extra_tools.py:42–43`
- `tools/builtin/reminder_tool.py:61,129,178`
- `tools/builtin/character_crawler_tool.py:445–446`
- `shisi/application/knowledge_service.py:17,25`

### 3.3 隐形引用四类兜底核查结论

| 类别 | 核查结果 |
|------|----------|
| `__all__` re-export | 本文件无 `__all__`；`legacy/__init__.py` 仅 re-export 类 `StructuredMemory`，S2 方法名无一进入包出口。 |
| `getattr(obj, "名")` / `hasattr` | 已全仓枚举（见 §2 引用点）。对 S2 私有名（`_key_fingerprint`/`_normalize_fact_text`/`_dedup_identity_equivalents`/`_migrate_reminders_columns`/`_conn`）**零** getattr/hasattr 命中；`get_connection`、`user_key_from_session`、`identity_keys`、`migrate_legacy_isolation_keys`、`iter_active_facts_oldest_first`、`get_facts_by_ids` 各有上述 getattr/hasattr 守卫，已列入对应符号引用点。 |
| 字符串动态 import（`importlib` / `__import__`） | 全仓 `importlib.util` 仅 `persona_extractor/web_enricher.py:322` `find_spec("crawl4ai")`；`__import__` 仅 `tools/builtin/profile_agent_tools.py:555` 动态取 `asyncio`；均与 S2 符号无关。 |
| `try/except ImportError` 兜底 | 全仓 `except ImportError` 清单中无一处兜底导入 `structured_memory` 的 S2 符号；S2 方法不存在不会被 ImportError 路径掩盖。 |

---

## ④ 可删候选

> 裁决仅按工作树代码事实；归档 tag 中的测试/脚本引用已在风险列标注。删除前须先确认对应归档用例不会被恢复执行。

| # | 符号 | 行号区间 | 行数 | 零引用证据 | 置信度 |
|---|------|----------|------|------------|--------|
| 1 | `bare_peer_from_session` | 359–362 | 4 | 工作树 rg 仅命中定义 :360；无内部调用、无外部调用、无 getattr/hasattr、无动态 import、无 ImportError 兜底；前端/配置/yaml 零命中。历史调用口仅归档 tag 测试断言（见下风险）。 | **中** |
| 2 | `link_identities` | 448–504 | 57 | 工作树零调用；唯一历史运行时调用口 `scripts/link_identities.py` 已随 v1.77 归档进 tag；无路由/工具/前端暴露该方法。 | **低** |
| 3 | `unlink_identity` | 505–530 | 26 | 工作树零调用；归档 CLI `scripts/link_identities.py` 与归档测试调用，生产链无入口。 | **低** |
| 4 | `_key_fingerprint` | 400–403 | 4 | 仅内部 :502、:528 被 `link_identities`/`unlink_identity` 调用；外部零引用。依附 #2/#3 存在。 | **低** |
| 5 | `identity_keys_by_prefix` | 427–447 | 21 | 单外部引用 `training_routes.py:296`（会话键兜底解析）；除此之外零命中。属"单引用薄弱点"，非严格零引用。 | **低-中** |

### 4.1 候选风险备注

- **#1 `bare_peer_from_session`**：归档 `tests/test_memory_upgrade_overhaul.py:110`、`tests/test_session_key_owner.py:71,74`、`tests/test_user_isolation_chain.py:51` 曾断言其行为（剥 owner 取 peer、保留 `@im.wechat` 后缀）。若从 tag 恢复归档测试，须同步移除/改写这些断言；当前工作树 `tests/rules/` 未覆盖该方法（`test_session_key_contract.py:15` 仅测 `utils.session_key`，不调用本方法）。
- **#2/#3 `link_identities` / `unlink_identity`**：D15 显式身份组机制的**唯一运行时写口**，与读侧 `identity_keys` 配套；归档测试 `test_identity_ops_audit.py`、`test_identity_shared_facts.py` 共 16+ 处覆盖其审计留痕、幂等、组合并、unlink 后水位各自生效等契约。`LOG.md:1252` 记载其为"仅迁移用/管理面"，但机制本身在 `DECISION_LEDGER.md` 10-12 条仍属现行设计。**建议：不随本轮删除；如确需删除，必须先把归档管理脚本与归档测试一并退役出恢复范围。**
- **#4 `_key_fingerprint`**：承担隐私红线职责——日志只落 `len:*尾4位` 指纹，完整 user_key（内含 wxid）不入日志。`link/unlink` 保留则本方法不可删；反之删除 #2/#3 时它才随之成候选。
- **#5 `identity_keys_by_prefix`**：`training_routes.py:274–300` 的 `_user_session_key_for` 在微信绑定表查不到 wxid 时，按 `{uid}:` 前缀回查身份组成员键；删除该方法会使此兜底分支异常后回退空键（外层 try 记 warning，:299–300）。如删须联动改造该路由。

### 4.2 明确不可删（非零引用，排除出候选）

`user_key_from_session`（11 处直接引用）、`iter_active_facts_oldest_first`（3 处）、`get_facts_by_ids`（1 处）、`identity_keys`（13 处）、`migrate_legacy_isolation_keys`（2 处）、`_migrate_reminders_columns`（1 处内部）、`_conn`（64 处内部）、`get_connection`（12 处）、`_normalize_fact_text`（3 处内部）、`facts_near_duplicate`（4 处）、`_dedup_identity_equivalents`（3 处内部）。

---

## ⑤ 必须保留（生产调用链证据）

1. **`identity_keys`（404–426）—— 身份组隔离解析唯一真源，误删/改行为直接造成跨用户串扰。**
   读侧按组扩展：`semantic_memory.py:140`（hasattr :141）向量检索 `$or` + Python 组过滤；文件内 12 处复用覆盖事实读取（:688,:734,:760,:809,:820,:867）、近重复/水位复核（:386,:443,:453,:504）、去重分组（:1092,:1101）。隔离红线：无映射键必须返回自身，未声明键行为 100% 不变；该语义是防好友代聊串台的硬约束（见 `DECISION_LEDGER.md` D15 三原则）。

2. **`user_key_from_session`（355–358）—— 全链 user_key 派生入口。**
   生产调用：`memory_service.py:274,319,345`（记录/遗忘/按文本遗忘）、`curator.py:69`（夜间整理）、`memory_pipeline.py:86` 包装后被 8 处读写复用、`profile_agent_tools.py:216,341,397`（记住/遗忘/查询画像工具）、`extra_tools.py:57`（hasattr 守卫）、`optimized_orchestrator.py:1604`（亲密度同步归属键）。契约：必须返回**完整会话键**（`owner:peer`），禁止剥 owner；同 peer 不同 owner 必须是不同 key。

3. **`migrate_legacy_isolation_keys`（531–598）—— legacy 隔离键一次性迁移，隔离边界逻辑。**
   管线初始化 `memory_pipeline.py:230–231`（hasattr 守卫 + 调用，异常降级 warning :232–233）。规则：裸键（无 `:`）仅当 `_unique_owner` 能唯一定位归属 owner 时迁为 `owner:peer`；多 owner 或无法归属保持孤儿不迁给任何人。删号 purge 与跨用户隔离依赖该迁移后的键口径。

4. **`get_connection` / `_conn`（617–624）—— 复用写连接上下文。**
   路由历史查询：`chat_routes.py:293`、`character_routes.py:1187`、`achievement_engine.py:58`；管线衰减写回：`memory_pipeline.py:1073`；日记摘要器：`_legacy_diary_summarizer.py:97,118,138`。`_conn` 是 `_write_lock` 锁内执行器，`get_connection` 是其对外上下文包装；二者同生共死。

5. **`facts_near_duplicate` / `_normalize_fact_text` / `_dedup_identity_equivalents`（625–654）—— 事实归一化与组内等价收敛。**
   近重复判定：`curator.py:46` 夜间过滤；写路径 :697,:816,:885；归一化真源 :633,:644,:1107；组内等价收敛（同文保留高置信行、空归一化文本原样保留）:755,:796,:807。删除会导致等价事实双插、置信度强化失效。

6. **`iter_active_facts_oldest_first` / `get_facts_by_ids`（363–399）—— 遗忘扫描与向量路权重回读。**
   id 游标分页：`memory_pipeline.py:881`（遗忘评估）、`:1043`（衰减写back）、`:1089`（低置信清理）；向量路命中按 id 回读权重：`:547`（getattr）。遗忘链与召回排序均依赖这两个入口。

7. **`identity_keys_by_prefix`（427–447）—— 会话键兜底解析在用。**
   `training_routes.py:296` 绑定表查不到 wxid 时按 `{uid}:` 前缀回查身份组；属管理/训练路由可达路径，保留。

8. **`_migrate_reminders_columns`（599–616）—— 旧库 reminders 列与索引初始化。**
   `:239` 于 `_init_db` 内调用；补 `session_key/user_id/status/delivered_at/fail_count` 五列与 `idx_reminders_due` 到期索引。删除会让旧库缺列，提醒读写路径报错。

---

## ⑥ 行为契约草案（可直接翻译为 pytest）

1. `user_key_from_session("") == ""`；非空入参返回 `str(session_id).strip()`，完整保留 `owner:peer` 结构，**不得剥离 owner 前缀**；同 peer 不同 owner 必须得到不同返回值。
2. `bare_peer_from_session`（若保留）：返回 `peer_of(session_id)`；`peer_of` 解析失败回退原始 `session_id`；微信后缀 `@im.wechat` 必须保留，不得剥离。
3. `identity_keys(key)`：空入参返回 `[""]`；映射表无该键时返回 `[key]`（未声明键行为 100% 不变）；命中组时返回组内全部 user_key 去重后排序；查表异常降级返回 `[key]`，不向上抛错。
4. `identity_keys_by_prefix(prefix)`：空前缀返回 `[]`；命中键逐个经 `identity_keys` 展开为组并集，去重排序；异常返回 `[]`，不抛错。
5. `link_identities(a, b)`：`a`/`b` 任一空白抛 `ValueError`；`a == b` 直接返回 `identity_keys(a)`；已同组幂等返回；新建组 id 以 `igrp_` 开头；返回值为 `identity_keys(a)`；审计日志只落键指纹（`len:*尾4位`），完整 user_key 不入日志。
6. `unlink_identity(k)`：空白入参返回 `False`；库中无该键返回 `False` 且不产生审计记录；删除后组内剩余 ≤1 成员时清空该组记录；成功解除返回 `True`；审计记 `remaining=N/cleared=N`。
7. `migrate_legacy_isolation_keys()`：裸键（不含 `:`）仅当可唯一归属一个 owner 时迁移为 `owner:peer`；多 owner 或无法归属保持孤儿；返回计数字典 `{facts_migrated, facts_orphaned, chats_migrated, chats_orphaned}`；内部异常记 warning 并返回当前计数，不抛出。
8. `facts_near_duplicate(a, b)`：两文本经 `_normalize_fact_text`（小写、去全部空白、去句末 `。.!！?？`、`十二/十一/十` 替换为 `12/11/10`）后**完全相等**才判 True；任一归一化结果为空返回 False。`_dedup_identity_equivalents(rows)`：同归一化文本保留 `confidence` 更高的行；归一化文本为空的行原样保留，不参与合并。

---

### 附：待办/阻塞

- 本轮未改源码、未 commit；工作树基线 `tests/rules` 12 passed 已实测。
- 阻塞/风险：`link_identities`/`unlink_identity`/`bare_peer_from_session` 的删除结论受归档 tag `archive-tests-scripts-20261211` 内 16+ 处测试与 1 个管理脚本约束；恢复归档测试前不得删除。`_key_fingerprint` 与 `identity_keys_by_prefix` 的删除需分别联动 #2/#3 与 `training_routes.py:296` 兜底分支。
