# S10 契约卡片 — legacy 包 7 个小文件（日记 / 工作记忆 / 情景记忆 / 重要性评分 / 遗忘 / 冲突检测 / 包出口）

> 审计基线：worktree `D:\Desktop\ai-girlfriend-refactor`，分支 `wt/refactor-legacy-wechat`，HEAD `e128297`。
> 审计方式：只读源码；grep 排除 `data/archive/`、`大创赛报名以及后期发展/`、`node_modules/`、`frontend/node_modules/`、`.git/`、`backups/`。
> 裁决口径：`legacy` 仅表历史迁移，不等于待删；判据只看 caller 证据。"被 import"与"被实例化并调用"两类证据分开列；`import` 不构成调用证据。
> 分片边界：本分片覆盖 `shisi/memory/legacy/` 下 7 个文件；`memory_pipeline.py`（编排器，S1–S9 已引）、`conversation_summarizer.py`（S8）、`semantic_memory.py`/`_legacy_semantic_memory.py`（S8）、`structured_memory.py`（S2–S5）、`vector_memory.py`（S7）、`fact_extractor.py`/`reflection_engine.py`（S9）为邻卡，跨模块契约面在 §③ 指向对应邻卡。

## ① 文件元信息

> 行数口径：物理行 / 非空行（`[System.IO.File]::ReadAllLines` 实测）。

| # | 文件路径 | 行数 | 在导入链中的位置 | 职责一句话 |
|---|----------|------|------------------|------------|
| 1 | `shisi/memory/legacy/__init__.py` | 16 / 15 | 包级出口：逐个 re-import 9 个类并登记 `__all__`（:1–16）；本分片 6 个类中 `EpisodicMemory`、`ImportanceScorer` **未**进入包级出口。 | 包聚合层：把包内类再导出给 `from shisi.memory.legacy import …` 的消费方。 |
| 2 | `shisi/memory/legacy/_legacy_diary_summarizer.py` | 207 / 196 | `memory_pipeline.py:17` 直接 import；`MemoryPipeline.__init__` 在 :208 实例化为 `self.ds`（可被构造参数 `diary_summarizer` 注入替换，:161）；经 `legacy/__init__.py:1` re-export 并列入 `__all__`（:12）。 | 日记摘要器：LLM 优先、模板兜底生成每日摘要；按会话/角色分桶持久化到 `daily_summaries` 表；提供周摘要、情绪趋势、摘要存取与健康探测。 |
| 3 | `shisi/memory/legacy/_legacy_working_memory.py` | 70 / 67 | `memory_pipeline.py:20` 直接 import；`MemoryPipeline.__init__` 在 :202 实例化为 `self.working`；经 `legacy/__init__.py:2` re-export 并列入 `__all__`（:14）；`ShisiMemoryService.working` 属性透出（`memory_service.py:86-87`）。 | 有界工作记忆：按 `(session_id, character_id)` 分桶 deque，内存态、会话内最近对话；归档后由情景记忆承接。 |
| 4 | `shisi/memory/legacy/_legacy_episodic_memory.py` | 67 / 65 | `memory_pipeline.py:18` 直接 import；`MemoryPipeline.__init__` 在 :203 实例化为 `self.episodic`；**未**进包级 `__init__.py` 出口；`ShisiMemoryService.episodic` 属性透出（`memory_service.py:89-90`）。 | 情景记忆：对话片段向量归档 + 摘要，向量库 `store_text_sync/search_sync` 双写双检，按会话/角色元数据过滤召回。 |
| 5 | `shisi/memory/legacy/_legacy_importance_scorer.py` | 35 / 33 | `memory_pipeline.py:19` 直接 import；`MemoryPipeline.__init__` 在 :213 实例化为 `self.scorer`；**未**进包级 `__init__.py` 出口。 | 重要性评分：关键词 + 情感 + 信息密度基线打分；阈值模式下判断事实是否保留。 |
| 6 | `shisi/memory/legacy/forgetting_manager.py` | 34 / 32 | `memory_pipeline.py:24` 直接 import；`MemoryPipeline.__init__` 在 :214 实例化为 `self.forgetting`；经 `legacy/__init__.py:5` re-export 并列入 `__all__`（:15）。 | 遗忘管理器：重要性分层指数衰减（双 λ），按访问次数折算衰减天数与回忆加成，输出检索权重 / 删除判定。 |
| 7 | `shisi/memory/legacy/conflict_detector.py` | 32 / 29 | `memory_pipeline.py:21` 直接 import；`MemoryPipeline.__init__` 在 :215 实例化为 `self.conflict_detector`；经 `legacy/__init__.py:3` re-export 并列入 `__all__`（:15）；类型注解依赖 `._legacy_semantic_memory` shim（:6/:10，S8 已登记 shim 前置拆除条件）。 | 事实冲突检测：新事实与已有事实做向量相似度比对，距离低于阈值且文本不同则给出 `pending` 冲突候选项。 |

## ② 符号表

