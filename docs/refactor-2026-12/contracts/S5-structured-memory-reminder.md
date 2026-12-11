# S5 契约卡片 — `structured_memory.py` 提醒 CRUD / pending intent 澄清状态机 / owner 合规删除与导出 / 健康检查

> 采集基线：worktree `D:\Desktop\ai-girlfriend-refactor` @ `e128297`（分支 `wt/refactor-legacy-wechat`），2026-12-11 实测。
> 扫描口径：`rg -n -w <符号>`，排除 `data/archive/`、`大创赛报名以及后期发展/`、`frontend/node_modules/`、`node_modules/`、`.git/`、`backups/`；另显式核查 `__all__`、`getattr` 动态取属性、字符串动态 import（`__import__`/`importlib`）、`try/except ImportError` 四类隐形引用。
> 分片归属：顶层 `def`/类属性（含类内 `def`，取起始行）落在 1457–1869 区间者归本分片；`health_check` 起始行 1869，方法体延至 1876，随本分片归属。

---

## ① 文件元信息

| 项 | 内容 |
|----|------|
| 路径 | `shisi/memory/legacy/structured_memory.py` |
| 总行数 | 1876 行代码（EOF 1877）；本分片区间 **1457–1876**（420 行） |
| 类/模块 | 模块级 `StructuredMemory`（`structured_memory.py:67`），SQLite 结构化记忆唯一写入口（user_facts / chat_history / reflections / reminders / pending_intents 等表 CRUD、身份组与抽取水位） |
| 生产导入链位置 | `MemoryPipeline`（`shisi/memory/legacy/memory_pipeline.py:27`）实例化并持有 `self.sm`；`MemoryService`（`shisi/application/memory_service.py:18`）装配；经 orchestrator `components["memory"].structured_memory` 暴露给编排器、路由与工具层；`api/lifecycle.py` 用于 owner 数据 purge / 计数 / 导出。包出口见 `shisi/memory/legacy/__init__.py:8`（仅 re-export 类，方法经实例访问） |
| 本分片职责一句话 | 覆盖：提醒事项创建/查询/到期/记账/取消/改期/恢复全生命周期；pending_intents 澄清槽位的合并、读取、结案、过期清理；owner 合规删除（purge）、对话导出分页、行数核验（含回收站与裸 peer 残留）；以及结构化库连接健康检查 |

---

## ② 本分片符号表

引用点口径：代码引用（`.py`，不含 docs/LOG/aoci 历史叙述）；"内部"指同文件内调用。

