# P1 契约卡片 — shisi/memory/legacy/memory_pipeline.py（分片 1：辅助函数 / 配置 / 装配与写入链，行 1–560）

> 审计基线：worktree `D:\Desktop\ai-girlfriend-refactor`，分支 `wt/refactor-legacy-wechat`，HEAD `e128297`。
> 审计方式：只读源码；grep 排除 `data/archive/`、`大创赛报名以及后期发展/`、`node_modules/`、`frontend/node_modules/`、`.git/`、`backups/`、`aoci.code.txt`。
> 裁决口径：`legacy` 仅表历史迁移，不等于待删；判据只看 caller 证据。"被 import"≠"被调用"；低引用但链活归"观察项"。
> 分片边界：本分片覆盖行 1–560（模块辅助函数、`MemoryConfig`、`MemoryPipeline.__init__` 及写入/合并/锚定/权重辅助方法）；行 561 以后的检索、维护、遗忘、抽取、归档方法归后续分片，本卡仅在引用证据处回指。邻卡：S1–S6（structured_memory / user_profile / vector_memory / semantic_memory / 小模块群）、S7–S10、W1–W7。

## ① 文件元信息

| 项 | 内容 |
|----|------|
| 文件路径 | `shisi/memory/legacy/memory_pipeline.py` |
| 文件总行数 | 1154 物理行 / **1149 非空行**（任务口径 1149；末尾 1 空行） |
| 在生产导入链中的位置 | 包外唯一符号级导入点 `shisi/application/memory_service.py:10`（`from shisi.memory.legacy.memory_pipeline import MemoryPipeline`）；包内 re-export `shisi/memory/legacy/__init__.py:6`，并登记 `__all__:13`。装配链：`orchestrator/_init_mixin.py:18` import `ShisiMemoryService` → `:119` 构造 `self.components["memory"]` → `memory_service.py:49` 构造 `MemoryPipeline(...)` → pipeline `:17-28` 实例化本包 12 个 legacy 子模块。读链（`retrieve_context`/`get_chat_context`/`get_memory_context`/`get_formatted_context`）与维护链（`daily_maintenance`）经 `ShisiMemoryService` 代理对外。 |
| 本分片职责一句话 | 记忆管线总装：装配工作/情景/语义/向量/结构化/抽取/反思/遗忘/冲突检测子模块，提供聊天历史落库、出站消息记账、闲聊后处理（向量写入、抽取调度、情绪日志、归档触发），并完成结构化×向量两路事实召回的合并、去重、耐久事实锚定与衰减权重排序。 |

## ② 本分片符号表

> 引用数分三类：**外部实例调用**（包外代码对实例/类的真实调用或代理）、**本文件自调**（同文件内调用）、**getattr 动态派发**（`getattr/hasattr` 字符串或内省点）。零引用在 §④ 复核。