> 引用数 = 本分片文件之外的 distinct `file:line` 引用点（生产代码，不含归档 tag 与 `docs/` 文档痕迹）；内部自调用另注。归档 tag `archive-tests-scripts-20261211` 内引用数见 §④ 末与 §⑦ R1。

### 2.1 `__init__.py`

| 符号名 | 所属文件 | 类型 | 起始行 | 行数 | 全仓引用点（file:line） | 引用数 |
|--------|----------|------|--------|------|--------------------------|--------|
| `DiarySummarizer`（re-import） | `__init__.py` | 再导出类 | 1 | 1 | 来源：`_legacy_diary_summarizer.py:10` | 0（本文件） |
| `WorkingMemory`（re-import） | `__init__.py` | 再导出类 | 2 | 1 | 来源：`_legacy_working_memory.py:9` | 0（本文件） |
| `ConflictDetector`（re-import） | `__init__.py` | 再导出类 | 3 | 1 | 来源：`conflict_detector.py:9` | 0（本文件） |
| `FactExtractor`（邻卡 S9） | `__init__.py` | 再导出类 | 4 | 1 | 来源：`fact_extractor.py:65` | 0（本文件） |
| `ForgettingManager`（re-import） | `__init__.py` | 再导出类 | 5 | 1 | 来源：`forgetting_manager.py:7` | 0（本文件） |
| `MemoryPipeline`（编排器邻卡） | `__init__.py` | 再导出类 | 6 | 1 | 来源：`memory_pipeline.py:155` | 0（本文件） |
| `SemanticMemory`（邻卡 S8） | `__init__.py` | 再导出类 | 7 | 1 | 来源：`semantic_memory.py:9` | 0（本文件） |
| `StructuredMemory`（邻卡 S2–S5） | `__init__.py` | 再导出类 | 8 | 1 | 来源：`structured_memory.py` | 0（本文件） |
| `VectorMemory`（邻卡 S7） | `__init__.py` | 再导出类 | 9 | 1 | 来源：`vector_memory.py` | 0（本文件） |
| `__all__` | `__init__.py` | 模块列表 | 11 | 6（11–16） | 包级出口；外部 `from shisi.memory.legacy import …` 按此解析 | 1 |

### 2.2 `_legacy_diary_summarizer.py`

| 符号名 | 所属文件 | 类型 | 起始行 | 行数 | 全仓引用点（file:line） | 引用数 |
|--------|----------|------|--------|------|--------------------------|--------|
| `logger` | diary | 模块日志器 | 9 | 1 | 内部：本文件 :45/:110/:113/:129/:131/:152/:178 | 0（外） |
| `DiarySummarizer` | diary | 类 | 10 | 198（10–207） | 导入：`legacy/__init__.py:1`、`memory_pipeline.py:17`；类型注解：`memory_pipeline.py:161`；实例化：`memory_pipeline.py:208`；`__all__`：`legacy/__init__.py:12` | 5 |
| `__init__` | diary | 实例方法 | 11 | 5（11–15） | 内部：经 :208 构造 | 0（外） |
| `summarize_day` | diary | 实例方法 | 16 | 6（16–21） | 调用：`memory_pipeline.py:679` | 1 |
| `summarize_week` | diary | 实例方法 | 22 | 25（22–46） | 无（详见 §④ 候选 1） | 0 |
| `detect_mood_trend` | diary | 实例方法 | 47 | 39（47–85） | 调用：`memory_pipeline.py:847` | 1 |
| `_ensure_table` | diary | 实例方法 | 86 | 8（86–93） | 内部：本文件 :98/:119/:139 | 0 |
| `save_summary` | diary | 实例方法 | 94 | 20（94–113） | 调用：`memory_pipeline.py:681` | 1 |
| `load_summaries_from_db` | diary | 实例方法 | 114 | 18（114–131） | 调用：`memory_pipeline.py:252` | 1 |
| `get_summary` | diary | 实例方法 | 132 | 3（132–134） | 无（详见 §④ 候选 3） | 0 |
| `get_all_summaries` | diary | 实例方法 | 135 | 19（135–153） | 调用：`memory_pipeline.py:842` | 1 |
| `_summarize_with_llm` | diary | 实例方法 | 154 | 26（154–179） | 内部：本文件 :20 | 0 |
| `_summarize_with_template` | diary | 实例方法 | 180 | 23（180–202） | 内部：本文件 :21/:176 | 0 |
| `health_check` | diary | 实例方法 | 203 | 5（203–207） | 调用：`memory_pipeline.py:1143` | 1 |

### 2.3 `_legacy_working_memory.py`