| # | 符号名 | 类型 | 起始行 | 行数 | 全仓引用点（file:line） | 引用数 |
|---|--------|------|--------|------|--------------------------|--------|
| 1 | `_now_utc` | 静态方法 | 1457 | 2 | `structured_memory.py:1496,1507,1603,1651,1664,1672`（内部自调） | 6（内 6） |
| 2 | `_reminder_row_for_display` | 静态方法 | 1460 | 6 | `structured_memory.py:1494,1532,1546,1579`（内部自调） | 4（内 4） |
| 3 | `add_reminder` | 实例方法 | 1466 | 16 | `proactive/reminder_delivery.py:269`（`getattr` 守卫）；`tools/builtin/reminder_tool.py:88`；`tools/builtin/extra_tools.py:281` | 3（外 3） |
| 4 | `get_pending_reminders` | 实例方法 | 1482 | 13 | `proactive/proactive_hooks.py:28,33,35`（`getattr` 探针）,`:93`（调用）；`tools/builtin/reminder_tool.py:142` | 5（外 5） |
| 5 | `get_due_reminders` | 实例方法 | 1495 | 11 | `proactive/reminder_delivery.py:61` | 1（外 1） |
| 6 | `mark_reminder_result` | 实例方法 | 1506 | 19 | `proactive/reminder_delivery.py:74,95,157,169`；`structured_memory.py:1526`（内部经 `mark_reminder_triggered` 委托） | 5（外 4 内 1） |
| 7 | `mark_reminder_triggered` | 实例方法 | 1525 | 2 | 无 | 0 |
| 8 | `get_reminder` | 实例方法 | 1527 | 6 | `tools/builtin/reminder_tool.py:202,228` | 2（外 2） |
| 9 | `list_reminders` | 实例方法 | 1533 | 16 | `tools/builtin/reminder_tool.py:140` | 1（外 1） |
| 10 | `cancel_reminder` | 实例方法 | 1549 | 11 | `tools/builtin/reminder_tool.py:200` | 1（外 1） |
| 11 | `reschedule_reminder` | 实例方法 | 1560 | 20 | `tools/builtin/reminder_tool.py:216` | 1（外 1） |
| 12 | `restore_reminder` | 实例方法 | 1580 | 12 | `tools/builtin/reminder_tool.py:227` | 1（外 1） |
| 13 | `_PENDING_INTENT_TTL_MIN` | 类属性 | 1592 | 1 | `structured_memory.py:1601`（`upsert_pending_intent` 默认参数） | 1（内 1） |
| 14 | `upsert_pending_intent` | 实例方法 | 1593 | 51 | `orchestrator/optimized_orchestrator.py:708` | 1（外 1） |
| 15 | `get_active_pending_intent` | 实例方法 | 1644 | 15 | `proactive/proactive_hooks.py:81`；`orchestrator/optimized_orchestrator.py:600` | 2（外 2） |
| 16 | `resolve_pending_intent` | 实例方法 | 1659 | 8 | `orchestrator/optimized_orchestrator.py:704,742,753,781,809` | 5（外 5） |
| 17 | `expire_stale_intents` | 实例方法 | 1667 | 9 | `proactive/reminder_delivery.py:443` | 1（外 1） |
| 18 | `purge_owner_data` | 实例方法 | 1676 | 76 | `api/lifecycle.py:366` | 1（外 1） |
| 19 | `export_owner_chats_page` | 实例方法 | 1752 | 15 | `api/lifecycle.py:1049` | 1（外 1） |
| 20 | `_has_table` | 静态方法 | 1767 | 5 | `structured_memory.py:983,1014,1710,1712,1714,1717,1719,1721,1725,1786,1827,1829,1833,1835,1855,1860`（内部自调） | 16（内 16） |
| 21 | `_owner_resolution` | 实例方法 | 1772 | 19 | `structured_memory.py:1795,1849`（内部自调） | 2（内 2） |
| 22 | `count_owner_rows` | 实例方法 | 1791 | 54 | `api/lifecycle.py:385,1068`；`structured_memory.py:1852`（内部经 `verify_owner_purged` 委托） | 3（外 2 内 1） |
| 23 | `verify_owner_purged` | 实例方法 | 1845 | 24 | `api/lifecycle.py:376` | 1（外 1） |
| 24 | `health_check` | 实例方法 | 1869 | 8 | `observability/health.py:95`（注册心跳）；`shisi/memory/legacy/memory_pipeline.py:1141`（直接调 `self.sm.health_check()`）；`orchestrator/optimized_orchestrator.py:2129`（`hasattr` 派发）；`utils/health_check.py:31`（`hasattr` 派发）；`api/run_api.py:74`（`getattr` 探针）；`shisi/application/memory_service.py:406`（经 pipeline 委托） | 6（外 6） |

---

## ③ 内部依赖

### 3.1 本文件 import 了谁

**模块级（`structured_memory.py:1-21`）**

| 来源 | 符号 |
|------|------|
| 标准库 | `atexit`、`contextlib`、`json`、`logging`、`os`、`sqlite3`、`threading`、`contextlib.contextmanager`、`datetime.datetime`、`datetime.timedelta`、`typing.Any` |
| 本仓 | `utils.session_key as session_key_mod`（`:14`，本分片内未直接使用，引用点在 562，属 S2/S3 区间） |
| 本仓 | `utils.local_time`：`local_day_utc_bounds`、`local_text_to_utc_text`、`now_utc_naive`、`to_utc_naive`、`utc_text_to_local_text`（`:15-21`） |

**本分片方法内实际使用的时间工具**

| 工具 | 位置 | 用途 |
|------|------|------|
| `now_utc_naive` | `structured_memory.py:1458`（`_now_utc`） | 生成 naive UTC 时间串 |
| `utc_text_to_local_text` | `structured_memory.py:1464`（`_reminder_row_for_display`） | 展示层把 `trigger_time`/`delivered_at` 转回本地时间 |
| `local_text_to_utc_text` | `structured_memory.py:1473`（`add_reminder`）、`:1565`（`reschedule_reminder`） | 入库前把本地文本时间转 UTC |

### 3.2 被谁 import（全仓 file:line）