| 符号名 | 类型 | 起始行 | 行数 | 全仓引用点（file:line） | 引用数 |
|--------|------|--------|------|--------------------------|--------|
| `_is_system_error_reply` | 模块函数 | 50 | 9（50–58） | 仅定义 `:50`；自调 0；外部 0；getattr 0（详见 §④ 候选 1） | 外部 0 / 自调 0 / 派发 0 |
| `_is_raw_machine_sentinel` | 模块函数 | 59 | 9（59–67） | 自调：`memory_pipeline.py:294`（`write_chat_history_sync`）、`:327`（`record_outbound_message`）、`:388`（`after_chat`）；外部 0；getattr 0 | 外部 0 / 自调 3 / 派发 0 |
| `MemoryConfig` | dataclass | 70 | 15（70–84） | 自调：`memory_pipeline.py:179`（`self._config = MemoryConfig(...)`）；外部 0。⚠️ 同名异类：`observability/config_models.py:39` 另定义一个 Pydantic `MemoryConfig`，无导入链接，不可混判 | 外部 0 / 自调 1 / 派发 0 |
| `_user_key_from_session` | 模块函数 | 85 | 2（85–86） | 自调：`memory_pipeline.py:302, :335, :365, :569, :799, :840, :957, :1006`（8 处，均委托 `StructuredMemory.user_key_from_session`）；外部 0。⚠️ 同名异类：`agent_core/events.py:118` 另定义同名函数，`agent_core/threads.py:10, :82` 调的是 events 版，与本分片无关 | 外部 0 / 自调 8 / 派发 0 |
| `is_durable_env_fact` | 模块函数 | 116 | 12（116–127） | 自调：`memory_pipeline.py:448`（`_anchor_durable_facts`）、`:802`（`get_memory_context`）、`:1054`（`_decay_writeback`）；外部 0；getattr 0 | 外部 0 / 自调 3 / 派发 0 |
| `_fact_age_days` | 模块函数 | 128 | 12（128–139） | 自调：`memory_pipeline.py:468`（`_row_decay_weight`）、`:894`（`_apply_forgetting`）、`:1062`（`_decay_writeback`）；外部 0；getattr 0 | 外部 0 / 自调 3 / 派发 0 |
| `_load_shisi_memory_config` | 模块函数 | 140 | 15（140–154） | 自调：`memory_pipeline.py:172`（`__init__`）；外部 0。`config/shisi.yaml:8` 注释指向本函数（文档注释，非代码调用） | 外部 0 / 自调 1 / 派发 0 |
| `MemoryPipeline` | 类 | 155 | 999（155–1154，类整体；P1 仅覆盖 `__init__` 156–252） | 导入：`memory_service.py:10`、`legacy/__init__.py:6`；实例化：`memory_service.py:49`；`__all__` 登记：`legacy/__init__.py:13` | 外部 3 / 自调 — / 派发 0 |
| `MemoryPipeline.__init__` | 实例方法 | 156 | 97（156–252） | 经 `memory_service.py:49` 构造；无外部直接方法引用 | 外部 0 直接 / 自调 经构造 / 派发 0 |
| `session_id` | property | 253 | 5（253–257） | 自调：`memory_pipeline.py:292, :326, :364, :779`；代理对外：`memory_service.py:72`（`return self._pipeline.session_id`） | 外部 1（代理）/ 自调 4 / 派发 0 |
| `_is_late_night` | staticmethod | 258 | 4（258–261） | 自调：`memory_pipeline.py:270`（`should_store_as_fact`）、`:377`（`after_chat`）；外部 0 | 外部 0 / 自调 2 / 派发 0 |
| `should_store_as_fact` | 实例方法 | 262 | 18（262–279） | 自调：`memory_pipeline.py:964, :974`（`_extract_fact_snapshot` 抽取闸门）；外部 0；getattr 0 | 外部 0 / 自调 2 / 派发 0 |
| `write_chat_history_sync` | 实例方法 | 280 | 35（280–314） | 代理：`memory_service.py:133` 定义、`:144` 转发；实例直调：`orchestrator/optimized_orchestrator.py:1481, :1913, :2073`；hasattr 守卫：`optimized_orchestrator.py:1479, :1912, :2072`；getattr 派发：`orchestrator/_stream_mixin.py:379`、`optimized_orchestrator.py:2057`；自调：`memory_pipeline.py:389`（`after_chat`） | 外部 9（含 3 守卫 / 2 派发）/ 自调 1 |
| `record_outbound_message` | 实例方法 | 315 | 38（315–352） | 代理：`memory_service.py:154` 定义、`:164` 转发；getattr 派发：`proactive/reminder_delivery.py:120`、`proactive/scheduler.py:210`、`speaker/speaker.py:177`；自调 0 | 外部 4（含 3 派发）/ 自调 0 |
| `after_chat` | 实例方法 | 353 | 78（353–430） | 代理：`memory_service.py:112` 定义、`:123` 转发；实例直调：`optimized_orchestrator.py:1537`；hasattr 守卫：`optimized_orchestrator.py:1471`；签名探测：`optimized_orchestrator.py:1472`（`inspect.signature(memory.after_chat)`）；自调 0 | 外部 3（含 1 守卫 / 1 内省）/ 自调 0 |
| `_norm_fact_key` | staticmethod | 431 | 3（431–433） | 自调：`memory_pipeline.py:443, :450`（`_anchor_durable_facts`）、`:485`（`_merge_fact_recalls`）；外部 0 | 外部 0 / 自调 3 / 派发 0 |
| `_anchor_durable_facts` | 实例方法 | 434 | 30（434–463） | 自调：`memory_pipeline.py:639`（`retrieve_context`）；外部 0 | 外部 0 / 自调 1 / 派发 0 |
| `_row_decay_weight` | 实例方法 | 464 | 9（464–472） | 自调：`memory_pipeline.py:515`（`_merge_fact_recalls` 排序键）、`:555`（`_reorder_vec_hits_by_decay_weight`）；外部 0 | 外部 0 / 自调 2 / 派发 0 |
| `_merge_fact_recalls` | 实例方法 | 473 | 71（473–543） | 自调：`memory_pipeline.py:604`（`retrieve_context`）；外部 0 | 外部 0 / 自调 1 / 派发 0 |
| `_reorder_vec_hits_by_decay_weight` | 实例方法 | 544 | 17（544–560） | 自调：`memory_pipeline.py:540`（`_merge_fact_recalls`）；外部 0；方法内 `getattr(self.sm, "get_facts_by_ids", None)` 是向内依赖 S1，非外部对本分片的内省 | 外部 0 / 自调 1 / 派发 0（向内） |