| 符号名 | 所属文件 | 类型 | 起始行 | 行数 | 全仓引用点（file:line） | 引用数 |
|--------|----------|------|--------|------|--------------------------|--------|
| `WorkingMemory` | working | 类 | 9 | 62（9–70） | 导入：`legacy/__init__.py:2`、`memory_pipeline.py:20`；实例化：`memory_pipeline.py:202`；`__all__`：`legacy/__init__.py:14`；透出：`memory_service.py:86-87` | 5 |
| `__init__` | working | 实例方法 | 10 | 6（10–15） | 内部：经 :202 构造 | 0（外） |
| `session_id` | working | 只读属性 | 16 | 5（16–20） | 调用：`memory_pipeline.py:649,716,729,1022,1138` | 5 |
| `_key` | working | 实例方法 | 21 | 2（21–22） | 内部：本文件 :33/:53/:60/:65/:69 | 0 |
| `start_session` | working | 实例方法 | 23 | 6（23–28） | 调用：`memory_pipeline.py:1146`；包外：`orchestrator/console_chat.py:19` | 2 |
| `add` | working | 实例方法 | 29 | 20（29–48） | 调用：`memory_pipeline.py:309,345` | 2 |
| `get_recent` | working | 实例方法 | 49 | 4（49–52） | 无（详见 §④ 候选 2） | 0 |
| `get_for_archive` | working | 实例方法 | 53 | 3（53–55） | 调用：`memory_pipeline.py:1023` | 1 |
| `should_archive` | working | 实例方法 | 56 | 2（56–57） | 调用：`memory_pipeline.py:426` | 1 |
| `acknowledge_archive` | working | 实例方法 | 58 | 7（58–64） | 调用：`memory_pipeline.py:1036` | 1 |
| `clear` | working | 实例方法 | 65 | 3（65–67） | 无（详见 §④ 候选 4） | 0 |
| `count` | working | 实例方法 | 68 | 3（68–70） | 调用：`memory_pipeline.py:1137`；包外：`api/routers/misc_routes.py:60` | 2 |

### 2.4 `_legacy_episodic_memory.py`

| 符号名 | 所属文件 | 类型 | 起始行 | 行数 | 全仓引用点（file:line） | 引用数 |
|--------|----------|------|--------|------|--------------------------|--------|
| `logger` | episodic | 模块日志器 | 10 | 1 | 内部：本文件 :45/:48/:60 | 0（外） |
| `EpisodicMemory` | episodic | 类 | 11 | 57（11–67） | 导入：`memory_pipeline.py:18`；实例化：`memory_pipeline.py:203`；透出：`memory_service.py:89-90`；归档包装：`memory_service.py:239` | 4 |
| `__init__` | episodic | 实例方法 | 12 | 5（12–16） | 内部：经 :203 构造 | 0（外） |
| `store_episode` | episodic | 实例方法 | 17 | 33（17–49） | 调用：`memory_pipeline.py:1029`；包装：`memory_service.py:239` | 2 |
| `search` | episodic | 实例方法 | 50 | 14（50–63） | 调用：`memory_pipeline.py:590,1007` | 2 |
| `_generate_summary` | episodic | 实例方法 | 64 | 4（64–67） | 内部：本文件 :26 | 0 |

### 2.5 `_legacy_importance_scorer.py`

| 符号名 | 所属文件 | 类型 | 起始行 | 行数 | 全仓引用点（file:line） | 引用数 |
|--------|----------|------|--------|------|--------------------------|--------|
| `logger` | importance | 模块日志器 | 5 | 1 | 未使用（模块内仅声明） | 0 |
| `ImportanceScorer` | importance | 类 | 6 | 30（6–35） | 导入：`memory_pipeline.py:19`；实例化：`memory_pipeline.py:213` | 2 |
| `KEYWORD_WEIGHTS` | importance | 类常量 | 7 | 6（7–12） | 内部：本文件 :20 | 0 |
| `EMOTION_WEIGHTS` | importance | 类常量 | 13 | 4（13–16） | 内部：本文件 :23 | 0 |
| `score` | importance | 实例方法 | 17 | 11（17–27） | 调用：`memory_pipeline.py:374` | 1 |
| `should_retain` | importance | 实例方法 | 28 | 8（28–35） | 调用：`memory_pipeline.py:903` | 1 |

### 2.6 `forgetting_manager.py`

| 符号名 | 所属文件 | 类型 | 起始行 | 行数 | 全仓引用点（file:line） | 引用数 |
|--------|----------|------|--------|------|--------------------------|--------|
| `logger` | forgetting | 模块日志器 | 6 | 1 | 未使用（模块内仅声明） | 0 |
| `ForgettingManager` | forgetting | 类 | 7 | 28（7–34） | 导入：`legacy/__init__.py:5`、`memory_pipeline.py:24`；实例化：`memory_pipeline.py:214`；`__all__`：`legacy/__init__.py:15` | 4 |
| `__init__` | forgetting | 实例方法 | 8 | 7（8–14） | 内部：经 :214 构造 | 0（外） |
| `effective_importance` | forgetting | 实例方法 | 15 | 6（15–20） | 内部：本文件 :24；外部 0（详见 §④ 候选 5） | 0（外） |
| `retrieval_weight` | forgetting | 实例方法 | 21 | 8（21–28） | 调用：`memory_pipeline.py:466,1063` | 2 |
| `should_delete` | forgetting | 实例方法 | 29 | 6（29–34） | 调用：`memory_pipeline.py:899` | 1 |

