# P2 契约卡片 — shisi/memory/legacy/memory_pipeline.py（分片 2：检索 / 读链 / 维护 / 遗忘 / 抽取 / 归档，行 561–1154）

> 审计基线：worktree `D:\Desktop\ai-girlfriend-refactor`，分支 `wt/refactor-legacy-wechat`，HEAD `e128297`。
> 审计方式：只读源码；grep 排除 `data/archive/`、`大创赛报名以及后期发展/`、`node_modules/`、`frontend/node_modules/`、`.git/`、`backups/`、`aoci.code.txt`。
> 裁决口径：`legacy` 仅表历史迁移，不等于待删；判据只看 caller 证据。同族读接口（`get_chat_context` / `get_memory_context` / `get_formatted_context` / `get_recent_context` / `get_cross_session_tail`）逐个查 caller，不因同族推断死。
> 分片边界：本分片覆盖行 561 起的检索、近期历史、每日维护、聊天上下文、跨会话尾迹、会话历史加载、记忆上下文、格式化上下文、遗忘、事实抽取、抽取积压清扫、快照抽取、工作记忆归档、快照归档、衰减回写、低置信度清理、健康检查、会话重置、关闭；行 1–560 的辅助函数 / 配置 / 装配与写入链见邻卡 `P1-memory-pipeline-write.md`。

## ① 文件元信息

| 项 | 内容 |
|----|------|
| 文件路径 | `shisi/memory/legacy/memory_pipeline.py` |
| 文件总行数 | 1154 物理行 / **1149 非空行**（任务口径 1149；末尾空行；与 P1 卡一致） |
| 在生产导入链中的位置 | 包外唯一符号级导入点 `shisi/application/memory_service.py:10`（`from shisi.memory.legacy.memory_pipeline import MemoryPipeline`）；包内 re-export `shisi/memory/legacy/__init__.py:6`，登记 `__all__:13`。装配链：`orchestrator/_init_mixin.py:18` import `ShisiMemoryService` → `:119` 构造 `self.components["memory"]` → `memory_service.py:49` 构造 `MemoryPipeline(...)`。本分片读链（`retrieve_context` / `get_recent_context` / `get_chat_context` / `get_cross_session_tail` / `get_memory_context`）与维护链（`daily_maintenance` 及其私有辅助）经 `ShisiMemoryService` 代理对外，编排层 / 调度层 / 主动链再按方法名或 `getattr` 调用。 |
| 本分片职责一句话 | 记忆管线的读侧与维护侧：多路检索（工作历史 / 情景 / 语义 / 事实 / 反思）合并出上下文，提供近期消息、聊天历史、跨会话尾迹、事实与话题聚合的格式化视图，并执行每日遗忘、置信度衰减回写、低置信度清理、后台事实抽取与积压补抽、工作记忆归档，以及管线健康检查与会话/线程池关闭。 |

## ② 本分片符号表

> 引用数分三类：**外部实例调用**（包外代码对实例/代理对象的真实调用）、**本文件自调**（同文件内 `self.名(` 调用）、**getattr/hasattr 字符串派发**（`getattr/hasattr` 字符串或内省点）。零引用在 §④ 复核。

