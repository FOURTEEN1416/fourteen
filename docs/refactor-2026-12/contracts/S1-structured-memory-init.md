# S1 契约卡片 — shisi/memory/legacy/structured_memory.py（L1–354）

> 审计口径：只读源码；本文件是唯一允许的写操作。分支 `wt/refactor-legacy-wechat`，HEAD `e128297`。
> 分片边界：L1–354。L354 为 `@staticmethod` 装饰器，归属下一分片方法 `user_key_from_session`（L355 起）；`bare_peer_from_session`（L360 起）同属下一分片，本卡片只记录、不裁决。

## ① 文件元信息

| 项 | 值 |
|----|----|
| 路径 | `shisi/memory/legacy/structured_memory.py` |
| 总行数 | 1876 行（Get-Content 计数；含尾行） |
| 本分片职责 | 结构化 SQLite 后端 `StructuredMemory` 的模块级路径/备份/实例登记机制，以及类的构造、关闭、建表、列迁移、FTS 自愈初始化流程。 |
| 在生产导入链中的位置 | 按 AGENTS.md §2 Owner Map，`shisi/memory/legacy` 下 WorkingMemory/EpisodicMemory/MemoryPipeline 为**生产路径**（"legacy" 仅表历史迁移，不等于待删）。本文件是 MemoryPipeline 的结构化 SQLite 后端：`memory_pipeline.py:192–195` 在未传入时兜底 `StructuredMemory()`，并被 EpisodicMemory / SemanticMemory / ReflectionEngine / DiarySummarizer 持有；API 生命周期（lifecycle purge/verify/preview/export）、profile 工具、curator、主动模块按需构造或走静态方法。 |
| 排除目录 | `data/archive/`、`大创赛报名以及后期发展/`、`node_modules/`、`frontend/node_modules/`、`.git/`、`backups/` |

## ② 本分片符号表

引用计数口径：内部 = 本文件内命中；外部 = 排除上述目录后的全仓 `.py` 命中。类内方法取其起始行归属分片。

| 符号名 | 类型 | 起始行 | 行数 | 全仓引用点（file:line） | 引用数 |
|--------|------|--------|------|--------------------------|--------|
| `_DB_DEFAULT` | 模块常量 | 23 | 1 | 内部：`structured_memory.py:28`、`:69`；外部：0 | 2（内部） |
| `default_db_path` | 模块 def | 24 | 6 | 外部：`api/lifecycle.py:99`、`api/lifecycle.py:1045`、`proactive/target_eligibility.py:128`；内部：0 调用 | 3 |
| `logger` | 模块变量 | 30 | 1 | 内部：`structured_memory.py:41,43,63,65,80,88,276,300,306,…`；外部：0 | 内部多处 |
| `_write_jsonl_backup` | 模块 def | 31 | 16 | 内部：`structured_memory.py:1002,1032,1133`；外部：0 | 3（内部） |
| `_structured_memory_instances` | 模块变量 | 47 | 1 | 内部：`structured_memory.py:51,52,55,56,59`；外部：0 | 5（内部） |
| `_instances_lock` | 模块变量 | 48 | 1 | 内部：`structured_memory.py:50,54,58`；外部：0 | 3（内部） |
| `_register_structured_memory` | 模块 def | 49 | 4 | 内部：`structured_memory.py:78`；外部：0 | 1（内部） |
| `_unregister_structured_memory` | 模块 def | 53 | 4 | 内部：`structured_memory.py:94`；外部：0 | 1（内部） |
| `_close_all_structured_memory` | 模块 def | 57 | 9 | 内部：`structured_memory.py:66`（`atexit.register`）；外部：0 | 1（内部） |
| `StructuredMemory` | class | 67 | 类体跨分片至文件末 | 外部：`shisi/memory/legacy/__init__.py:8`（re-export，`__all__` L12）；`shisi/memory/legacy/memory_pipeline.py:27`；`api/lifecycle.py:360,370,379,1040`；`api/routers/training_routes.py:292`；`shisi/agent_plane/curator.py:45,68`；`shisi/application/memory_service.py:18,272,317,343`；`tools/builtin/profile_agent_tools.py:215,340,396`；`orchestrator/optimized_orchestrator.py:1601` | 17 |
| `StructuredMemory.__init__` | method | 68 | 13 | 经构造器调用：`memory_pipeline.py:193`、`memory_service.py:19`、`lifecycle.py:365,374,382,1041`、`training_routes.py:294`；内部：0 直接调用 | 外部构造点 6 |
| `StructuredMemory.close` | method | 81 | 14 | 外部：`api/routers/training_routes.py:298`；内部：`structured_memory.py:96`（`__del__`）、注销于 L94 | 2 |
| `StructuredMemory.__del__` | method | 95 | 2 | 外部：0；内部：0 直接调用（GC 触发） | 0 |
| `StructuredMemory._init_db` | method | 97 | 157 | 内部：`structured_memory.py:79`；外部：0 | 1（内部） |
| `StructuredMemory._heal_facts_fts` | method | 254 | 53 | 内部：`structured_memory.py:100`；外部：0 | 1（内部） |
| `StructuredMemory._migrate_chat_history_columns` | method | 307 | 18 | 内部：`structured_memory.py:241`；外部：0 | 1（内部） |
| `StructuredMemory._migrate_user_facts_columns` | method | 325 | 29 | 内部：`structured_memory.py:240`；外部：0 | 1（内部） |