### 2.7 `conflict_detector.py`

| 符号名 | 所属文件 | 类型 | 起始行 | 行数 | 全仓引用点（file:line） | 引用数 |
|--------|----------|------|--------|------|--------------------------|--------|
| `logger` | conflict | 模块日志器 | 8 | 1 | 内部：本文件 :31 | 0（外） |
| `ConflictDetector` | conflict | 类 | 9 | 24（9–32） | 导入：`legacy/__init__.py:3`、`memory_pipeline.py:21`；实例化：`memory_pipeline.py:215`；`__all__`：`legacy/__init__.py:15` | 4 |
| `__init__` | conflict | 实例方法 | 10 | 4（10–13） | 内部：经 :215 构造 | 0（外） |
| `check_conflict` | conflict | 实例方法 | 14 | 19（14–32） | 调用：`memory_pipeline.py:976` | 1 |

## ③ 内部依赖

### 3.1 包内 import 关系图（生产代码）

```
shisi/memory/legacy/
├── __init__.py ──┬── _legacy_diary_summarizer.py (DiarySummarizer)
│                 ├── _legacy_working_memory.py (WorkingMemory)
│                 ├── conflict_detector.py (ConflictDetector)
│                 ├── fact_extractor.py (FactExtractor, 邻卡 S9)
│                 ├── forgetting_manager.py (ForgettingManager)
│                 ├── memory_pipeline.py (MemoryPipeline, 编排器)
│                 ├── semantic_memory.py (SemanticMemory, 邻卡 S8)
│                 ├── structured_memory.py (邻卡 S2–S5)
│                 └── vector_memory.py (邻卡 S7)
│
├── memory_pipeline.py:17-26 ──┬── _legacy_diary_summarizer.py (DiarySummarizer)
│                               ├── _legacy_episodic_memory.py (EpisodicMemory)
│                               ├── _legacy_importance_scorer.py (ImportanceScorer)
│                               ├── _legacy_working_memory.py (WorkingMemory)
│                               ├── conflict_detector.py (ConflictDetector)
│                               ├── conversation_summarizer.py (邻卡 S8)
│                               ├── fact_extractor.py (邻卡 S9)
│                               ├── forgetting_manager.py (ForgettingManager)
│                               ├── reflection_engine.py (邻卡 S9)
│                               ├── semantic_memory.py / structured_memory.py / vector_memory.py
│
├── conflict_detector.py:6 ──→ ._legacy_semantic_memory.py (shim) ──→ semantic_memory.py
│                              （S8 R1：shim 不可直删；前置条件是先把 :6 改为直连 semantic_memory）
│
├── _legacy_diary_summarizer.py:7 ──→ utils.local_time (now_utc_naive)
├── _legacy_diary_summarizer.py:157 ──(方法内延迟)──→ conversation_summarizer.py (ConversationSummarizer._source_rows, 静态)
├── _legacy_episodic_memory.py:65 ──(方法内延迟)──→ conversation_summarizer.py (ConversationSummarizer._source_rows, 静态)
└── 其余：working / importance / forgetting 仅标准库（threading/time/deque/Any、logging/math）
```

### 3.2 核心裁决：`_legacy_` 前缀是"名字残留"还是"真死代码"？

**裁决：六个类全部是生产路径上的活类——被 `MemoryPipeline` 在运行时实例化、且公有方法被真调用；`_legacy_` 前缀是历史命名残留，不代表退役。** 证据分层：

1. **被 import（仅符号引入，不算调用）**：六类 import 点见 §②；包外（`api/`、`orchestrator/`、`proactive/`、`tools/`、`shisi/application/`）无任何文件直接 import 这六个类——`ShisiMemoryService` 只 import `MemoryPipeline`（`memory_service.py:10`），经 `self._pipeline.<ds/working/episodic/scorer/forgetting/conflict_detector>` 持有。
2. **被实例化（装配证据）**：`memory_pipeline.py:202` `WorkingMemory(limit=...)`、:203 `EpisodicMemory(self.vm, self.sm)`、:208 `DiarySummarizer(...)`、:213 `ImportanceScorer()`、:214 `ForgettingManager(...)`、:215 `ConflictDetector(...)`。
3. **被调用（行为证据，非仅持有）**：各方法调用点逐条列于 §② 与 §⑤；含包外直调：`orchestrator/console_chat.py:19`（`working.start_session`）、`api/routers/misc_routes.py:60`（`working.count`）。
4. **装配链上游**：`orchestrator/_init_mixin.py:119-126` 构造 `ShisiMemoryService` → `memory_service.py:49` 构造 `MemoryPipeline` → 上述 :202–215 实例化。当前装配未注入自定义 `diary_summarizer`/`fact_extractor`，全部走 pipeline 兜底实例化。

### 3.3 四类隐形引用排查结论