| 符号名 | 类型 | 起始行 | 行数 | 全仓引用点（file:line） | 引用数（外部 / 自调 / 派发） |
|--------|------|--------|------|--------------------------|------------------------------|
| `retrieve_context` | 实例方法 | 561 | 87（561–647） | 外部代理：`shisi/application/memory_service.py:180`（`self._pipeline.retrieve_context(...)`）；外部实例：`orchestrator/optimized_orchestrator.py:996`（`self.components["memory"].retrieve_context(...)`）；定义：`memory_pipeline.py:561` | 外部 2 / 自调 0 / 派发 0 |
| `get_recent_context` | 实例方法 | 648 | 6（648–653） | 外部代理：`memory_service.py:208`（转发 `n=/session_id=/character_id=`）；外部实例：`optimized_orchestrator.py:968`（绑定方法交 `asyncio.to_thread`）；定义：`:648` | 外部 2 / 自调 0 / 派发 0 |
| `daily_maintenance` | 实例方法 | 654 | 55（654–708） | 外部代理：`memory_service.py:403`；外部装配：`orchestrator/_init_mixin.py:240`（`daily_maintenance_func=self.components["memory"].daily_maintenance` 注入调度器）；定义：`:654` | 外部 2 / 自调 0 / 派发 0 |
| `get_chat_context` | 实例方法 | 709 | 19（709–727） | 外部代理：`memory_service.py:216`；外部实例：`my_character/consistency_checker.py:303`、`optimized_orchestrator.py:1044`、`proactive/reminder_delivery.py:422`、`proactive/scheduler.py:1612`、`proactive/scheduler.py:2200`；hasattr 守卫：`consistency_checker.py:301`、`optimized_orchestrator.py:1039`、`reminder_delivery.py:419`、`scheduler.py:1609`、`scheduler.py:2197`；定义：`:709`；内部转发：`:722`（`self.summarizer.get_chat_context(...)`，向内依赖 S8） | 外部 6 / 自调 1（向内）/ 派发 5（守卫） |
| `get_cross_session_tail` | 实例方法 | 728 | 10（728–737） | 外部代理：`memory_service.py:223`；外部实例：`optimized_orchestrator.py:1269`；hasattr 守卫：`optimized_orchestrator.py:1268`；内部 hasattr：`:731`（`hasattr(sm, "get_cross_session_tail")`）、内部转发：`:734`；定义：`:728` | 外部 2 / 自调 1（向内）/ 派发 1（守卫） |
| `_load_session_history` | 实例方法 | 738 | 33（738–770） | 自调：`:582`（`retrieve_context` 工作历史）、`:650`（`get_recent_context`）、`:717`（`get_chat_context`）、`:793`（`get_memory_context`）、`:959`（`_extract_fact_snapshot`）；外部 0；getattr 0 | 外部 0 / 自调 5 / 派发 0 |
| `get_memory_context` | 实例方法 | 771 | 80（771–850） | 外部代理：`memory_service.py:227`；外部实例（getattr 派发）：`proactive/llm_proactive.py:442`（`getattr(mem, "get_memory_context", None)`）→ `:446` 调用；自调：`:857`（`get_formatted_context` 内部委托）；定义：`:771` | 外部 2（含 1 派发）/ 自调 1 / 派发 1 |
| `get_formatted_context` | 实例方法 | 851 | 29（851–879） | 外部代理：`memory_service.py:231`（包装方法，包装方法自身在仓内 0 外部调用，见 §④ 候选 1）；自调 0（仅内部委托 `get_memory_context` :857）；getattr 0；定义：`:851` | 外部 1（薄代理）/ 自调 0 / 派发 0 |
| `_apply_forgetting` | 实例方法 | 880 | 39（880–918） | 自调：`:656`（`daily_maintenance`）；外部 0；getattr 0；定义：`:880` | 外部 0 / 自调 1 / 派发 0 |
| `_do_fact_extraction` | 实例方法 | 919 | 20（919–938） | 自调：`:416`（`after_chat` 后台提交，P1 链）、`:947`（`sweep_extraction_backlog` 后台提交）；外部 0；getattr 0；定义：`:919` | 外部 0 / 自调 2 / 派发 0 |
| `sweep_extraction_backlog` | 实例方法 | 939 | 13（939–951） | 自调：`:701`（`daily_maintenance`）；外部 0；getattr 0；定义：`:939` | 外部 0 / 自调 1 / 派发 0 |
| `_extract_fact_snapshot` | 实例方法 | 952 | 66（952–1017） | 自调：`:924`（`_do_fact_extraction` 无 claim 兜底）、`:930`（claim 成功路径）；外部 0；getattr 0；定义：`:952` | 外部 0 / 自调 2 / 派发 0 |
| `_archive_working_memory` | 实例方法 | 1018 | 3（1018–1020） | 自调：`:429`（`after_chat` 归档触发，P1 链）；外部 0；getattr 0；定义：`:1018` | 外部 0 / 自调 1 / 派发 0 |
| `_archive_snapshot` | 实例方法 | 1021 | 21（1021–1041） | 自调：`:1020`（`_archive_working_memory` 加锁后转发）；外部 0；getattr 0；定义：`:1021` | 外部 0 / 自调 1 / 派发 0 |
| `_decay_writeback` | 实例方法 | 1042 | 46（1042–1087） | 自调：`:657`（`daily_maintenance`）；外部 0；getattr 0；定义：`:1042` | 外部 0 / 自调 1 / 派发 0 |
| `_cleanup_low_confidence_facts` | 实例方法 | 1088 | 47（1088–1134） | 自调：`:686`（`daily_maintenance`）；外部 0；getattr 0；定义：`:1088` | 外部 0 / 自调 1 / 派发 0 |
| `health_check` | 实例方法 | 1135 | 10（1135–1144） | 外部代理：`memory_service.py:406`（`**self._pipeline.health_check()`）；外部内省调用：`optimized_orchestrator.py:2127`（`hasattr(component, "health_check")`）→ `:2129` `component.health_check()`；定义：`:1135` | 外部 2（含 1 内省）/ 自调 0 / 派发 1 |
| `reset_session` | 实例方法 | 1145 | 3（1145–1147） | 外部代理：`memory_service.py:401`（包装方法，包装方法自身在仓内 0 外部调用，见 §④ 候选 2）；自调 0；getattr 0；定义：`:1145` | 外部 1（薄代理）/ 自调 0 / 派发 0 |
| `close` | 实例方法 | 1148 | 7（1148–1154） | 外部代理：`memory_service.py:411`（`self._pipeline.close()`）；外部内省调用：`optimized_orchestrator.py:223`（`hasattr(memory, "close")`）→ `:225` `memory.close()`；定义：`:1148` | 外部 2（含 1 内省）/ 自调 0 / 派发 1 |