| 引用方 | 行号 | 取的符号 |
|--------|------|----------|
| `shisi/memory/legacy/__init__.py` | 8 | `StructuredMemory`（包出口） |
| `shisi/memory/legacy/memory_pipeline.py` | 27 | `StructuredMemory` |
| `api/lifecycle.py` | 95, 360, 370, 379, 1040, 1044 | 模块别名 / `StructuredMemory`（owner purge、核验、导出链） |
| `api/routers/training_routes.py` | 292 | `StructuredMemory` |
| `orchestrator/optimized_orchestrator.py` | 1601 | `StructuredMemory`（按需符号，静态方法 `user_key_from_session`） |
| `proactive/target_eligibility.py` | 127 | 模块别名 `sm_mod`（`default_db_path`） |
| `shisi/agent_plane/curator.py` | 45, 68 | `StructuredMemory` |
| `shisi/application/memory_service.py` | 18, 272, 317, 343 | `StructuredMemory` |
| `tools/builtin/profile_agent_tools.py` | 215, 340, 396 | `StructuredMemory` |

**隐形引用核查结论**
- `__all__`：本文件无 `__all__`；包出口仅 `StructuredMemory` 类（`__init__.py:11-16`），本分片方法无字符串名导出。
- `getattr`：全仓 `getattr(...)` 扫描后，落到本分片方法的动态取属性为下表已列站点（`proactive_hooks.py:28/33/35`、`reminder_delivery.py:269`、`optimized_orchestrator.py:2127`、`utils/health_check.py:29`、`api/run_api.py:73`）；其余 `getattr` 指向记忆/编排器其他属性，与本分片无关。
- 动态 import：全仓 `__import__`/`importlib` 命中均不加载本模块（`profile_agent_tools.py:555` 为 `__import__("asyncio")`；`persona_extractor/web_enricher.py` 为 crawl4ai 探测）。
- `try/except ImportError`：命中站点均为可选依赖降级，无经名字回退取本分片方法的路径。

---

## ④ 可删候选

> 判删口径：除"def"定义行外，代码仓内（`.py` + `frontend/src`）零调用点，且未被 `__all__`/`getattr`/动态 import/ImportError 回退引用。证据模式：`rg -n -w <符号>`，排除 `data/`、`archive/`、`大创赛报名以及后期发展/`、`node_modules/`、`.git/`、`backups/`、`docs/`。

| # | 符号 | 行号区间 | 行数 | 零引用证据（模式 + 命中 + 结论） | 置信度 |
|---|------|----------|------|--------------------------------|--------|
| C1 | `mark_reminder_triggered` | 1525–1526 | 2 | `rg -w mark_reminder_triggered --type py`：1 命中（仅 `structured_memory.py:1525` 定义行）；`tests/` 0 命中；`frontend/src` 0 命中；字符串字面量 `"mark_reminder_triggered"` 0 命中；无 `__all__` 导出；无 `importlib`/`__import__` 加载；内部 0 调用（1526 委托 `mark_reminder_result`，反向无调用方）。结论：全仓零外部调用点，是 `mark_reminder_result(reminder_id, delivered=True)` 的 2 行别名。 | **高** |

**同族核查结论（其余提醒家族均有活口，不建议删）**
- 写入：`add_reminder`（1466）三处外部活口——投递器尾段续投 `reminder_delivery.py:269`、`ReminderTool` `reminder_tool.py:88`、`SchedulerReminderTool` `extra_tools.py:281`。
- 查询：`get_pending_reminders`（1482）供主动素材钩子 `proactive_hooks.py:93` 与查询工具 `reminder_tool.py:142`；`get_due_reminders`（1495）供投递器轮询 `reminder_delivery.py:61`；`list_reminders`（1533）供"含已完结"查询 `reminder_tool.py:140`；`get_reminder`（1527）供取消/恢复回执读行 `reminder_tool.py:202,228`。
- 生命周期：`cancel_reminder`（1549）/`reschedule_reminder`（1560）/`restore_reminder`（1580）均被 `ReminderManageTool` 直接调用（`reminder_tool.py:200,216,227`），是 W3 块5 落地的取消/改期/显式恢复链路，**不得删**。
- pending intent 家族（`upsert_pending_intent`/`get_active_pending_intent`/`resolve_pending_intent`/`expire_stale_intents`）与 owner 合规链（`purge_owner_data`/`export_owner_chats_page`/`count_owner_rows`/`verify_owner_purged`/`health_check`）全部有外部活口，见 §⑤。
- 内部辅助：`_now_utc`、`_reminder_row_for_display`、`_has_table`、`_owner_resolution`、`_PENDING_INTENT_TTL_MIN` 只服务上述活口方法，随父方法保留，不单独判删。

---