| 类别 | 证据（grep 模式 + 命中） | 结论 |
|------|--------------------------|------|
| `__all__` re-export | 包级 `legacy/__init__.py:11-16` 列 9 个类：含 `DiarySummarizer/WorkingMemory/ConflictDetector/ForgettingManager`，**不含** `EpisodicMemory/ImportanceScorer`；本分片模块内无第二个 `__all__`（仅 shim `_legacy_semantic_memory.py:3`，S8 分片）。 | 无经包名再导出的隐形引用；`EpisodicMemory/ImportanceScorer` 只能经 pipeline 持有，不接受包级名字解析。 |
| `getattr(obj, "名")` 字符串 | 全仓 `getattr(` 扫描：本分片相关 `getattr` 全部落在 pipeline 对 `self.sm`/`self.vm` 的方法内省（`memory_pipeline.py:196,224,547,692,881,922,940,953,971,1043,1089` 等，邻卡 S2–S5/S7/S8 契约面）；**无一处**取本分片类名或其公有方法名（`ds/working/episodic/scorer/forgetting/conflict_detector` 同名属性均为直连访问）。 | 无隐形方法回访。 |
| 字符串动态 import（`importlib` / `__import__`） | 全仓 `importlib`/`__import__` 站点：`persona_extractor/web_enricher.py:322`（crawl4ai 探测）、`tools/builtin/profile_agent_tools.py:555`（asyncio）等，均不加载本分片模块；无按文件路径字符串拼模块名的站点。 | 无动态导入。 |
| `try/except ImportError` 兜底 | 全仓 `except ImportError` 站点（`api/app_factory.py:57`、`llm_provider/*`、`my_character/*`、`observability/*` 等 30+ 处）均为可选第三方依赖降级；**无一处**包裹本分片导入；六类在 pipeline 顶部是普通相对 import，失败即启动报错。 | 无降级兜底掩盖。 |

## ④ 可删候选

> 裁决口径："可删"必须证明零调用点；§③ 四类隐形引用已逐类覆盖。下表区分"高置信零调用候选"与"内部链活、不可独立删"的观察项。归档 tag 内引用不构成删除否决（全量测试可 `git checkout archive-tests-scripts-20261211 -- tests scripts` 恢复），但恢复代价见 §⑦ R1。

| # | 符号/整文件 | 行号区间 | 行数 | 零引用证据 | 置信度 |
|---|-------------|----------|------|------------|--------|
| 1 | `DiarySummarizer.summarize_week` | 22–46 | 25 | ① 全仓 grep `summarize_week`：仅定义点 `_legacy_diary_summarizer.py:22` 1 命中（生产代码）；② 内部无自调用——`summarize_day` 不调它，`_summarize_with_llm/_template` 也不调；③ `__all__`/getattr/动态 import/ImportError 四类均无（§3.3）。归档 tag：`tests/test_memory_pipeline.py:618` 1 例直接调用（见 R1）。 | **高**：代码事实零调用；public 周摘要备用入口，删除不影响日记日摘要/趋势/落库链。 |
| 2 | `WorkingMemory.get_recent` | 49–52 | 4 | ① 全仓 grep `get_recent`：命中均为其他类同名方法（`observability/logging_setup.py:52`、`api/state/tool_history.py:10`、`safety_log.py:19`、`memory_service.py:207` 的 `get_recent_context`、`structured_memory.py:1268`、`vector_memory.py:253/268` 等），**无一处**取 `self.working.get_recent`；② 内部唯一委托是 `get_for_archive`，后者已被 `memory_pipeline.py:1023` 直调；③ 四类隐形引用无。归档 tag：`tests/test_memory.py:117,128,187` 3 例 `wm.get_recent`（见 R1）。 | **高**：代码事实零调用；薄封装入口，删除不影响工作记忆读写/归档链。 |
| 3 | `DiarySummarizer.get_summary` | 132–134 | 3 | ① 全仓 grep `get_summary`：仅定义点 1 命中；② 内部委托 `get_all_summaries`，后者已被 pipeline :842 直调；③ 四类隐形引用无。归档 tag：0 命中。 | **高**：代码事实零调用；单点查询备用入口。 |
| 4 | `WorkingMemory.clear` | 65–67 | 3 | ① 全仓 grep `.clear(`：命中均为其他对象缓存/集合清理（`_outbound_cache`、`_clients`、`_buckets` 外的 deque/锁/任务表等），**无一处** `self.working.clear`；② 内部无自调用；③ 四类隐形引用无。归档 tag：0 命中。 | **高**：代码事实零调用；按会话清桶入口，当前会话重置走 `start_session`（:23）。 |
| 5 | `ForgettingManager.effective_importance` | 15–20 | 6 | 外部 0 调用；唯一 caller 是内部 :24（`retrieval_weight`）。① grep `effective_importance`：定义 :15 + 内部调用 :24；② 四类隐形引用无。归档 tag：`tests/test_memory_upgrade_overhaul.py:165` 1 例直调（见 R1）。 | **中**：非死代码（遗忘衰减权重内部链活）；仅在把加成逻辑内联进 `retrieval_weight` 时可一并精简，**不建议独立删除**。 |