## ③ 内部依赖

### 3.1 本分片 import 了谁

**顶部标准库（`:3–11`，P1 已登记，本分片使用点补充）**：`time`（`:588, :596, :615, :620` 检索计时）、`collections.abc.Iterable`（`:883` 遗忘批次类型）、`datetime.datetime` / `timezone`（`_fact_age_days`，P1）、`typing.Any`（全篇）；`concurrent.futures` / `threading` 服务于 `_executor`（`:245`）与 `_archive_lock`（`:201`），本分片 `_do_fact_extraction` / `sweep_extraction_backlog` / `_archive_working_memory` 分别使用。

**仓内顶部 import（`:13–15`）**：
- `shisi.config.get_config`（:13）— P1 `_load_shisi_memory_config` 使用；
- `shisi.core.conversation_turn.HISTORY_RECENT_LIMIT`（:14）→ `:712`（`get_chat_context` 默认保留条数）；
- `utils.local_time.now_local`（:15）→ `:661`（日记回溯日）、`:841`（今日回顾日期）、`:960`（抽取判定时间）。

**本包 legacy 子模块（`:17–28`，P1 表已列全 12 个；本分片实例属性使用点）**：

| 实例属性 | 来源 import | 本分片使用点（file:line） | 邻卡 |
|----------|-------------|----------------------------|------|
| `self.episodic` | `._legacy_episodic_memory.EpisodicMemory` :18 | `:590`（`episodic.search`）、`:1007`（`episodic.search` 反思触发）、`:1029`（`episodic.store_episode` 归档） | S10 |
| `self.semantic` | `.semantic_memory.SemanticMemory` :26 | `:599`（`semantic.search`）、`:989`（`semantic.add_fact`）、`:1006`（`semantic.get_facts`） | S8 |
| `self.sm` | `.structured_memory.StructuredMemory` :27 | 检索 `:627, :745/:749, :800`；维护 `:663, :692, :832/:834, :886, :909, :922/:935, :944, :971, :1043/:1073, :1089/:1106/:1127`；归档 `:1023` | S1–S6 |
| `self.reflection` | `.reflection_engine.ReflectionEngine` :25 | `:641`（`reflection.get_insights`）、`:1010`（`reflection.maybe_reflect`） | S9 |
| `self.ds` | `._legacy_diary_summarizer.DiarySummarizer` :17 | `:679`（`summarize_day`）、`:681`（`save_summary`）、`:842`（`get_all_summaries`）、`:847`（`detect_mood_trend`） | S10 |
| `self.fe` | `.fact_extractor.FactExtractor` :23 | `:968`（`fe.extract_facts`）、静态 `:969`（`FactExtractor.deduplicate`）；健康检查 `:1142` | S9 |
| `self.summarizer` | `.conversation_summarizer.ConversationSummarizer` :22 | `:722`（`get_chat_context`）、`:1026`（`_summarize` 归档摘要） | S8 / S10 |
| `self.working` | `._legacy_working_memory.WorkingMemory` :20 | `:649, :716, :729`（会话兜底）、`:1023`（`get_for_archive`）、`:1036`（`acknowledge_archive`）；健康检查 `:1137/:1138` | S10 |
| `self.forgetting` | `.forgetting_manager.ForgettingManager` :24 | `:899`（`should_delete`）、`:1063`（`retrieval_weight`） | S10 |
| `self.scorer` | `._legacy_importance_scorer.ImportanceScorer` :19 | `:903`（`scorer.should_retain` 阈值模型分支） | S10 |
| `self.conflict_detector` | `.conflict_detector.ConflictDetector` :21 | `:976`（`check_conflict`） | S10 |
| `self.vm` | `.vector_memory.VectorMemory` :28 | 健康检查 `:1140` | S7 |

**方法内延迟导入（本分片）**：
- `datetime.timedelta`（`:658`，日记回溯前一日）；
- `utils.llm_bridge.request_llm`（`:660`，按账号切换 LLM 上下文）；
- `math`（`:778`，亲和度折半取整求条数）；
- `utils.prompt_sanitize.is_injectable_fact`（`:813`，可注入事实过滤，异常吞掉放行）；
- `contextvars.copy_context`（`:942`，后台线程复制上下文）。