### 分片内模块常量（随主链存活，无独立调用面）

| 常量 | 行号 | 本文件使用点 | 结论 |
|------|------|--------------|------|
| `PERFUNCTORY_WORDS` | 31 | :265 | 活，随 `should_store_as_fact` 保留 |
| `EMOTION_KEYWORDS` | 32–36 | :266 | 活，随 `should_store_as_fact` 保留 |
| `LATE_NIGHT_EMOTION_WORDS` | 37 | :272, :379 | 活，随深夜情绪链保留 |
| `_SYSTEM_ERROR_REPLIES` | 38–44 | :58, :67 | 活：`_is_raw_machine_sentinel` 兜底分支仍用；删 `_is_system_error_reply` 不牵连 |
| `_SYSTEM_ERROR_MARKERS` | 45–49 | :58, :67 | 同上，活 |
| `LATE_NIGHT_START_HOUR` / `LATE_NIGHT_END_HOUR` | 68–69 | :261 | 活，随 `_is_late_night` 保留 |
| `DURABLE_ANCHOR_LIMIT` | 87 | :457 | 活，随 `_anchor_durable_facts` 保留 |
| `DECAY_WRITEBACK_FLOOR` / `DECAY_WRITEBACK_MAX_ROWS` | 88–89 | :1060, :1068, :1086 / :1050, :1080 | 活，归 `_decay_writeback` 分片 |
| `_DURABLE_ENV_NOUNS` / `_DURABLE_ASSERTION_RE` / `_DURABLE_TRANSIENT_RE` / `_DURABLE_QUESTION_RE` | 90–115 | :121 / :123 / :125 / :127 | 活，随 `is_durable_env_fact` 保留 |

## ③ 内部依赖

### 3.1 本分片 import 了谁

**标准库（:3–11）**：`concurrent.futures`（:245 线程池）、`logging`（:30）、`re`（:104）、`threading`（:201, :244 锁）、`time`（:588, :596 计时）、`collections.abc.Iterable`（:883）、`dataclasses.dataclass`（:71）、`datetime.datetime` / `timezone`（:129 等）、`typing.Any`（:11）。

**仓内顶部 import（:13–15）**：
- `shisi.config.get_config`（:13）→ `:149`（`_load_shisi_memory_config` 读 `memory:` 段）；
- `shisi.core.conversation_turn.HISTORY_RECENT_LIMIT`（:14）→ `:712`（`get_chat_context` 默认保留条数，归后续分片）；
- `utils.local_time.now_local`（:15）→ `:375, :661, :841, :960`。

**本包 legacy 子模块（:17–28，共 12 个；`:17-20` 为 `_legacy_*` 前缀四个，`:21-28` 为并列模块八个）**：

