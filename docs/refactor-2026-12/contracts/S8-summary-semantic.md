# S8 契约卡片 — `conversation_summarizer.py`（对话滚动摘要）/ `semantic_memory.py`（事实门面）/ `_legacy_semantic_memory.py`（re-export shim）

> 采集基线：worktree `D:\Desktop\ai-girlfriend-refactor` @ `e128297`（分支 `wt/refactor-legacy-wechat`），2026-12-11 只读源码审计。
> 扫描口径：`git grep -n -w <符号>`（`*.py`），排除 `data/archive/`、`大创赛报名以及后期发展/`、`frontend/node_modules/`、`node_modules/`、`.git/`、`backups/`；另显式核查 `__all__` re-export、`getattr`/`hasattr` 内省、字符串动态 import（`importlib`/`__import__`）、`try/except ImportError` 四类隐形引用。
> 相邻卡片交叉引用：S3（`structured_memory.py` 事实增删查改）、S4（`structured_memory.py` 聊天/去重/反思）；依赖基线 `docs/refactor-2026-12/DEPGRAPH.md`。
> 本卡只裁决代码事实；被现行 pytest 用例锁定的行为不判删。未改任何源码、未 commit。

---

## ① 文件元信息

### 1.1 `shisi/memory/legacy/conversation_summarizer.py`

| 项 | 内容 |
|----|------|
| 文件路径 | `shisi/memory/legacy/conversation_summarizer.py` |
| 总行数 | 311 物理行（任务预估约 306；实测 311） |
| 在生产导入链中的位置 | `MemoryPipeline.__init__` 构造并持有 `self.summarizer`（`shisi/memory/legacy/memory_pipeline.py:22,225-228`）；`ShisiMemoryService.summarizer` 属性透出（`shisi/application/memory_service.py:104-105`）；历史上下文主链经 orchestrator 异步取数（`orchestrator/optimized_orchestrator.py:1039-1044`）→ service `get_chat_context`（`memory_service.py:209-216`）→ pipeline `get_chat_context`（`memory_pipeline.py:709-727`）→ 本类 `get_chat_context`（`memory_pipeline.py:722`）；归档快照路径调本类 `_summarize`（`memory_pipeline.py:1026`）。另有两处方法内延迟 import 取静态方法 `_source_rows`（`_legacy_diary_summarizer.py:157,160`；`_legacy_episodic_memory.py:65,66`）。 |
| 职责一句话 | 长历史对话的滚动压缩：近期 N 条保留原文，更早部分走 LLM 摘要；内存 + SQLite 双层摘要缓存；非阻塞后台刷新；摘要不可用时降级为近期原话摘录。 |

### 1.2 `shisi/memory/legacy/semantic_memory.py`

| 项 | 内容 |
|----|------|
| 文件路径 | `shisi/memory/legacy/semantic_memory.py` |
| 总行数 | 247 物理行（任务预估约 245；实测 247） |
| 在生产导入链中的位置 | `MemoryPipeline.__init__` 构造并持有 `self.semantic`（`memory_pipeline.py:26,204`）；实例同时喂给 `ConflictDetector`（`memory_pipeline.py:215-217`）；`ShisiMemoryService.semantic` 属性透出（`memory_service.py:92-93`）；orchestrator 经 `getattr(memory, "semantic")` 取实例注入 `ShisiKnowledgeAdapter(semantic_memory=…)`（`orchestrator/_init_mixin.py:329,333`）。包级 re-export 见 `legacy/__init__.py:7,14`。 |
| 职责一句话 | 向量记忆（vm）+ 结构化记忆（sm）之上的事实读写/检索门面：写回执聚合、身份键过滤、向量与结构化双路召回分发；自身不落库、不持独立存储。 |

### 1.3 `shisi/memory/legacy/_legacy_semantic_memory.py`（纯 shim）

| 项 | 内容 |
|----|------|
| 文件路径 | `shisi/memory/legacy/_legacy_semantic_memory.py` |
| 总行数 | 3 物理行 / 2 条语句（第 1 行 import，第 2 行空行，第 3 行 `__all__`） |
| 在生产导入链中的位置 | 唯一 importer：`shisi/memory/legacy/conflict_detector.py:6`（`from ._legacy_semantic_memory import SemanticMemory`），类型注解复用（`conflict_detector.py:10`）；shim 仅做 `from .semantic_memory import SemanticMemory` + `__all__` 中转，无任何自有逻辑。 |
| 职责一句话 | 历史命名遗留的中转层：把 `SemanticMemory` 从 `semantic_memory.py` 再导出给 `conflict_detector.py`。 |