**模块级 / 类内辅助（P1 定义，本分片回指）**：`_user_key_from_session`（:85）、`is_durable_env_fact`（:116）、`_fact_age_days`（:128）、`_anchor_durable_facts`（:434）、`_merge_fact_recalls`（:473）、`_row_decay_weight`（:464）、`_reorder_vec_hits_by_decay_weight`（:544）、`session_id` property（:253）、`should_store_as_fact`（:262）。

### 3.2 被谁 import（精确到 file:line）

- `shisi/application/memory_service.py:10` — `from shisi.memory.legacy.memory_pipeline import MemoryPipeline`（生产服务层唯一符号导入；`:49` 实例化）。
- `shisi/memory/legacy/__init__.py:6` — `from .memory_pipeline import MemoryPipeline`（包级 re-export）；`__all__:13` 登记 `"MemoryPipeline"`。
- 包外（`api/`、`orchestrator/`、`proactive/`、`tools/`、`speaker/`、`shisi/agent_plane/`、`my_character/`）：**无第二处直接 import 本模块**；外部一律经 `ShisiMemoryService` 代理或 `self.components["memory"]` 实例调用。

### 3.3 四类隐形引用排查结论

| 类别 | 证据 | 结论 |
|------|------|------|
| `__all__` re-export | pipeline 模块自身无 `__all__`；包级 `legacy/__init__.py:11-16` 仅登记 `MemoryPipeline` 一个类，未登记本分片任何方法名（含私有方法） | 无经包名再导出的隐形引用 |
| `getattr(obj, "名")` / `hasattr` 字符串 | 全仓按方法名精确串扫描：本分片公开读/维护方法的字符串派发点仅 §② 已列（`get_chat_context` 5 处守卫、`get_cross_session_tail` 1 处、`get_memory_context` 1 处、`health_check` 1 处、`close` 1 处）；`get_formatted_context`、`reset_session`、`_load_session_history`、`_apply_forgetting`、`_do_fact_extraction`、`sweep_extraction_backlog`、`_extract_fact_snapshot`、`_archive_working_memory`、`_archive_snapshot`、`_decay_writeback`、`_cleanup_low_confidence_facts` **无一被字符串派发**。pipeline 内部 `:692/:731/:832/:881/:922/:940/:953/:971/:1043/:1044/:1089/:1149` 的 `getattr/hasattr` 是向内依赖 S1/S3/S4 邻卡，不是外部对本分片的内省 | 两个薄代理候选（`get_formatted_context` / `reset_session`）无隐形方法回访；其余公开方法确有守卫/派发，删改必须连同调用方评估 |
| 字符串动态 import（`importlib` / `__import__`） | `importlib.util` 仅 `persona_extractor/web_enricher.py:322`（探测 crawl4ai）；`__import__` 仅 `cache/redis_client.py:155,157`（time）、`tools/builtin/profile_agent_tools.py:555`（asyncio）、`shisi/character/validator.py:14`（正则扫描规则，非加载）；均不加载 `memory_pipeline` | 无动态导入 |
| `try/except ImportError` 兜底 | 全仓 `except ImportError` 站点均为可选第三方 / 兄弟模块降级；**无一处包裹本模块导入**。pipeline 顶部是普通相对 import，导入失败即启动报错，不存在降级兜底掩盖 | 无降级兜底 |

## ④ 可删候选

> 裁决口径："可删"必须证明零调用点；四类隐形引用已在 §3.3 逐类覆盖。grep 模式为符号名精确串（`[regex]::Escape`），排除目录同 §首注。下表区分"零调用候选"与"链活观察项（不可独立删）"。