| import 行 | 符号 | pipeline 内实例化 / 使用点 | 邻卡 |
|-----------|------|----------------------------|------|
| :17 | `DiarySummarizer`（`._legacy_diary_summarizer`） | 类型注解 :161；实例化 :208（可由构造参数 `diary_summarizer` 注入替换） | S10 |
| :18 | `EpisodicMemory`（`._legacy_episodic_memory`） | :203 `self.episodic = EpisodicMemory(self.vm, self.sm)` | S10 |
| :19 | `ImportanceScorer`（`._legacy_importance_scorer`） | :213 `self.scorer = ImportanceScorer()` | S10 |
| :20 | `WorkingMemory`（`._legacy_working_memory`） | :202 `self.working = WorkingMemory(limit=working_limit)` | S10 |
| :21 | `ConflictDetector`（`.conflict_detector`） | :215 `self.conflict_detector = ConflictDetector(self.semantic, ...)` | S10 |
| :22 | `ConversationSummarizer`（`.conversation_summarizer`） | :225 `self.summarizer = ConversationSummarizer(...)` | S8 / S10 |
| :23 | `FactExtractor`（`.fact_extractor`） | 类型注解 :160；实例化 :207；静态调用 :969 `FactExtractor.deduplicate` | S9 |
| :24 | `ForgettingManager`（`.forgetting_manager`） | :214 `self.forgetting = ForgettingManager(lambda_low, lambda_high)` | S10 |
| :25 | `ReflectionEngine`（`.reflection_engine`） | :218 `self.reflection = ReflectionEngine(...)` | S9 |
| :26 | `SemanticMemory`（`.semantic_memory`） | :204 `self.semantic = SemanticMemory(self.vm, self.sm)` | S8 |
| :27 | `StructuredMemory`（`.structured_memory`） | :86 `_user_key_from_session` 委托；:193 `self.sm = StructuredMemory()` | S1–S6 |
| :28 | `VectorMemory`（`.vector_memory`） | :191 `self.vm = VectorMemory()` | S7 |

**方法内延迟导入（按需加载，异常吞掉走兜底）**：
- `utils.fallback_lines.is_system_fallback_line`（:52，`_is_system_error_reply` 委托）；
- `utils.fallback_lines.is_machine_sentinel_line`（:61，`_is_raw_machine_sentinel` 委托）；
- `uuid.uuid4`（:291）；
- `utils.prompt_sanitize.strip_time_prefixes`（:296, :329）；
- `utils.llm_bridge.to_sync_callable`（:205）；
- `contextvars.copy_context`（:415, :942）；
- `datetime.timedelta`（:658）；`utils.llm_bridge.request_llm`（:660）；
- `utils.prompt_sanitize.is_injectable_fact`（:813）；`math`（:778）。

### 3.2 被谁 import（精确到 file:line）

- `shisi/application/memory_service.py:10` — `from shisi.memory.legacy.memory_pipeline import MemoryPipeline`（生产服务层唯一符号导入）。
- `shisi/memory/legacy/__init__.py:6` — `from .memory_pipeline import MemoryPipeline`（包级 re-export）；`__all__:13` 登记 `"MemoryPipeline"`。
- 包外（`api/`、`orchestrator/`、`proactive/`、`tools/`、`speaker/`、`shisi/agent_plane/`）：**无第二处直接 import 本模块**；外部一律经 `ShisiMemoryService` 代理或 `self.components["memory"]` 实例调用。

### 3.3 四类隐形引用排查结论

| 类别 | 证据 | 结论 |
|------|------|------|
| `__all__` re-export | pipeline 模块自身无 `__all__`；包级 `legacy/__init__.py:11-16` 仅登记 `MemoryPipeline` 一个类，未登记任何私有函数 / `MemoryConfig` / 辅助方法 | 无经包名再导出的隐形引用 |
| `getattr(obj, "名")` / `hasattr` 字符串 | 全仓扫描：字符串派发只命中 `write_chat_history_sync`（`_stream_mixin.py:379`、`optimized_orchestrator.py:1479/1912/2057/2072`）、`after_chat`（`optimized_orchestrator.py:1471`）、`record_outbound_message`（`reminder_delivery.py:120`、`scheduler.py:210`、`speaker.py:177`）；本分片私有辅助名（`_is_system_error_reply` / `_is_raw_machine_sentinel` / `_user_key_from_session` / `is_durable_env_fact` / `_fact_age_days` / `_load_shisi_memory_config` / `_norm_fact_key` / `_anchor_durable_facts` / `_row_decay_weight` / `_merge_fact_recalls` / `_reorder_vec_hits_by_decay_weight`）**无一被字符串派发**。pipeline 内部 :196/:224/:230/:687-700/:881/:922/:971/:1043/:1089 的 `getattr/hasattr` 是向内依赖 S1/S3/S4 邻卡，不是外部对本分片的内省 | 私有辅助无隐形方法回访；三个公开写入方法确有 getattr 守卫，删改必须连同调用方评估 |
| 字符串动态 import（`importlib` / `__import__`） | `importlib.util` 仅 `persona_extractor/web_enricher.py:322`（探测 crawl4ai）；`__import__` 仅 `cache/redis_client.py:155,157`（time）、`tools/builtin/profile_agent_tools.py:555`（asyncio）、`shisi/character/validator.py:14`（正则扫描规则，非加载）；均不加载 `memory_pipeline` | 无动态导入 |
| `try/except ImportError` 兜底 | 全仓 50+ 处 `except ImportError` 站点均为可选第三方 / 兄弟模块降级（chromadb、redis、加密、voice、proactive、llm provider、my_character 等）；**无一处包裹本模块导入**。pipeline 顶部是普通相对 import，导入失败即启动报错，不存在降级兜底掩盖 | 无降级兜底 |