---

## ② 符号表

> 引用数 = 本分片文件之外的 distinct `file:line` 引用点（含 getattr/hasattr 内省点与延迟 import）；类内自调用另注。

### 2.1 `conversation_summarizer.py`

| 符号名 | 所属文件 | 类型 | 起始行 | 行数 | 全仓引用点（file:line） | 外部引用数 |
|--------|----------|------|--------|------|--------------------------|------------|
| `SUMMARY_PROMPT` | conv | 模块级常量 | 15 | 10（15–24） | 内部：`:276`（`.format` 渲染） | 0 |
| `ConversationSummarizer` | conv | 类 | 25 | 287（25–311） | 导入/构造：`memory_pipeline.py:22,225`；`tests/rules/test_summary_refresh_contract.py:6,29`；静态方法中转：`_legacy_diary_summarizer.py:157,160`；`_legacy_episodic_memory.py:65,66` | 6 个 file:line 点 |
| `__init__` | conv | 实例方法 | 26 | 27（26–52） | 构造：`memory_pipeline.py:225`；`tests/rules/test_summary_refresh_contract.py:29` | 2 |
| `_message_key` | conv | staticmethod | 53 | 6（53–58） | 内部：`:81,87,190,191,236,237` | 0 |
| `_prefix_hash` | conv | staticmethod | 59 | 4（59–62） | 内部：`:61,91,192,238` | 0 |
| `_segment_hash` | conv | classmethod | 63 | 6（63–68） | 内部：`:67,94,193,239` | 0 |
| `_reuse_summary` | conv | 实例方法 | 69 | 28（69–96） | 内部：`:174,178` | 0 |
| `_persistent_get` | conv | 实例方法 | 97 | 25（97–121） | 内部：`:177` | 0 |
| `_persistent_put` | conv | 实例方法 | 122 | 36（122–157） | 内部：`:201,247` | 0 |
| `get_chat_context` | conv | 公开实例方法 | 158 | 47（158–204） | `memory_pipeline.py:722`；`tests/rules/test_summary_refresh_contract.py:31,38,49` | 4 |
| `_schedule_refresh` | conv | 实例方法 | 205 | 21（205–225） | 内部：`:185` | 0 |
| `_refresh` | conv | 实例方法 | 226 | 22（226–247） | 内部：`:217` | 0 |
| `_format_history` | conv | 实例方法 | 248 | 14（248–261） | 内部：`:165` | 0 |
| `_source_rows` | conv | staticmethod | 262 | 10（262–271） | 外部静态调用：`_legacy_diary_summarizer.py:160`；`_legacy_episodic_memory.py:66`；内部：`:275,287` | 2 |
| `_summarize` | conv | 实例方法 | 272 | 14（272–285） | 外部：`memory_pipeline.py:1026`；内部：`:187,232` | 1 |
| `_fallback_excerpt` | conv | 实例方法 | 286 | 5（286–290） | 内部：`:203` | 0 |
| `clear_cache` | conv | 公开实例方法 | 291 | 21（291–311） | 无（详见 §④ 候选 1） | 0 |

### 2.2 `semantic_memory.py`

| 符号名 | 所属文件 | 类型 | 起始行 | 行数 | 全仓引用点（file:line） | 外部引用数 |
|--------|----------|------|--------|------|--------------------------|------------|
| `SemanticMemory` | sem | 类 | 9 | 239（9–247） | 导入/构造：`memory_pipeline.py:26,204`；包出口：`legacy/__init__.py:7,14`；经 shim 引用：`conflict_detector.py:6`（import）、`:10`（类型注解） | 5 |
| `__init__` | sem | 实例方法 | 10 | 4（10–13） | 构造：`memory_pipeline.py:204` | 1 |
| `_hash` | sem | staticmethod | 14 | 3（14–16） | 内部：`:48,115` | 0 |
| `_accepts_user_key` | sem | staticmethod | 17 | 7（17–23） | 内部：`:66,90,183,217,244` | 0 |
| `add_fact` | sem | 公开实例方法 | 24 | 12（24–35） | `memory_pipeline.py:989`；`memory_service.py:253` | 2 |
| `write_fact` | sem | 公开实例方法 | 36 | 21（36–56） | `memory_service.py:276`；内部：`:29` | 1 |
| `_structured_write_receipt` | sem | 实例方法 | 57 | 25（57–81） | 内部：`:46` | 0 |
| `_derive_fact_vector` | sem | 实例方法 | 82 | 47（82–128） | 内部：`:49` | 0 |
| `_meta_user_key` | sem | staticmethod | 129 | 4（129–132） | 内部：`:173` | 0 |
| `search` | sem | 公开实例方法 | 133 | 61（133–193） | `conflict_detector.py:17`；`memory_pipeline.py:599` | 2 |
| `extract_facts_from_message` | sem | 公开实例方法 | 194 | 19（194–212） | 无（详见 §④ 候选 2） | 0 |
| `get_facts` | sem | 公开实例方法 | 213 | 28（213–240） | `api/routers/character_routes.py:999`；`api/routers/misc_routes.py:269`；`memory_pipeline.py:1006` | 3 |
| `update_confidence` | sem | 公开实例方法 | 241 | 2（241–242） | 无（详见 §④ 候选 3） | 0 |
| `delete_fact` | sem | 公开实例方法 | 243 | 5（243–247） | 无（详见 §④ 候选 4） | 0 |