| # | 符号 | 行号区间 | 行数 | 零引用证据 | 置信度 |
|---|------|----------|------|------------|--------|
| 1 | `get_formatted_context`（含服务层包装 `memory_service.py:228–231`） | 851–879 | 29 | ① grep 模式 `[regex]::Escape("get_formatted_context")`，覆盖 py/ts/js/html/yaml/json 文本文件，排除目录同 §首注：**总命中 8** —— py 运行时 3 处：`memory_service.py:228`（包装定义）、`:231`（包装转发）、`memory_pipeline.py:851`（管道定义）；其余 5 处为历史 md 文档（`AGENTS.md:364`、`LOG.md:1288, :3773`、`DELETION_LOG.md:1173`、`2026-10-27-仿真人化引入方案.md:119`），非代码调用点。**外部实例调用 0**。② 隐形引用四类：`__all__` 未登记本方法名；`getattr/hasattr` 字符串扫描 0 命中；无 `importlib` / `__import__` 动态加载；无 `try/except ImportError` 包裹本模块。③ 其内部委托 `get_memory_context`（`:857`）由主动链 `llm_proactive.py:442` 单独使用，删本方法不影响 `get_memory_context` 存活。④ 服务层包装 `ShisiMemoryService.get_formatted_context`（`memory_service.py:228–231`）同样 0 外部调用，必须与本方法一并摘除，避免留下死代理。 | **高**：代码事实零调用；纯字符串拼装视图，当前无生产/主动/控制台路径消费。落地前复核前端 / 路由是否经通用反射接口取该方法（本次扫描 0 命中） |
| 2 | `reset_session`（含服务层包装 `memory_service.py:400–401`） | 1145–1147 | 3 | ① grep 模式 `[regex]::Escape("reset_session")`，同口径文件集：**总命中 6** —— py 运行时 5 处：`memory_service.py:400`（包装定义）、`:401`（包装转发）、`memory_pipeline.py:1145`（管道定义）、`console_chat.py:20`（同名本地函数 `_reset_session` 定义）、`:76`（命令绑定该本地函数）；md 1 处：`S10-legacy-small-modules.md:211`（文档，非调用）。**外部实例调用 0**：`console_chat._reset_session` 并不调用 pipeline/service 的 `reset_session`，控制台 `/reset` 实际走 `structured_memory.clear_session("console")`（`console_chat.py:26`）。② 隐形引用四类：`__all__` 未登记；`getattr/hasattr` 字符串扫描 0 命中；无动态 import；无 ImportError 兜底。③ 方法体仅 `self.working.start_session()` + 日志（`:1146–1147`），删除不影响其他状态清理路径。 | **中高**：当前仓内零外部调用；风险点是控制台重置若未来改回接 service.reset_session 会复活，落地需同步在 P1 控制台链路确认无回归 |
| 3 | `_load_session_history` | 738–770 | 33 | 外部 0；自调 5 处：`:582, :650, :717, :793, :959`，覆盖检索、近期、聊天上下文、记忆上下文、快照抽取五条活链。 | **不可删（链活）**：共享历史加载底座，删除会让五个读/抽取接口退化为空历史 |
| 4 | `_apply_forgetting` / `_decay_writeback` / `_cleanup_low_confidence_facts` / `sweep_extraction_backlog` | 880–918 / 1042–1087 / 1088–1134 / 939–951 | 39 / 46 / 47 / 13 | 外部 0；自调链完整：`daily_maintenance`（`:656, :657, :686, :701`）→ `sweep_extraction_backlog`（`:947`）→ `_do_fact_extraction`。`daily_maintenance` 经调度器每日 0:05 活跑（见 §⑤）。 | **不可删（链活）**：遗忘 / 衰减 / 低置信度清理 / 积压补抽主路径；仅在维护策略重构时一并精简 |
| 5 | `_do_fact_extraction` / `_extract_fact_snapshot` / `_archive_working_memory` / `_archive_snapshot` | 919–938 / 952–1017 / 1018–1020 / 1021–1041 | 20 / 66 / 3 / 21 | 外部 0；自调链：`after_chat`（P1 `:416`）→ `_do_fact_extraction` → `_extract_fact_snapshot`（`:924, :930`）；`after_chat`（P1 `:429`）→ `_archive_working_memory` → `_archive_snapshot`（`:1020`）。 | **不可删（链活）**：闲聊后事实抽取与工作记忆归档主路径；删除将导致事实不入库、情景记忆不归档 |

### 链活观察项（禁止独立删除）

| 符号 | 行号区间 | 行数 | 存活证据 | 备注 |
|------|----------|------|----------|------|
| `retrieve_context` | 561–647 | 87 | 编排层记忆检索任务 `optimized_orchestrator.py:994–1001`；服务代理 `memory_service.py:173–189` | 多路检索合并主入口，必须保留 |
| `get_recent_context` | 648–653 | 6 | 编排层近期任务 `optimized_orchestrator.py:966–971`，喂给 persona 与情绪分析 | 近期消息视图，必须保留 |
| `get_chat_context` | 709–727 | 19 | 编排层聊天历史任务 `:1038–1044`；一致性检查 `consistency_checker.py:301–303`；提醒终审 `reminder_delivery.py:419–427`；主动上下文 `scheduler.py:1609–1612, :2197–2205` | 历史/摘要视图，五条路径共用，必须保留 |
| `get_cross_session_tail` | 728–737 | 10 | 编排层尾迹兜底 `:1265–1275`（历史不足 2 条时注入跨会话尾迹） | 跨会话衔接视图，必须保留 |
| `get_memory_context` | 771–850 | 80 | 主动链事实聚合 `llm_proactive.py:438–446`；服务代理 `memory_service.py:224–227` | 事实/话题/关系/今日回顾聚合，必须保留 |
| `daily_maintenance` | 654–708 | 55 | 调度器注入 `_init_mixin.py:240`；定时任务 `scheduler.py:501–504`；执行体 `:2505–2522` | 每日维护总入口，必须保留 |
| `health_check` | 1135–1144 | 10 | 编排层组件健康内省 `optimized_orchestrator.py:2123–2139`；服务代理 `memory_service.py:404–409` | 健康面，必须保留 |
| `close` | 1148–1154 | 7 | 编排层停机清理 `optimized_orchestrator.py:222–228`；服务代理 `memory_service.py:410–411` | 线程池关闭，必须保留 |