## ④ 可删候选

> 裁决口径："可删"必须证明零调用点；四类隐形引用已在 §3.3 逐类覆盖。下表区分"零调用候选"与"链活观察项（不可独立删）"。grep 模式为符号名精确串（`[regex]::Escape`），排除目录同 §首注。

| # | 符号 | 行号区间 | 行数 | 零引用证据 | 置信度 |
|---|------|----------|------|------------|--------|
| 1 | `_is_system_error_reply` | 50–58 | 9 | ① 全仓 grep `_is_system_error_reply`：**1 命中 = 定义本身 :50**；本文件自调 0，外部 0。② getattr/hasattr 字符串扫描 0 命中；非 py 文件（yaml/json/txt/md）0 命中；模块无 `__all__`；无动态 import；无 ImportError 兜底。③ 现行哨兵判定由兄弟函数 `_is_raw_machine_sentinel`（:294/:327/:388 活链）承担；本函数委托的 `utils.fallback_lines.is_system_fallback_line`（:221 定义）除 pipeline :53 外无第二调用方，删除本包装不影响其他模块。④ 旁证：`LOG.md:467` 曾记录该函数作为旧哨兵泄漏防线的历史经过，属历史痕迹，非现行调用点。 | **高**：代码事实零调用；薄包装死函数，删除无行为影响。连带复核 `_SYSTEM_ERROR_REPLIES`/`_SYSTEM_ERROR_MARKERS` 是否在 `_is_raw_machine_sentinel` 兜底之外仍有读者（见观察项 O1） |
| 2 | `MemoryConfig` 死字段（8 个，类本体保留） | 字段声明 :72–84；写入 :179–187 | 字段 13 行 | 类本体 :179 被实例化持有（活口在，整类不可删）。`self._config` 读取点仅：`fact_extract_interval`（:406, :410）、`episodic_archive_trigger`（:427）、`retrieval_timeout`（:615, :618, :620, :623）、`fact_min_confidence`（:1101, :1116）、`extraction_enabled`（:920, :940, :953，经 `getattr(self._config, ...)`）。声明后**从未读取**：`working_limit`(:72)、`importance_threshold`(:75)、`forgetting_days`(:76)、`cache_size`(:77)、`conflict_similarity_threshold`(:80)；`fact_dedup_similarity`(:82，:184 写入未读)、`short_term_retention_hours`(:83，:185 写入未读)、`long_term_threshold`(:84，:186 写入未读)。全仓无外部引用 `MemoryConfig` 字段。 | **中**：死字段属实，但删字段属 dataclass 签名变更，必须连同 `__init__` :179–187 一并改；不建议在本分片独立落地，归配置接线重构批 |
| 3 | `_load_shisi_memory_config` | 140–154 | 15 | 外部 0 调用；但 :172（`__init__`）真调用，是读取 `config/shisi.yaml` `memory:` 五键（`working_memory_capacity` / `short_term_retention_hours` / `long_term_threshold` / `similarity_threshold` / `extraction_enabled`）的唯一入口；异常兜底返回 defaults。 | **不可删（链活）**：观察项。仅在配置改由 `observability.config_models` 统一注入后才可评估内联 |
| 4 | `should_store_as_fact` | 262–279 | 18 | 外部 0；自调 :964, :974（`_extract_fact_snapshot` 抽取闸门：用户消息与抽取事实两道过滤）。 | **不可删（链活）**：抽取前置闸门，删除会让客套词/无情绪口语进入事实库 |
| 5 | `_norm_fact_key` / `_anchor_durable_facts` / `_row_decay_weight` / `_merge_fact_recalls` / `_reorder_vec_hits_by_decay_weight` | 431–560 | 104（合计） | 外部 0；自调链完整：`_merge_fact_recalls`(:604) → `_row_decay_weight`(:515, :555) → `_fact_age_days`(:468)；`_anchor_durable_facts`(:639) → `is_durable_env_fact`(:448) 与 `_norm_fact_key`(:443, :450)；`_reorder_vec_hits_by_decay_weight`(:540) 被合并流程调用。 | **不可删（链活）**：检索合并 / 耐久锚定 / 权重排序主路径；仅在检索重构时可一并精简 |