### 2.3 `_legacy_semantic_memory.py`

| 符号名 | 所属文件 | 类型 | 起始行 | 行数 | 全仓引用点（file:line） | 外部引用数 |
|--------|----------|------|--------|------|--------------------------|------------|
| `SemanticMemory`（re-export） | shim | 类中转 | 1 | 1 | 唯一 importer：`conflict_detector.py:6`；注解复用：`conflict_detector.py:10` | 1 |
| `__all__` | shim | 模块声明 | 3 | 1 | 无 `from … import *` 消费点；包级出口不在本 shim | 0 |

---

## ③ 内部依赖

### 3.1 `conversation_summarizer.py` import 了谁

- 顶层标准库/三方：`hashlib`（`:3`）、`json`（`:4`）、`logging`（`:5`）、`os`（`:6`）、`sqlite3`（`:7`）、`threading`（`:8`）、`contextlib.closing`（`:9`）、`typing.Any`（`:10`）。
- 顶层内部：`shisi.core.conversation_turn.HISTORY_RECENT_LIMIT`（`:12`）。
- 方法内延迟导入：`utils.llm_bridge.to_sync_callable`（`:34`，`__init__` 内）。
- 运行时注入：`llm_gateway`（构造参数 `:28`），经 `to_sync_callable` 包成同步可调用对象。

### 3.2 `semantic_memory.py` import 了谁

- 顶层标准库：`hashlib`（`:3`）、`inspect`（`:4`）、`logging`（`:5`）、`re`（`:6`）。
- 方法内延迟导入：`inspect` 重复导入（`:19`、`:87`，与顶层 `:4` 冗余）；`utils.async_utils.run_async`（`:89`、`:138`）。
- 构造注入的两个协作对象：`vector_memory`（`self._vm`）、`structured_memory`（`self._sm`）（`:10-12`）。
- 对协作对象的 getattr/内省面（跨门面边界，落 S3 卡片核对）：
  - sm 侧：`add_fact_receipt`（`:59`）、`add_fact`（`:66,68,74,76`）、`has_active_fact`（`:175`）、`identity_keys`（`:141`）、`search_facts`（`:183,184,188`）、`get_facts`（`:217,218,222,224`）、`update_fact_confidence`（`:242`）、`delete_fact`（`:244,245,247`）。
  - vm 侧：`store_fact`（`:85`）、`store_text_sync`（`:102`）、`_collections`（`:111`）、`_search`（`:151,154,158,160`）、`search_sync`（`:162,163`）。

### 3.3 被谁 import（精确到 file:line）

**`conversation_summarizer.py`**
- 生产管线：`shisi/memory/legacy/memory_pipeline.py:22`（`from .conversation_summarizer import ConversationSummarizer`）。
- 契约测试：`tests/rules/test_summary_refresh_contract.py:6`。
- 延迟 import（包内）：`_legacy_diary_summarizer.py:157`；`_legacy_episodic_memory.py:65`。
- 包级 `__init__.py` 未 re-export 本模块/类；无 `importlib`/`__import__` 字符串指向；无包裹本模块导入的 `try/except ImportError` 兜底。

**`semantic_memory.py`**
- 生产管线：`memory_pipeline.py:26`（`from .semantic_memory import SemanticMemory`）。
- 包出口：`legacy/__init__.py:7`（导入）、`:14`（`__all__` 列出）；全仓无 `from shisi.memory.legacy import SemanticMemory` 形式的包级消费点（包级 re-export 名义存在但外部未走该出口）。
- 经 shim：`conflict_detector.py:6` → `_legacy_semantic_memory.py:1` → 本模块。
- 无字符串动态 import、无 `try/except ImportError` 兜底。