## ⑤ 必须保留（生产调用链证据）

**裁决：本分片主体不可删——`retrieve_context` / `get_recent_context` / `get_chat_context` / `get_cross_session_tail` / `get_memory_context` 五条读链与 `daily_maintenance` 维护链在编排层、调度层、主动链上均被真实调用；可摘的零调用符号仅 §④ 候选 1、2（且须连同服务层薄代理一并处理）。**

### 5.1 `retrieve_context`（多路检索合并主入口）

- **代理层**：`shisi/application/memory_service.py:173` 定义 `retrieve_context(...)` → `:180` `self._pipeline.retrieve_context(...)`，`:183–188` 注入转发备注（forwarded notes）。
- **编排层调用点**：`optimized_orchestrator.py:994` `tasks["memory"] = asyncio.wait_for(` → `:996` `lambda: self.components["memory"].retrieve_context(query=..., session_id=..., top_k=5, character_id=...)`，超时 `MEMORY_RETRIEVE_TIMEOUT_SECONDS`（`:1000`）。
- **管线内职责**（`memory_pipeline.py:561–647`）：空 session 返回空骨架（:578–579）→ 工作历史 `_load_session_history`（:582）→ 情景检索 `episodic.search`（:590，异常降级 :594–595）→ 语义检索 `semantic.search`（:599）+ 事实合并 `_merge_fact_recalls`（:604）→ 结构化事实兜底 `sm.get_facts`（:627）→ 耐久事实锚定 `_anchor_durable_facts`（:639）→ 反思洞察 `reflection.get_insights`（:641）。
- **链证据**：编排层每轮消息并发取回记忆上下文；删除将导致 persona / 情绪 / 回复生成无事实与历史依据。

### 5.2 `get_recent_context`（近期消息纯文本视图）

- **代理层**：`memory_service.py:207` 定义 → `:208` 转发。
- **编排层调用点**：`optimized_orchestrator.py:966` `recent_task = asyncio.create_task(asyncio.to_thread(` → `:968` `self.components["memory"].get_recent_context, 3, session_id=..., character_id=...)`；结果 `await recent_task` 分别喂 persona 处理（:975–980）与情绪分析（:988–992）。
- **管线内职责**（`:648–653`）：会话兜底 `self.working.session_id`（:649）→ `_load_session_history` 取 `max(n, 6)` 条后截尾 `n` 条（:650）→ `role: content` 拼接（:651–652）。
- **链证据**： persona 画像与情绪分析的近期上下文来源；删除将使两路分析失去近期对话参照。

### 5.3 `get_chat_context`（聊天历史 + 摘要视图）

- **代理层**：`memory_service.py:209` 定义 → `:216` 转发 `session_id=/keep_recent=/character_id=/summarize=`。
- **编排层调用点**：`optimized_orchestrator.py:1038` `mem = self.components.get("memory")` → `:1039` `hasattr(mem, "get_chat_context")` 守卫 → `:1040` `inspect.signature` 探参 → `:1044` `asyncio.to_thread(mem.get_chat_context, **_hist_kwargs)`。
- **一致性检查调用点**：`my_character/consistency_checker.py:301` `hasattr(memory, "get_chat_context")` → `:303` `memory.get_chat_context(session_id=...)` 取历史长度。
- **主动链调用点**：`proactive/reminder_delivery.py:419` `getattr(self._memory, "get_chat_context", None)` → `:422` `getter(session_id=..., keep_recent=10, character_id=..., summarize=False)`；`proactive/scheduler.py:1609` 同型 `getattr` → `:1612` 调用；`:2197` 同型 `getattr` → `:2200` 调用。
- **管线内职责**（`:709–727`）：会话兜底（:716）→ `_load_session_history` 取 `max(90, keep_recent + 40)` 条（:717）→ `summarize=False` 时截尾返回（:720–721）→ 否则交 `summarizer.get_chat_context`（:722）出历史 + 摘要。
- **链证据**：编排历史、一致性轮次、提醒终审、主动上下文四条路径共用；删除将导致聊天历史与摘要不进入生成与主动判断。

### 5.4 `get_cross_session_tail`（跨会话尾迹兜底）