### 外部引用记录（归属下一分片，本卡片不裁决）

- `StructuredMemory.user_key_from_session`（L355 起）：`orchestrator/optimized_orchestrator.py:1602`、`memory_service.py:274,319,345`、`curator.py:69`、`profile_agent_tools.py:216,341,397`。
- `StructuredMemory.facts_near_duplicate`：`curator.py:46`。
- 模块级别名导入：`api/lifecycle.py:95,1044`（`import structured_memory as _sm_mod`）、`proactive/target_eligibility.py:127`（`as sm_mod`）。

## ③ 内部依赖

### 本分片 import 了谁

| 来源 | 符号 | 用途位置（本文件） |
|------|------|--------------------|
| 标准库 `atexit` | `atexit` | L66 注册退出关闭回调 |
| 标准库 `contextlib` | `contextlib` | L302 suppress `OperationalError` |
| 标准库 `json` | `json` | L31/45 等 JSONL 备份序列化 |
| 标准库 `logging` | `logging` | L30 取 logger |
| 标准库 `os` | `os` | L70/71 路径与目录 |
| 标准库 `sqlite3` | `sqlite3` | L72/73/271/302 连接与异常 |
| 标准库 `threading` | `threading` | L48 锁、L75 写锁 |
| 标准库 `contextlib.contextmanager` | `contextmanager` | L617/621（后续分片 `_conn` 上下文管理器） |
| 标准库 `datetime` | `datetime`、`timedelta` | L857/981/1067/1605 等时间计算 |
| 标准库 `typing` | `Any` | L31 等注解 |
| `utils.session_key`（别名 `session_key_mod`） | `session_key_mod` | L562 `split_owner`（后续分片调用点） |
| `utils.local_time` | `local_day_utc_bounds` | L1419/1436（后续分片） |
| `utils.local_time` | `local_text_to_utc_text` | L1473/1565（后续分片） |
| `utils.local_time` | `now_utc_naive` | L41/887/980/1458 |
| `utils.local_time` | `to_utc_naive` | L980（后续分片） |
| `utils.local_time` | `utc_text_to_local_text` | L1464（后续分片） |
| 懒加载 `utils.project_paths` | `PROJECT_ROOT`（L27）、`project_path`（L38） | 缺省路径解析；`pathlib.Path`（L25/L34） |

### 被谁 import（精确 file:line）