**`_legacy_semantic_memory.py`（shim）**
- 唯一 importer：`conflict_detector.py:6`。
- 已核查：无第二处 import 本 shim；无延迟 import 本 shim；`__all__` 仅列 `SemanticMemory`；无 getattr 字符串按文件名取本模块；无 `importlib`/`__import__` 指向。

---

## ④ 可删候选

> 裁决口径：“可删”必须证明零调用点；四类隐形引用已逐一覆盖——`__all__` re-export、`getattr(obj, "名")` 字符串、字符串动态 import（`importlib`/`__import__`）、`try/except ImportError` 兜底。

| # | 符号 / 整文件 | 行号区间 | 行数 | 零引用证据 | 置信度 |
|---|---------------|----------|------|------------|--------|
| 1 | `ConversationSummarizer.clear_cache` | 291–311 | 21 | ① `git grep -n -w clear_cache`（`*.py`）：本文件仅定义 `:291`；其余命中分属无关类/函数——`my_character/emotion_engine.py:342,650`、`proactive/target_eligibility.py:50`、`utils/character_resolver.py:62`，均非本类。② 前端 `frontend/src` 无对应缓存清理调用。③ `__all__`：本类无 `__all__`，包出口不导出方法。④ 无 getattr 字符串 `"clear_cache"` 取本类实例方法。⑤ 无动态 import / ImportError 兜底。 | **中**：代码事实零调用；但该方法同时清内存缓存与 SQLite `conversation_summary_cache` 持久层（`:299-309`），属预留的按会话/全量摘要缓存清理出口，若管理端后续需要清摘要缓存则为前置拆除项，删除前确认无此运维诉求。 |
| 2 | `SemanticMemory.extract_facts_from_message` | 194–212 | 19 | ① `git grep -n -w extract_facts_from_message`：全仓仅定义处 `:194`，零调用点。② 事实抽取生产路径由 `FactExtractor`（LLM 抽取）承担，pipeline 抽取入库走 `semantic.add_fact`（`memory_pipeline.py:989`），不经本正则方法。③ 无 getattr/字符串调度、无配置映射、无动态 import。 | **高**：纯死方法；正则五类（喜欢/讨厌/是/职业/属性）与 `fact_extractor.py` 能力重叠且未被任何链路触发。 |
| 3 | `SemanticMemory.update_confidence` | 241–242 | 2 | ① `git grep -n -w update_confidence`：零命中（注意区别于 `structured_memory.update_fact_confidence`，后者有活引用，见 S3 §②）。② 全仓置信度更新直连 sm：`structured_memory.py:835`，调用方 `shisi/agent_plane/curator.py:103,105`，不经本门面包装。③ 无 getattr 字符串、无动态 import。 | **高**：薄死包装，底层 sm 方法独立存活；删除不影响置信度更新链。 |
| 4 | `SemanticMemory.delete_fact` | 243–247 | 5 | ① `git grep -n -w delete_fact`：全仓命中全部挂在 `sm.`/`structured_memory` 直连——`tools/builtin/profile_agent_tools.py:352,369`、`shisi/agent_plane/curator.py:84,93`、`memory_service.py:322`、`memory_pipeline.py:909,1106,1127`、`structured_memory.py:854` 定义；`semantic.delete_fact` 包装（`:243-247`）无任何实例调用。② 门面 `forget_fact` 走 sm 直连（`memory_service.py:310-324`），不经本包装。③ 无 getattr 字符串调度。 | **高**：薄死包装；结构化删除链独立存活，删本包装不影响回收/隔离逻辑。 |
| 5 | 整文件 `_legacy_semantic_memory.py`（shim） | 1–3 | 3 物理行 / 2 语句 | ① 唯一 importer 已坐实：`conflict_detector.py:6`；全仓 grep `_legacy_semantic_memory` 仅本 shim 定义 + 该 import。② shim 内无延迟 import、无自有逻辑、无 `__all__` 消费方。③ 无第二处文件按路径字符串引用本模块。 | **中**：**不可整文件直删**。它不是零引用死文件——`conflict_detector.py:6` 仍在活链上（ConflictDetector 由 `memory_pipeline.py:215` 构造、`check_conflict` 在 `memory_pipeline.py:976` 被调）。可删的前提是先把 `conflict_detector.py:6` 改为 `from .semantic_memory import SemanticMemory`，再拆除 shim；属“联动一处 import 后可清”的冗余中转层。 |