### 链活观察项（禁止独立删除）

| 符号 | 行号区间 | 行数 | 存活证据 | 备注 |
|------|----------|------|----------|------|
| `_is_raw_machine_sentinel` | 59–67 | 9 | :294 / :327 / :388 三处写入链调用；委托 `is_machine_sentinel_line`（`utils/fallback_lines.py:230`）；`utils/outbound_quality.py:111` 另直接使用后者 | 出站/历史落库哨兵闸门，必须保留 |
| `is_durable_env_fact` | 116–127 | 12 | :448 锚定、:802 排序优先、:1054 衰减回写豁免三处活链 | 环境恒常事实判据，必须保留 |
| `_fact_age_days` | 128–139 | 12 | :468 权重、:894 遗忘扫描、:1062 衰减回写三处活链；坏值钳 0 fail-safe | 事实龄期计算底座，必须保留 |
| `MemoryPipeline` 类本体 | 155–1154 | 999 | `memory_service.py:49` 实例化；三个公开写入方法 + 读链 + 维护链均挂在类上；`__all__:13` 登记 | 生产路径主类，必须保留 |
| `session_id` property | 253–257 | 5 | 代理 `memory_service.py:72`；内部 :292/:326/:364/:779 | 会话标识兜底生成，保留 |

### O1（随候选 1 联动复核）

`_SYSTEM_ERROR_REPLIES`（:38–44）与 `_SYSTEM_ERROR_MARKERS`（:45–49）目前被 `_is_raw_machine_sentinel` 兜底分支 :67 复用。若候选 1 落地，需复核兜底分支是否仍有独立存在价值（`is_machine_sentinel_line` 失败时的本地哨兵集合）；常量不可在复核前单独删。

## ⑤ 必须保留（生产调用链证据）

**裁决：本文件主体结构不可删——`MemoryPipeline` 是声明在册的生产路径，三个公开写入方法在消息收发、出站记账、闲聊后处理链上均被真实调用；可摘的零调用符号仅 §④ 候选 1。**

### 5.1 `after_chat`（闲聊后处理主入口）

- **代理层**：`shisi/application/memory_service.py:112` 定义 `after_chat(...)` → `:123` `return self._pipeline.after_chat(...)`。
- **编排层调用点**：`orchestrator/optimized_orchestrator.py:1471` `if hasattr(memory, "after_chat"):` 守卫 → `:1472` `inspect.signature(memory.after_chat)` 做参数兼容探测 → `:1537` `memory.after_chat(**kw)`（线程池提交 `_safe_topic_then_after_chat`，:1551/:1555 双路径：后台执行 / 池关闭改同步）。
- **管线内职责**（`memory_pipeline.py:353–430`）：重要性评分 + 深夜情绪加权（:374–387）→ 历史落库（:389 `write_chat_history_sync`）→ 向量写入（:397 `vm.store_chat_sync`）→ 抽取计数达阈提交后台抽取（:403–416 `_do_fact_extraction`）→ 情绪日志（:420 `vm.store_emotion_log_sync`）→ 工作记忆归档触发（:426–429 `_archive_working_memory`）。
- **链证据**：`_init_mixin.py:119` 装配 `ShisiMemoryService` → `memory_service.py:49` 构造管线 → 编排层每轮闲聊后调用 `after_chat`；删除将导致聊天不进记忆、抽取/反思/归档全链停摆。