## ⑤ 必须保留（生产调用链证据）

下列符号有可点开的生产调用点，删除将直接打断在线链路；其中 owner purge / 核验 / 导出属数据隐私与多用户隔离硬约束链（AGENTS §3），无等价替代前一律保留。

1. **提醒投递闭环：`add_reminder`（1466）→ `get_due_reminders`（1495）→ `mark_reminder_result`（1506）**
   - `reminder_delivery.py:61` 每分钟轮询到期提醒；`:74,95,157,169` 按投递结果记账（成功置 delivered，失败累加 fail_count，3 次判死）；`:269` 尾段续投入队。`reminder_tool.py:88` 与 `extra_tools.py:281` 为工具层创建入口。四者构成"设得到、轮得到、记得到失败"的完整闭环，缺一即静默退化。
2. **提醒查询与生命周期：`get_pending_reminders`（1482）/ `list_reminders`（1533）/ `get_reminder`（1527）/ `cancel_reminder`（1549）/ `reschedule_reminder`（1560）/ `restore_reminder`（1580）**
   - `proactive_hooks.py:93` 取未到期提醒注入主动素材；`reminder_tool.py:140,142` 查询；`:200,216,227` 取消/改期/恢复，`:202,228` 读回执行。取消/改期/恢复均带 `session_key` 归属谓词，只作用于本人；`restore_reminder` 是 failed/cancelled 行唯一显式复活入口。
3. **pending intent 澄清状态机：`upsert_pending_intent`（1593）/ `get_active_pending_intent`（1644）/ `resolve_pending_intent`（1659）/ `expire_stale_intents`（1667）**
   - `optimized_orchestrator.py:600` 读待澄清任务供 L0 晋级判据；`:708` 槽位合并写入；`:704,742,753,781,809` 按工具真实成败结案（fulfilled / cancelled），失败须留 pending；`proactive_hooks.py:81` 取未答澄清追问；`reminder_delivery.py:443` 节流清理过期意图。15 分钟 TTL（`_PENDING_INTENT_TTL_MIN`，1592）与两轮上限语义由该家族承担。
4. **合规删除链：`purge_owner_data`（1676）**
   - `api/lifecycle.py:366` 经 `_memory_sqlite_purge` 调用，列入生命周期作业阶段表 `lifecycle.py:761-762`；单事务删除 chat_history / reflections / reminders / pending_intents / memory_extraction_progress / user_facts / fact_deletion_watermarks 及 `_has_table` 守卫的可选画像/偏好表，覆盖裸 peer 遗留键。账号注销（`auth_routes.py:361` `POST /account/delete` → `self_service_delete`）依赖本方法完成结构化库清除。
5. **行数核验与导出：`count_owner_rows`（1791）/ `verify_owner_purged`（1845）/ `export_owner_chats_page`（1752）**
   - `lifecycle.py:385` 预览归属计数、`:1068` 注销核验前计数；`:376` `verify_owner_purged` 以计数为底另核回收站与裸 peer 残留；`:1049` 对话分页导出，经 `auth_routes.py:372`（manifest）与 `:389`（`/account/export/chats`）对外提供。核验残留即不得宣称 deleted（`lifecycle.py` 作业账语义）。
6. **连接健康检查：`health_check`（1869）**
   - `observability/health.py:95` 注册进全局心跳；`memory_pipeline.py:1141` 聚合进 pipeline 健康态；`optimized_orchestrator.py:2129`、`utils/health_check.py:31` 以 `hasattr` 泛化派发；`api/run_api.py:74` 装配期探针；`memory_service.py:406` 经 pipeline 委托。心跳缺此组件会在状态中心静默缺位。

---

## ⑥ 行为契约草案（断言式，可直接翻译 pytest）