### 不可删 / 非死代码（观察项）

| 符号 | 行号区间 | 存活证据 | 备注 |
|------|----------|----------|------|
| `SemanticMemory.add_fact` | 24–35 | `memory_pipeline.py:989`（抽取入库闸门）、`memory_service.py:253` | 公开包装，返回布尔判定 |
| `SemanticMemory.write_fact` | 36–56 | `memory_service.py:276`（`record_fact` 工具/路由入口） | 回执 action 语义被上层消费 |
| `SemanticMemory.search` | 133–193 | `conflict_detector.py:17`（相似冲突检测）、`memory_pipeline.py:599`（检索召回合并） | 向量+结构化双路分发 |
| `SemanticMemory.get_facts` | 213–240 | `character_routes.py:999`、`misc_routes.py:269`（管理端列表）、`memory_pipeline.py:1006` | 画像事实召回 |
| `ConversationSummarizer.get_chat_context` | 158–204 | 生产主链 §⑤-2；契约测试三处调用 | 摘要门面主入口 |
| `ConversationSummarizer._source_rows` | 262–271 | `_legacy_diary_summarizer.py:160`、`_legacy_episodic_memory.py:66` | 被包内两个 legacy 类以静态方法复用 |
| `ConversationSummarizer._summarize` | 272–285 | `memory_pipeline.py:1026`（归档快照摘要） | 私有方法但被归档路径跨类调用 |

### 与 `structured_memory.py` 的功能重复评估

- `SemanticMemory` 整体是 vm/sm 之上的薄门面：写路径经 `add_fact_receipt`/`add_fact` 落 sm（`semantic_memory.py:57-81`），检索路径分发 sm 的 `search_facts`/`get_facts` 与 vm 检索（`:133-193`）。sm 侧自身已具备完整事实 CRUD（S3 §②：`add_fact`/`add_fact_receipt`/`get_facts`/`search_facts`/`delete_fact`/`update_fact_confidence`）。
- 重复面集中在两个无人走门面的包装：`update_confidence`（候选 3）、`delete_fact`（候选 4）；`add_fact`/`write_fact`/`get_facts`/`search` 虽与 sm 方法同名，但门面层承担回执聚合、身份键过滤、向量派生分发，**不可随门面整体拆除**。
- 门面层后续若重构，应先把生产调用方直连 sm/vm，再剥离 `SemanticMemory` 类；当前阶段不具备整类删除条件。

---

## ⑤ 必须保留（生产调用链证据）

1. **`ConversationSummarizer` 被现行契约测试锁定（强保留信号）**：`tests/rules/test_summary_refresh_contract.py:6` 导入类、`:29` 构造（`non_blocking=True`）、`:31/:38/:49` 三次调 `get_chat_context`、`:47` 读取私有属性 `_refresh_inflight`。测试断言非阻塞刷新时序：旧摘要秒回（`elapsed < 0.1`）、后台刷新事件触发、inflight 排空后拿到新摘要（`test:34-52`）。该行为在重构中不得改变时序语义。
2. **对话历史上下文主链存活**：orchestrator 检索阶段经 `hasattr/getattr` 取 `get_chat_context`（`orchestrator/optimized_orchestrator.py:1039-1044`）→ `ShisiMemoryService.get_chat_context`（`memory_service.py:209-216`）→ `MemoryPipeline.get_chat_context`（`memory_pipeline.py:709-727`）→ 本类 `get_chat_context`（`:722`）。同入口另被主动搭话/提醒/一致性检查经 getattr 复用：`proactive/scheduler.py:1609,2197`、`proactive/reminder_delivery.py:419`、`my_character/consistency_checker.py:301-303`。归档快照路径另调 `_summarize`（`memory_pipeline.py:1026`）。
3. **`SemanticMemory` 事实读写检索链存活**：
   - 写：抽取入库 `memory_pipeline.py:989`（`add_fact`）；工具/服务入口 `memory_service.py:276`（`write_fact`，`record_fact` 路径）。
   - 读：检索召回 `memory_pipeline.py:599`（`search`）；画像事实 `memory_pipeline.py:1006`、`character_routes.py:999`、`misc_routes.py:269`（`get_facts`）。
   - 冲突检测：`ConflictDetector.check_conflict` 调 `search`（`conflict_detector.py:17`），检测器由 pipeline 构造（`memory_pipeline.py:215-217`）并在抽取前调用（`:976`）。