### 低引用但非死代码（不可删，观察项）

| 符号 | 行号区间 | 行数 | 存活证据 | 备注 |
|------|----------|------|----------|------|
| `DiarySummarizer` 类本体 | 10–207 | 198 | `memory_pipeline.py:208` 实例化；:252 `load_summaries_from_db`、:679 `summarize_day`、:681 `save_summary`、:842 `get_all_summaries`、:847 `detect_mood_trend`、:1143 `health_check`；包级出口 `legacy/__init__.py:1,12` | 日记链主类，必须保留 |
| `WorkingMemory` 类本体 | 9–70 | 62 | `memory_pipeline.py:202` 实例化；:309/:345 `add`、:426 `should_archive`、:1023 `get_for_archive`、:1036 `acknowledge_archive`、:1137 `count`、:1146 `start_session`、:649/:716/:729/:1022/:1138 `session_id`；包外 `console_chat.py:19`、`misc_routes.py:60` | 工作记忆主类，必须保留 |
| `EpisodicMemory` 类本体 | 11–67 | 57 | `memory_pipeline.py:203` 实例化；:590/:1007 `search`、:1029 `store_episode`；`memory_service.py:239` 归档包装 | 情景记忆主类，必须保留 |
| `ImportanceScorer` 类本体 | 6–35 | 30 | `memory_pipeline.py:213` 实例化；:374 `score`、:903 `should_retain` | 评分/阈值保留主类，必须保留 |
| `ForgettingManager` 类本体 | 7–34 | 28 | `memory_pipeline.py:214` 实例化；:466/:1063 `retrieval_weight`、:899 `should_delete` | 遗忘衰减主类，必须保留 |
| `ConflictDetector` 类本体 | 9–32 | 24 | `memory_pipeline.py:215` 实例化；:976 `check_conflict` | 冲突检测主类，必须保留 |
| `__init__.py` | 1–16 | 16 | 包级 re-export 枢纽；`ShisiMemoryService` 与邻卡模块的包名解析经此 | 不可整文件删；包出口清单变更需同步邻卡 S2–S9 |

### 可删行数汇总（高置信）

- 高置信可删：候选 1+2+3+4 = **35 行**（25+4+3+3）。
- 含中置信候选 5：再计 6 行（前提：`effective_importance` 加成逻辑内联进 `retrieval_weight`）。
- **整文件可删：无成立项**。六类均在 `MemoryPipeline` 装配并被调用；`__init__.py` 是包出口枢纽。

## ⑤ 必须保留（生产调用链证据）

**裁决：本分片 6 个类均不是"仅在初始化时被 import 但从未被调用"——每一类都在记忆主链上被实例化并真调用。** 装配链：`orchestrator/_init_mixin.py:119` → `ShisiMemoryService`（`memory_service.py:21`）→ `MemoryPipeline`（`memory_service.py:49`）→ 下列 pipeline 内部实例化与调用。

1. **WorkingMemory —— 会话内最近对话缓冲（工作记忆主链）**
   - 装配：`memory_pipeline.py:20` import → :202 `self.working = WorkingMemory(limit=working_limit)`。
   - 写：`memory_pipeline.py:309`（`write_chat_history_sync` 双写 user/assistant）、:345（`record_outbound_message` 写 assistant）。
   - 归档判定与承接：:426 `should_archive(episodic_archive_trigger, ...)` → :429 `_archive_working_memory` → :1023 `get_for_archive` 取快照 → :1029 `episodic.store_episode` 归档 → :1036 `acknowledge_archive` 清桶。
   - 读/探测：:1137 `count`、:1138 `session_id`、:1022 `session_id`；`reset_session` :1146 `start_session`。
   - 包外直调：`orchestrator/console_chat.py:19` `mem.working.start_session(session_id, "console")`；`api/routers/misc_routes.py:60` `orch._memory.working.count()`。
   - 透出：`memory_service.py:86-87` `working` 属性。

2. **EpisodicMemory —— 对话片段归档与情景召回**
   - 装配：`memory_pipeline.py:18` import → :203 `self.episodic = EpisodicMemory(self.vm, self.sm)`。
   - 归档写入：`memory_pipeline.py:1029` `self.episodic.store_episode(messages, summary=..., importance=..., session_id=..., character_id=...)`（`_archive_snapshot` 内，归档成功回执才清工作记忆桶）。
   - 情景召回：`memory_pipeline.py:590` `self.episodic.search(query, top_k=..., session_id=..., character_id=...)`（`retrieve_context` 主链）；:1007 `self.episodic.search("", top_k=3, ...)`（反思触发前取已有情节）。
   - 透出：`memory_service.py:89-90` `episodic` 属性；:232-244 `store_episode` 服务包装（当前无包外新 caller，pipeline 归档链是主 caller）。
   - 跨模块契约面：向量记忆 `store_text_sync`（episodic :41）/`search_sync`（:58）；结构化记忆 `add_episode`（:44，`hasattr` 守卫）。邻卡 S7 已登记内侧引用点。