### 5.2 `write_chat_history_sync`（聊天历史同步落库）

- **代理层**：`memory_service.py:133` 定义 → `:144` `return self._pipeline.write_chat_history_sync(...)`。
- **编排层调用点（6 处，含守卫/派发）**：
  - `optimized_orchestrator.py:1479` `hasattr` 守卫 → `:1481` `memory.write_chat_history_sync(...)`（正常轮次，先于 `after_chat` 落库，回执回填 `history_already_written`）；
  - `optimized_orchestrator.py:1912` `hasattr` 守卫 → `:1913` `memory.write_chat_history_sync(...)`（超时降级回复落库）；
  - `optimized_orchestrator.py:2072` `hasattr` 守卫 → `:2073` `memory.write_chat_history_sync(...)`（异常降级回复落库）；
  - `optimized_orchestrator.py:2057` `getattr(memory, "write_chat_history_sync", None)` 派发（`CancelledError` 取消路径补落库）；
  - `orchestrator/_stream_mixin.py:379` `getattr(memory, "write_chat_history_sync", None)` 派发（流式收尾补落库）。
- **管线内职责**（`memory_pipeline.py:280–314`）：哨兵回复判空（:294）→ 时间前缀剥离（:296–297）→ 结构化表 `sm.add_chat_turn`（:299–304）→ 工作记忆双角色写入（:307–310）；异常吞掉返回 False 不外抛（:312–314）。
- **链证据**：覆盖正常、超时、异常、取消、流式收尾五条历史落库路径；删除将导致聊天记录不持久化。

### 5.3 `record_outbound_message`（出站消息记账）

- **代理层**：`memory_service.py:154` 定义 → `:164` `return self._pipeline.record_outbound_message(...)`。
- **调度/投递层调用点（3 处，均 getattr 守卫派发）**：
  - `proactive/scheduler.py:210` `record = getattr(mem, "record_outbound_message", None)` → `:212` 起 `record(...)`（主动搭话出站记账）；
  - `proactive/reminder_delivery.py:120` `recorder = getattr(self._memory, "record_outbound_message", None)` → `:122` 起 `asyncio.to_thread(recorder, ...)`（提醒投递出站记账）；
  - `speaker/speaker.py:177` `recorder = getattr(memory, "record_outbound_message", None)` → `:179` 起 `recorder(...)`（语音/播报通道出站记账，返回 False 记 warning）。
- **管线内职责**（`memory_pipeline.py:315–352`）：空文本/空会话/哨兵文本三闸（:325–328）→ 时间前缀剥离（:329–330）→ 结构化表 `sm.add_chat`（:341–344）→ 工作记忆 assistant 写入（:345–348）；异常吞掉返回 False（:350–352）。
- **链证据**：主动链 / 提醒链 / 语音链三条出站记账共用入口；删除将导致主动发言与提醒不进历史记忆。

### 5.4 装配与持有证据（不可删整类的依据）

- `memory_service.py:49` `self._pipeline = MemoryPipeline(vector_memory=..., structured_memory=..., fact_extractor=..., diary_summarizer=..., emotion_engine=..., llm_gateway=..., working_limit=..., retrieval_timeout=..., forgetting_model=..., lambda_low=..., lambda_high=..., conflict_similarity_threshold=..., fact_extract_interval=...)`；构造参数可注入替换（`fact_extractor` / `diary_summarizer` / 记忆后端），当前编排装配（`_init_mixin.py:119–126`）未注入自定义实现，走管线兜底实例化。
- 服务层透传持有：`.vm`(:75)、`.sm`(:78)、`.working`(:87)、`.episodic`(:90)、`.semantic`(:93)、`.fe`(:96)、`.ds`(:99)、`.reflection`(:102)、`.summarizer`(:105)，邻卡 S1–S10 的内侧调用面均经此持有。

## ⑥ 行为契约草案（可直接翻译 pytest）