---

## ⑥ 行为契约草案（可直接翻译 pytest）

1. **`get_chat_context` 短历史直通**：格式化后消息条数 ≤ `keep_recent`（下限 1）时，原样返回消息列表、摘要为空串，不触发 LLM 调用。
2. **摘要缓存可复用判定**：缓存条目五元组长度必须为 5 且摘要非空；`last_key` 能在 `older` 尾部定位、且距尾部条数未超过 `refresh_every`；`first_key` 命中时段前缀哈希一致，或未命中时尾部段哈希一致；任一不满足判不可复用，返回 `None`。
3. **非阻塞后台刷新**：`non_blocking=True` 且存在旧摘要（内存或持久层）时，立即返回旧摘要，同时经 daemon 线程 `summary-refresh-<session>` 后台刷新；`_refresh_inflight` 集合对同一 `(session_id, character_id)` 去重，刷新结束后丢弃标记。
4. **阻塞/无摘要路径**：`non_blocking=False` 或无旧摘要时同步调 LLM；LLM 调用返回空串/纯空白/抛异常时，降级 `_fallback_excerpt`（最近 6 条、每条截 90 字，附“历史摘录”前缀），不向调用方抛出摘要生成异常。
5. **双层缓存与淘汰**：内存缓存上限 256 条，超限时淘汰最早插入条目；配置 `cache_db_path` 且 `session_id` 非空时读写 SQLite 表 `conversation_summary_cache`（主键 `session_id, character_id`，UPSERT 冲突更新），写入/读取/清理异常仅记 debug 日志、不中断主流程；持久层清理删除 30 天前过期行。
6. **`write_fact` 回执契约**：结构化写入成功（`fact_id > 0`）才派生向量；返回 dict 必含 `fact_id`、`action`、`user_key`、`source_last_id`、`vector_stored`；任一步异常时 `action="failed"` 并返回已填充的回执 dict，不向上抛出。
7. **`search` 双路隔离**：返回 dict 必含 `vector`、`structured`、`exact` 三个键；`user_key` 非空时先经 `identity_keys` 展开身份组集合，向量结果按归属键过滤，并经 `has_active_fact` 剔除已失效事实；向量分支异常被捕获并 warning，不影响结构化分支结果返回。
8. **`add_fact` 布尔语义**：回执 `action ∈ {"inserted", "reinforced", "skipped_deleted_source"}` 时返回 `True`，其余（`invalid`/`failed` 等）返回 `False`。

---

## ⑦ 阻塞 / 风险

- **R1（shim 删除前置条件）**：`_legacy_semantic_memory.py` 不可直删；拆 shim 必须先联动把 `conflict_detector.py:6` 的 import 改为 `from .semantic_memory import SemanticMemory`，并回归冲突检测链（`memory_pipeline.py:976`）。单独删 shim 会断 `ConflictDetector` 构造。
- **R2（门面类不可整拆）**：`SemanticMemory` 的 `search`/`add_fact`/`write_fact`/`get_facts` 仍在生产读写检索链上；与 sm 的重复仅限候选 2/3/4 三个死方法/包装。整类剥离需先把调用方直连 sm/vm，另立卡片评估。
- **R3（死槽位旁证）**：`ShisiKnowledgeAdapter._semantic`（`shisi/application/knowledge_service.py:26,38-39`）只存不读，`_init_mixin.py:329,333` 注入的 `rag_sem` 当前是死槽位；与本卡三文件无直接阻塞，但说明 `SemanticMemory` 实例还挂着一条名义上未消费的引用点，后续梳理 adapter 时一并清理。
- **R4（死字段）**：`SemanticMemory._fact_cache`（`semantic_memory.py:13` 初始化、`:48` 写入）只写不读，无任何读取点；属死字段，清理需随门面重构一并评估，不单独拆。
- **R5（测试锁定时序）**：契约测试断言非阻塞路径 `elapsed < 0.1`、后台刷新事件 0.5s 内触发、inflight 最终排空；重构摘要刷新状态机时不得改变“旧摘要先返回、后台异步替换”的时序语义。
- **R6（小冗余，非阻塞）**：`semantic_memory.py` 顶层已 `import inspect`（`:4`），方法内 `:19`、`:87` 重复 `import inspect`；`extract_facts_from_message` 删除时一并核对 `re` 依赖是否仍被使用。
- 阻塞项：无。