3. **ImportanceScorer —— 事实重要性打分与阈值保留**
   - 装配：`memory_pipeline.py:19` import → :213 `self.scorer = ImportanceScorer()`。
   - 打分：`memory_pipeline.py:374` `importance = self.scorer.score(user_msg, emotion_tag)`（`after_chat` 主链，写情绪日志与工作记忆入库水位）。
   - 阈值保留：`memory_pipeline.py:903` `self.scorer.should_retain(importance, days_old, access_count)`（threshold 遗忘模型分支；exponential 分支走 `self.forgetting.should_delete`）。

4. **ForgettingManager —— 指数衰减权重与删除判定**
   - 装配：`memory_pipeline.py:24` import → :214 `self.forgetting = ForgettingManager(lambda_low, lambda_high)`。
   - 检索权重：`memory_pipeline.py:466` `_row_decay_weight` 调 `retrieval_weight(confidence, age_days, access_count)`；:1063 `_decay_writeback` 调 `retrieval_weight` 算回落置信度。
   - 删除判定：`memory_pipeline.py:899` `self.forgetting.should_delete(importance, days_old, access_count=...)`（exponential 遗忘模型分支，命中即 `sm.delete_fact` 回收站写回）。

5. **ConflictDetector —— 事实抽取前的相似度冲突闸**
   - 装配：`memory_pipeline.py:21` import → :215 `self.conflict_detector = ConflictDetector(self.semantic, conflict_similarity_threshold)`。
   - 调用：`memory_pipeline.py:976` `self.conflict_detector.check_conflict(fact["fact"], category, user_key=_uk)`，位于 `_extract_fact_snapshot`（抽取候选入库前）；返回冲突候选项时跳过直接落库，等待明确更正工具处理（:980-981）。
   - 跨模块契约面：语义记忆 `search(new_fact, top_k=3, user_key=...)`（conflict :17，邻卡 S8）。

6. **DiarySummarizer —— 每日摘要持久化与情绪趋势**
   - 装配：`memory_pipeline.py:17` import → :208 `self.ds = diary_summarizer or DiarySummarizer(llm_func=llm_callable, structured_memory=self.sm)`（可注入替换，:161 构造参数）。
   - 启动加载：`memory_pipeline.py:252` `self.ds.load_summaries_from_db()`。
   - 每日维护：`memory_pipeline.py:679` `self.ds.summarize_day(chats)` → :681 `self.ds.save_summary(diary_key, summary)`（按会话/角色分桶落 `daily_summaries` 表）。
   - 召回注入：`memory_pipeline.py:842` `self.ds.get_all_summaries()` → :845 按 `uk|character|` 前缀过滤 → :847 `self.ds.detect_mood_trend(scoped)` 注入 `today_summary`/`emotion_trend`。
   - 健康探测：`memory_pipeline.py:1143` `self.ds.health_check()`。
   - 透出：`memory_service.py:98-99` `ds` 属性。

## ⑥ 行为契约草案（可直接翻译 pytest）

1. **WorkingMemory 分桶与去重**：桶键 `(session_id or self.session_id, character_id)`；`limit` 上限 deque；同 `(role, turn_id)` 已存在则 `add` 直接返回；`session_id` 惰性生成 `session_{time_ns()}`；`start_session` 清空同会话全部桶；`get_for_archive` 返回消息深拷贝列表；`count` 只计当前桶；`acknowledge_archive` 按 `id` 集合移除已归档消息；空桶 `get_recent/get_for_archive` 返回 `[]`、`count` 返回 0。
2. **EpisodicMemory.store_episode**：`messages` 为空返回 `""`；`episode_id` 由 `session_id`+`character_id`+消息行（id/turn_id/role/content/timestamp）SHA-256 生成；缺摘要时经 `ConversationSummarizer._source_rows(messages[-2:], 70)` 生成；`vector_memory` 为 `None` 或 `store_text_sync` 假值返回 `""`；`structured_memory.add_episode` 仅在 `hasattr` 时调用；向量/结构化写入异常只记 warning，返回 `""`，不抛出。
3. **EpisodicMemory.search**：过滤器固定 `type=="episode"`，附 `session_id`/`character_id` 元数据过滤；向量检索异常吞掉返回 `[]`；返回前按过滤器复核元数据，截断到 `top_k`；`top_k<=0` 不进入检索。
4. **ImportanceScorer.score**：基线 0.3；关键词命中累加 `KEYWORD_WEIGHTS`；情感取 `EMOTION_WEIGHTS`，未命中取 0.1；长度加成 `min(0.2, len(content)/500)`；`context.is_response_to_question` 为真加 0.1；最终值封顶 1.0。
5. **ImportanceScorer.should_retain**：`importance ≥ 0.8` 直接保留；否则保留条件为 `importance * max(0, 1 - days_old/30) + min(0.3, access_count*0.05) ≥ 0.2`。
6. **ForgettingManager.retrieval_weight**：有效重要性 = `importance + min(recall_bonus_cap, recall_bonus_per_access*access_count)`，夹到 `[0,1]`；有效天数 = `days_since_access * (0.7 ** min(access_count, 8))`；`eff ≥ 0.7` 用 `lambda_high`，否则 `lambda_low`；权重 = `eff * exp(-λ*days_eff)`，夹到 `[0,1]`；`should_delete` 即权重 `< threshold`（默认 0.05）。
7. **ConflictDetector.check_conflict**：调 `semantic.search(new_fact, top_k=3, user_key=...)`；仅当 `distance < similarity_threshold`（默认 0.3）且 `existing != new_fact` 时返回冲突 dict（`new_fact/existing_fact/similarity=1-distance/category/status="pending"`）；搜索异常吞掉，返回 `None`；无向量结果返回 `None`。
8. **DiarySummarizer 摘要存取**：`summarize_day` 空聊天返回 `"今天没有聊天记录。"`；LLM 可用走 LLM 分支，异常或空结果回落模板分支；`save_summary` 经 `structured_memory.get_connection()` 写 `daily_summaries` 表，DB 异常 `raise`，进程内缓存照写；`get_all_summaries` 优先读表，表异常回落进程缓存；`detect_mood_trend` 按正/负关键词打分，样本 <2 条趋势为"数据不足"，平均情绪三档（积极/消极/中性）；`health_check` 返回 `{"llm_available": bool, "summaries_count": int}`，探测不抛异常。