1. **提醒创建与时区**：`add_reminder(content, trigger_time, session_key, user_id)` 在 `trigger_time` 非空时先经 `local_text_to_utc_text` 转 UTC 再入库；`trigger_time` 可空；返回 `lastrowid`；写入行带 `session_key`/`user_id` 归属列。
2. **到期查询谓词**：`get_due_reminders(now_utc=None)` 只返回 `active=1 AND triggered=0 AND status='pending' AND session_key != '' AND trigger_time IS NOT NULL AND trigger_time <= now_utc` 的行，按 `trigger_time` 升序；`now_utc` 缺省用 `_now_utc()`；返回行经 `_reminder_row_for_display` 把时间列转本地文本。
3. **投递结果记账**：`mark_reminder_result(reminder_id, delivered=True)` 置 `triggered=1, status='delivered', delivered_at=now`；`delivered=False` 累加 `fail_count`，当 `fail_count+1 >= 3` 时置 `status='failed', active=0`，否则状态不变；记账后 commit。
4. **取消 / 改期 / 恢复归属与状态约束**：`cancel_reminder` 空 `session_key` 返回 `False`，只取消本人且非 `delivered` 的行，`rowcount>0` 返回 `True`；`reschedule_reminder` 空 `session_key`/`trigger_time` 返回 `None`，仅对本人、非 `delivered` 行改期并重置 `status='pending', active=1, fail_count=0`，返回展示行，未命中返回 `None`；`restore_reminder` 仅复活本人且 `status ∈ ('failed','cancelled')` 的行，`delivered` 行不可复活，返回 `rowcount>0`。
5. **pending intent TTL / 合并 / 过期 / 结案**：`upsert_pending_intent` TTL 默认 `_PENDING_INTENT_TTL_MIN=15` 分钟；同会话存在 `status='active'` 行时走 UPDATE 合并（UPDATE 分支必须 commit），否则 INSERT；`get_active_pending_intent` 读时若 `expires_at <= _now_utc()` 则置 `expired` 并返回 `None`；`resolve_pending_intent` 只结案 `active` 行；`expire_stale_intents` 批量置过期并返回影响行数。
6. **purge 事务与覆盖表**：`purge_owner_data` 单事务 `BEGIN IMMEDIATE`，异常回滚后重抛；键集 = 显式 `session_keys` ∪ 已知 `chat_history.session_id` 中 `owner_id:` 前缀者 ∪ `bare_peers`；删除覆盖 `chat_history`/`reflections`/`reminders`/`pending_intents`/`memory_extraction_progress`/`user_facts`/`fact_deletion_watermarks` 及 `_has_table` 守卫的可选表；`bare_peers` 聊天记录删除排除 `owner_id:` 前缀行；返回各表删除计数 dict，并写 WARNING 日志（含 owner 前缀与计数）。
7. **行数核验与导出分页**：`count_owner_rows` 按 `uid_prefix` + 显式键 + 裸 peer 解析键集，`reminders`/`pending_intents` 计数 = `session_key` 匹配数 + `user_id` 匹配数；`verify_owner_purged` 以 `count_owner_rows` 为底，另核 `memory_recycle_bin` 与裸 peer `chat_history`，无 `daily_summaries` 表时移除该键。`export_owner_chats_page` 把 `limit` 钳制在 `[1,1000]`；按 `id < before_id` 倒序取页后反序返回；`messages` 满 `limit` 时 `next_before_id` 取首行 id，否则为 `None`。
8. **健康检查降级**：`health_check` 连接库执行 `SELECT 1` 成功返回 `{'connected': True, 'path': self.db_path}`；任何异常记 `logger.exception` 后返回 `{'connected': False, 'error': 'db_check_failed'}`，不向上抛。

---

## ⑦ 阻塞 / 风险

- **R1（归档测试未在工作树扫描）**：全量测试已归档至 tag `archive-tests-scripts-20261211`（见 AGENTS §4.3），本分片符号在归档用例中的覆盖未逐一枚举；已知 `test_w3_reminder_lifecycle.py` 覆盖 cancel/reschedule/list/restore，未提及 `mark_reminder_triggered`。落地删除 C1 前，若恢复全量测试须重新 `rg -w mark_reminder_triggered` 复核。
- **R2（合规链不可拆散）**：`purge_owner_data` / `count_owner_rows` / `verify_owner_purged` / `export_owner_chats_page` 属数据隐私与多用户隔离硬约束链；`_has_table`、`_owner_resolution` 为其内部依赖，随父方法保留。无等价替代且无全仓零引用证据前，不得判删。
- **R3（3 次判死是刻意设计）**：`mark_reminder_result` 失败 3 次置 `failed`/`active=0` 来自 W3 块5 裁决（aoci 993：`DECISION_LEDGER:115`），不得改成无限重试；`restore_reminder` 是判死后唯一显式复活入口。
- **R4（纵深缺口，属加固非删除）**：`get_pending_reminders` 的 `session_key=""` 默认宽分支当前调用方均显式传键；`get_reminder` SQL 层无 `session_key` 归属谓词（工具侧已先校验归属）。二者是纵深加固点，收紧谓词与默认分支属安全改进，不构成删除候选。
- **阻塞项**：无。