- **代理层**：`memory_service.py:222` 定义 → `:223` 转发。
- **编排层调用点**：`optimized_orchestrator.py:1265` 历史不足 2 条进入兜底 → `:1268` `hasattr(mem, "get_cross_session_tail")` → `:1269` `mem.get_cross_session_tail(session_id, limit=8, character_id=...)`；`:1270–1275` 为结构化后端直连备用分支。
- **管线内职责**（`:728–737`）：会话兜底（:729）→ `hasattr(sm, "get_cross_session_tail")` 守卫（:731）→ 委托 `sm.get_cross_session_tail`（:734），异常吞掉返回 `[]`（:735–736）。
- **链证据**：新会话 / 历史稀薄时的跨会话衔接来源；删除将丢失旧话题尾迹注入。

### 5.5 `get_memory_context`（事实 / 话题 / 关系 / 今日回顾聚合）

- **代理层**：`memory_service.py:224` 定义 → `:227` 转发（注：服务包装未透传 `character_id`，管道方法签名保留 `character_id` 参数）。
- **主动链调用点**：`proactive/llm_proactive.py:438` `_proactive_memory_facts` → `:442` `getattr(mem, "get_memory_context", None)` → `:446` `getter(session_id=str(session_key))`，取 `user_facts` 前 10 条（:449–455）。
- **管线内职责**（`:771–850`）：会话兜底 `self.session_id`（:779）→ 近期历史 `_load_session_history`（:793）→ 事实读取 `sm.get_facts`（:800）→ 耐久事实优先排序 `_prio`（:801–810）→ 注入消毒 `is_injectable_fact`（:813–816）→ 话题 / 关系事实拆分（:819–830）→ 访问计数 `sm.increment_fact_access`（:832–836）→ 日记摘要与情绪趋势 `ds.get_all_summaries` / `detect_mood_trend`（:842–847）。
- **链证据**：主动搭话事实依据；删除将使主动消息脱离用户已记事实。

### 5.6 `daily_maintenance`（每日维护总入口）

- **代理层**：`memory_service.py:402` 定义 → `:403` 转发。
- **装配 / 调度链**：`orchestrator/_init_mixin.py:240` `daily_maintenance_func=self.components["memory"].daily_maintenance` → `ProactiveScheduler.__init__` 存 `self._daily_maintenance`（`scheduler.py:145, :149`）→ 定时任务注册 `scheduler.py:501–504`（`CronTrigger(hour=0, minute=5)`，id `daily_maintenance`）→ 执行体 `scheduler.py:2505` `_run_daily_maintenance` → `:2520` 判空 → `:2522` `self._daily_maintenance()`。
- **管线内职责**（`:654–708`）：遗忘扫描 `_apply_forgetting`（:656）→ 衰减回写 `_decay_writeback`（:657）→ 前一日日记 `sm.get_chats_for_day`（:663）按 `(sid, cid)` 分桶（:664–669）→ 按账号解析 LLM（:673）→ `ds.summarize_day` / `save_summary`（:679–681）→ 低置信度清理 `_cleanup_low_confidence_facts`（:686）→ 生命周期清理 `purge_expired_recycle_bin` / `prune_deletion_watermarks` / `dedupe_exact_facts`（:687–700，`getattr(self.sm, _name, None)` 向内派发）→ 积压补抽 `sweep_extraction_backlog`（:701）；整体异常吞掉返回 `None`（:706–707）。
- **链证据**：每日遗忘、衰减、清理、补抽、日记摘要的唯一定时入口；删除将使记忆库只增不清、积压事实永不补抽。

### 5.7 `health_check` / `close`（健康面与停机清理）

- **`health_check`**：服务代理 `memory_service.py:404` 定义 → `:406` `**self._pipeline.health_check()`；编排层内省 `optimized_orchestrator.py:2126` 遍历 `self.components` → `:2127` `hasattr(component, "health_check")` → `:2129` `component.health_check()`；`api/run_api.py:55` `orchestrator.health_check()` 汇总。管线返回 `working_count` / `working_session` / `forgetting_model` / `vector_memory` / `structured_memory` / `fact_extractor` / `diary_summarizer` 七项（:1136–1143）。
- **`close`**：服务代理 `memory_service.py:410` 定义 → `:411` `self._pipeline.close()`；编排层停机 `optimized_orchestrator.py:222` `memory = self.components.get("memory")` → `:223` `hasattr(memory, "close")` → `:225` `memory.close()`。管线关闭 `_executor` 线程池（:1149–1153）。
- **链证据**：健康探针与优雅停机路径；删除将导致组件健康漏检、后台线程池不释放。

## ⑥ 行为契约草案（可直接翻译 pytest）