| 引用方 | 行 | 导入形态 |
|--------|----|----------|
| `shisi/memory/legacy/__init__.py` | 8 | `from .structured_memory import StructuredMemory`（`__all__` L12 再导出） |
| `shisi/memory/legacy/memory_pipeline.py` | 27 | `from .structured_memory import StructuredMemory` |
| `api/lifecycle.py` | 95 | `from shisi.memory.legacy import structured_memory as _sm_mod` |
| `api/lifecycle.py` | 360, 370, 379, 1040 | `from shisi.memory.legacy.structured_memory import StructuredMemory` |
| `api/lifecycle.py` | 1044 | `from shisi.memory.legacy import structured_memory as _sm_mod` |
| `api/routers/training_routes.py` | 292 | `from shisi.memory.legacy.structured_memory import StructuredMemory` |
| `proactive/target_eligibility.py` | 127 | `from shisi.memory.legacy import structured_memory as sm_mod` |
| `shisi/agent_plane/curator.py` | 45, 68 | `from shisi.memory.legacy.structured_memory import StructuredMemory` |
| `shisi/application/memory_service.py` | 18, 272, 317, 343 | `from shisi.memory.legacy.structured_memory import StructuredMemory` |
| `tools/builtin/profile_agent_tools.py` | 215, 340, 396 | `from shisi.memory.legacy.structured_memory import StructuredMemory` |
| `orchestrator/optimized_orchestrator.py` | 1601 | `from shisi.memory.legacy.structured_memory import (StructuredMemory,)` |

## ④ 可删候选

> 裁决仅按代码事实；已显式排查四类隐形引用：`__all__` re-export（本文件无 `__all__`，仅 `legacy/__init__.py:8` 再导出类）、`getattr(obj,"名")`（全仓扫描无 S1 私有符号/私有方法名命中）、字符串形式动态 import（无 `importlib`/`__import__` 指向本模块）、`try/except ImportError` 兜底分支（相关分支未引用本模块）。

| 符号 | 行号区间 | 行数 | 零引用证据 | 置信度 |
|------|----------|------|------------|--------|
| `StructuredMemory._degraded`（写-only 属性，非独立 def） | 76 | 1 | 全仓 grep `_degraded`：本文件仅 L76 赋值一处，无任何读取点；`getattr` 字符串扫描无 `"_degraded"`；其余命中为 `_model_degraded_event_day` / `AUTH_STATE_DEGRADED` 等无关标识。 | 中 |
| `StructuredMemory.__del__` | 95–96 | 2 | grep `__del__` 全仓仅本文件 2 行；无显式调用；关闭职责由 atexit `_close_all_structured_memory`（L57–66）与显式 `close`（L81–94）承担。注意：删除后未被 atexit 追踪的实例只能靠 GC 回收。 | 低 |
| `_register_structured_memory` | 49–52 | 4 | 外部 grep 0 命中；仅 `__init__` L78 调用。与实例表/锁/注销/atexit 回调同属一套注册-退出机制，**不可独立拆除**，否则 atexit 关闭链失效。 | 低（机制内私有件，非死码） |
| `_unregister_structured_memory` | 53–56 | 4 | 外部 grep 0 命中；仅 `close` L94 调用；同上机制内私有件，不可独立删除。 | 低（机制内私有件，非死码） |
| `_heal_facts_fts` | 254–306 | 53 | 外部 grep 0 命中；仅 `_init_db` L100 调用。属 FTS 虚表残缺自愈防护路径，生产启动时执行，删除会失去 schema 防护。 | 低（不建议删） |

**小结**：本分片无高置信度可删符号；唯一代码事实级"零读"项是 `_degraded`（L76 单行赋值）。其余私有件均在内部闭环或承担生产防护/关闭职责，删除需连带评估整套机制，不建议在 S1 切片内动手。

## ⑤ 必须保留（生产调用链证据）

1. **`StructuredMemory` 类本体**：生产装配链——`memory_pipeline.py:192–195` 未传入时兜底 `structured_memory = StructuredMemory()`，注入 EpisodicMemory（L203）/ SemanticMemory（L204）/ DiarySummarizer（L209–212）/ ReflectionEngine（L219–222）；`memory_service.py:17–19` 构造缺省后端；`lifecycle.py:365,374,382,1041` 账号 purge/verify/preview/export 四场景按需构造；`training_routes.py:294` 身份组兜底解析构造。
2. **`default_db_path`**：`lifecycle.py:99`（`_default_paths` 解析缺省 SQLite）、`lifecycle.py:1045`（`_export_sm` 兜底路径）、`target_eligibility.py:128`（`default_memory_db` 运行时取路径）三处运行时依赖。
3. **`close` + 注册/退出机制**：`training_routes.py:298` 显式 `memory.close()`；L66 `atexit.register(_close_all_structured_memory)` 兜底关闭全部实例；`_register`/`_unregister`/实例表/锁是该机制的状态载体。`_write_jsonl_backup` 供 L1002（回收站过期）、L1032（水印清理）、L1133（事实去重）在删除前落 JSONL 备份。
4. **`_init_db` 及其迁移/自愈方法**：启动建表、历史列迁移、FTS 自愈是后续全部事实/对话/提醒/反思读写的 schema 前提；`_migrate_chat_history_columns`、`_migrate_user_facts_columns`、`_heal_facts_fts` 均被 `_init_db` 顺序调用（L239–241、L100）。