## ⑦ 阻塞 / 风险

- **R1（归档 tag 引用，非阻塞）**：归档 tag `archive-tests-scripts-20261211` 内全量测试/脚本仍直接引用本分片六个类与 4 个零调用方法：
  - 类级引用：`DiarySummarizer`（`test_memory_pipeline.py:494,610,616,622`、`test_time_caliber_20261121.py:214`、`test_w4_diary_sqlite_source.py:17,81,91,93,102`、`test_attribution_isolation_state.py:358`、`test_w2_provider_contract_and_turn_lifecycle.py:207`；归档 `utils/llm_bridge.py:9` 曾直接实例化）；`WorkingMemory`（`test_attribution_closure_batch_c.py:129,136`、`test_attribution_context_contract.py:233,235`、`test_memory.py:113-201`、`test_memory_pipeline.py:511,512`）；`EpisodicMemory`（`test_attribution_context_contract.py:193,196,246,249`、`test_memory_pipeline.py:436,439,522,523,528,531,704,707`、`test_p1_isolation_proactive_affinity.py:116,135`、`test_vector_scope_guard_20261110.py:25,157`）；`ImportanceScorer`（`test_memory.py:231-268`、`test_memory_pipeline.py:570,571`、`test_p1_batch4a_memory.py:207`）；`ConflictDetector`（`test_memory_pipeline.py:460,466`、`test_p1_batch4a_memory.py:23,100,106,193,196,205`）；`ForgettingManager`（`test_memory.py:277-307`、`test_memory_pipeline.py:578,579`、`test_memory_upgrade_overhaul.py:158,160,168,170`、`test_p1_batch4a_memory.py:194,197,205`）。
  - 方法级：`summarize_week`（`test_memory_pipeline.py:618`）、`WorkingMemory.get_recent`（`test_memory.py:117,128,187`）、`effective_importance`（`test_memory_upgrade_overhaul.py:165`）；`get_summary`/`WorkingMemory.clear` 归档内 0 命中。
  - 恢复代价：归档测试可随时 `git checkout archive-tests-scripts-20261211 -- tests scripts` 取回；若删除上述方法，恢复回来的测试会在对应调用点失败，需同步改测试或保留方法。归档引用不构成现役删除否决，但落地删除后须在 `LOG.md` 记一笔归档测试受影响面。
- **R2（命名混淆风险）**：仓内 `_legacy_working_memory.py` 与历史快照 `shisi/memory/legacy/working_memory.py`（归档/plans 文档提及）曾并存；现役唯一工作记忆实现即本分片文件。审计、删改、写测试时按模块路径确认，勿把归档快照的方法调用记到现役文件头上。
- **R3（联动评估）**：EpisodicMemory 对向量记忆 `store_text_sync/search_sync`、ConflictDetector 对语义记忆 `search`、DiarySummarizer 对结构化记忆 `get_connection`/`daily_summaries` 表是跨模块事实契约（邻卡 S2/S7/S8 已登记内侧引用点）。裁剪或删除任一落库/检索路径前，必须连同对应邻卡调用方一并评估，避免归档写入、情景召回或日记持久化静默失效。
- **R4（包出口清单联动）**：`EpisodicMemory`/`ImportanceScorer` 未进 `legacy/__init__.py` 的 `__all__`；若后续把二者改为包级导出，需同步更新本卡 §2.1 与 `DEPGRAPH.md` §1。
- 阻塞项：无。