1. `retrieve_context`：`session_id` 为空串/空白时返回骨架字典，键固定为 `working` / `episodic` / `semantic` / `facts` / `reflections` / `fact_provenance`，各列表为空；任一子检索抛异常被吞掉，对应槽位降级为空列表且方法不外抛；`facts` 为空且 `session_id` 非空时走结构化事实兜底；返回 `facts` 元素为纯文本、`fact_provenance` 逐项带 `fact` / `fact_id` / `recall`。
2. `get_recent_context`：`session_id` 缺省回落 `self.working.session_id`；会话为空返回空串；历史条数取 `max(n, 6)` 后截尾 `n` 条；输出每条 `role: content`，缺省 role 为 `?`、缺省 content 为空串；方法不修改入参与历史存储。
3. `get_chat_context`：`session_id` 缺省回落 `self.working.session_id`；`messages` 为空返回 `([], "")`；`summarize=False` 时返回 `messages[-keep_recent:]` 与空摘要；`summarize=True` 时交 `summarizer.get_chat_context` 出历史与摘要；`character_id` 透传至历史加载与摘要器。
4. `get_cross_session_tail`：`sm` 为 `None` 或无 `get_cross_session_tail` 属性返回 `[]`；委托调用异常被吞掉返回 `[]`；正常路径返回 `list[str]`（后端返回 None 归一为 `[]`）；`session_id` 缺省回落 `self.working.session_id`。
5. `get_memory_context`：返回字典键固定为 `recent_chats` / `user_facts` / `user_fact_rows` / `topics` / `relationship_facts` / `today_summary` / `emotion_trend` / `injection_k`；`injection_k = min(4 + ceil(max(0, affinity_level)/2), 10)`；事实排序耐久环境事实优先、关系/承诺次之、偏好再次、其余最后，同类按置信度降序；`topics` 最多 3 条、`relationship_facts` 最多 2 条；事实读取/访问计数/日记趋势任一异常被吞掉，对应槽位保留空值。
6. `daily_maintenance`：先执行遗忘扫描与衰减回写，再按 `(session_id, character_id)` 分桶生成日记摘要，随后做低置信度清理、生命周期清理与积压补抽；日记账号 LLM 解析失败跳过该 session 且不影响其他桶；方法整体异常记录 error 并返回 `None`，成功返回最后一条摘要（可能为 `None`）；`self._last_daily_summary` 被更新为最后摘要。
7. `_do_fact_extraction` / `sweep_extraction_backlog`：`extraction_enabled=False` 时二者均返回 0；`_do_fact_extraction` 在后端无 `claim_extraction` 时走快照直抽，有 claim 时循环认领、抽取、回执收尾，失败即中断；`sweep_extraction_backlog` 把积压 `(session_id, character_id)` 对提交后台线程池，返回派发对数；抽取快照在 `source_rows` 缺省时加载最近 40 条历史，用户消息经 `should_store_as_fact` 闸门过滤，事实经去重、二次闸门、冲突检测后入语义库，新增计数 >0 才触发反思。
8. `_archive_working_memory` / `_archive_snapshot` / `_decay_writeback` / `_cleanup_low_confidence_facts` / `health_check` / `close`：归档在 `_archive_lock` 内执行；无待归档消息返回 `False`，归档失败保留工作记忆并返回 `False`；`_decay_writeback` 跳过耐久环境事实、置信度 ≤ `DECAY_WRITEBACK_FLOOR` 的行，单批预算 `DECAY_WRITEBACK_MAX_ROWS`，仅回写低于原值的置信度；低置信度清理删除置信度 < `fact_min_confidence` 的事实；`health_check` 七项槽位齐全；`close` 幂等关闭 `_executor`，未初始化时不报错。

### 阻塞 / 风险

- **R1（薄代理连带删除，非阻塞）**：§④ 候选 1、2 在 `ShisiMemoryService` 层各有一个零调用包装方法（`memory_service.py:228–231`、`:400–401`）；只删管道方法会留下死代理，落地必须同帧摘除包装，否则类型/代理面残留。
- **R2（服务包装未透传 `character_id`，观察项）**：`ShisiMemoryService.get_memory_context`（`memory_service.py:224–227`）签名未带 `character_id`，管道方法的 `character_id` 参数在主动链路径下未被使用；当前主动链只按 `session_key` 取事实，不构成缺陷，但改造读链时需注意该参数的实际可达性。
- **R3（跨模块事实契约，非阻塞）**：本分片对 `structured_memory`（历史读取、事实读写、生命周期清理、访问计数、跨会话尾迹）、`semantic_memory`、`episodic_memory`、`working_memory`、`fact_extractor`、`reflection_engine`、`diary_summarizer`、`conversation_summarizer`、`forgetting_manager`、`importance_scorer`、`conflict_detector`、`vector_memory` 的调用是跨模块契约（S1–S10 邻卡已登记内侧引用点）；裁剪任一检索/维护路径前必须连同邻卡调用方一并评估。
- **阻塞项**：无。