1. `write_chat_history_sync`：空或机器哨兵 reply 落库 reply 写空串；`strip_time_prefixes` 只作用于非空 reply；`add_chat_turn` 返回 False 时方法返回 False 且不写工作记忆；结构化表或工作记忆写入抛异常被吞掉，方法返回 False，不外抛；`user_key` 恒由 `_user_key_from_session(session_id or self.session_id)` 派生。
2. `record_outbound_message`：消息去空白后为空 / 会话为空 / 命中机器哨兵，三者任一即返回 False；前缀剥离后为空返回 False；成功路径结构化表与工作记忆各写一条 `assistant`；`channel`/`importance`/`turn_id` 缺省走空串与 0.0；异常吞掉返回 False。
3. `after_chat`：返回字典必含键 `stored_chat` / `stored_vector` / `facts_extracted` / `conflicts_detected` / `archived` / `emotion_updated`；`stored_chat` 为 False 时提前返回，不写向量、不调度抽取、不写情绪日志；`history_already_written=True` 时跳过 `write_chat_history_sync`；抽取按 `(session_id, character_id)` 计数，达 `fact_extract_interval`（或待决轮次达阈）才向后台线程池提交抽取；`emotion_tag` 非空才写情绪日志；深夜情绪词命中时重要性 +0.3 并钳制 ≤1.0。
4. `should_store_as_fact`：空 message 返回 False；客套词集合命中且情绪词集合未命中返回 False；深夜时段内深夜情绪词命中强制返回 True；其余返回 True；判定不修改入参。
5. `_norm_fact_key`：文本先 `lower()`、去除全部空白、再剥离尾部 `。.!！?？` 句读；空文本归一为空串；同文本恒等归一结果。
6. `_merge_fact_recalls`：结构化路条目按 `_row_decay_weight` 降序；向量路每条先经 `sm.find_active_fact_id` 复核，复核结果为 None 的丢弃；同事实 id / 同归一 key 去重，双路命中条目 `recall` 标 `"both"`；返回 `(merged, provenance)` 且两者等长，provenance 逐项带 `fact` / `fact_id` / `recall`。
7. `is_durable_env_fact`：空文本 False；不含任一环境名词 False；不命中恒常陈述式正则 False；含瞬时时间词 False；含疑问标记（`？?` / 开没开 / 有没有 / 是不是 / 好不好 / 要不要 / 句尾吗）False；名词×陈述式×非瞬时×非疑问四者皆过返回 True。
8. `_fact_age_days`：空 / 非字符串 / 空白串返回 0.0；无法解析的 ISO 串记 debug 并返回 0.0；naive 时间按 UTC 补时区；龄差为负钳制 0.0；返回值为天数浮点；显式传入 `now` 时以其为基准。

## ⑦ 阻塞 / 风险

- **R1（同名类混淆，非阻塞）**：仓内两个 `MemoryConfig`——本文件 `memory_pipeline.py:71`（管线内部 dataclass）与 `observability/config_models.py:39`（Pydantic 配置模型，经 `observability/__init__.py:6,56` 独立使用）。二者无导入链接；审计、删改、写测试必须按模块路径区分，勿把 observability 配置模型的存活证据记到本文件头上。
- **R2（同名函数混淆，非阻塞）**：本文件 `_user_key_from_session`(:85) 与 `agent_core/events.py:118` 同名；`agent_core/threads.py:10, :82` 调的是 events 版。本分片包装函数只是 `StructuredMemory.user_key_from_session` 的薄委托，删除包装不影响 agent_core 链路。
- **R3（联动评估，非阻塞）**：pipeline 对 `structured_memory`（`add_chat_turn` / `add_chat` / `get_facts` / `find_active_fact_id` / `get_facts_by_ids` 等）、`vector_memory`（`store_chat_sync` / `store_emotion_log_sync`）、`semantic_memory`、`episodic_memory`、`working_memory`、`fact_extractor`、`reflection_engine`、`forgetting_manager`、`conflict_detector`、`conversation_summarizer` 的调用是跨模块事实契约（S1–S10 邻卡已登记内侧引用点）；裁剪任一落库/检索路径前必须连同邻卡调用方一并评估，避免写入或召回静默失效。
- **R4（死字段观察项，非阻塞）**：§④ 候选 2 的 8 个 `MemoryConfig` 死字段；删字段属签名变更，需同步 `__init__` 与规则测试契约，不在本分片独立落地。
- **阻塞项**：无。