## ⑥ 行为契约草案（可直接翻译 pytest）

1. **构造-路径解析**：输入 `db_path: str | None = None`。缺省取 `_DB_DEFAULT`（`./data/sqlite.db`）；相对路径挂 `PROJECT_ROOT`（`default_db_path` L27–29），实例内再 `os.path.abspath` 归一化；父目录不存在则 `os.makedirs(..., exist_ok=True)`。
2. **构造-连接与副作用**：建立 `sqlite3.connect(db_path, timeout=10, check_same_thread=False)`，`row_factory = sqlite3.Row`，执行 `PRAGMA journal_mode=WAL`；实例加入 `_structured_memory_instances`（持 `_instances_lock`）；调用 `_init_db` 完成建表/迁移/自愈；写日志 `StructuredMemory ready: <db_path>`。
3. **`close()` 幂等关闭**：未关闭则取 `_write_lock`，关闭 `_connection`（关闭异常仅 `logger.warning`，不外抛），置 `_connection=None`、`_closed=True`，并从实例表注销；重复进入直接返回。
4. **`__del__` 关闭**：`__del__` 调用 `close()`，不额外吞/抛异常。
5. **`_init_db` 建表与清理**：建 11 张表（`user_facts`/`chat_history`/`fact_deletion_watermarks`/`user_identity_map`/`memory_extraction_progress`/`reminders`/`pending_intents`/`persona_evolution_log`/`reflections`/`trace_log`）及配套索引；补 `chat_history`/`user_facts` 历史列与 `reflections.character_id`；DROP 遗留表 `pending_events`/`affinity_log`/`emotion_trajectory`/`working_memory`/`sessions`；最后 `conn.commit()`。
6. **`_heal_facts_fts(conn)` 自愈**：检测虚表 `user_facts_fts` 残缺（`user_facts_fts_config` 缺失/空）时，补齐四张 shadow 表（`_data`/`_idx`/`_docsize`/`_config`）并重建 FTS5 虚表；全过程异常捕获后记 `logger.error`，不向 `_init_db` 外抛。
7. **列迁移幂等**：`_migrate_chat_history_columns` / `_migrate_user_facts_columns` 以 `PRAGMA table_info` 为准，缺列才 `ALTER TABLE ADD COLUMN`；分别建 `idx_chat_session_character`、`idx_user_facts_user_key`；后者另建 `memory_recycle_bin` 表。
8. **退出兜底**：进程退出时 atexit 回调 `_close_all_structured_memory()` 遍历实例表副本逐个 `close()`；单实例关闭异常（`logger.warning`）不阻断其余实例关闭。

## 阻塞 / 风险

- **跨分片归属**：类体延续至文件末（1876 行），S1 仅覆盖初始化/建表/迁移/关闭；公开方法与静态方法归属 S2+，本卡片未裁决，引用点见 §② 外部引用记录。
- **`_degraded` 写-only 存疑**：代码事实零读，但可能是预留状态；删除前建议核对分支历史 / `docs/DELETION_LOG.md`，确认非未接线的降级开关。
- **测试覆盖薄**：`tests/rules/` 0 命中 `structured_memory`（现役门禁 `py -3.12 -m pytest tests/rules -q` 12 passed）；任何删除后该门禁不能替代 schema 级验证，需补建表/迁移/FTS 自愈回归用例。
- **隐式引用已排查**：本文件无 `__all__`；`getattr` 字符串名扫描无 S1 私有符号；无 `importlib`/`__import__` 动态导入本模块；`except ImportError` 兜底分支未引用本模块（grep 证据见 §④）。
- **环境**：本工作树 `D:\Desktop\ai-girlfriend-refactor`（分支 `wt/refactor-legacy-wechat`，HEAD `e128297`）；主检出 `D:\Desktop\ai-girlfriend` 有另一窗口支付/对账在制品，未触碰。
