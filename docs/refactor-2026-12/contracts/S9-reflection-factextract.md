# S9 契约卡片 — reflection_engine.py（反思引擎）/ fact_extractor.py（事实抽取器）

> 审计基线：worktree `D:\Desktop\ai-girlfriend-refactor`，分支 `wt/refactor-legacy-wechat`，HEAD `e128297`。
> 审计方式：只读源码；grep 排除 `data/archive/`、`大创赛报名以及后期发展/`、`node_modules/`、`frontend/node_modules/`、`.git/`、`backups/`、`aoci.code.txt`、`LOG.md`、`docs/`。
> 裁决口径：`legacy` 仅表历史迁移，不等于待删；判据只看 caller 证据。"被 import 但从未被调用"与"被调用"分开列证据。
> 跨分片归属：本分片覆盖 `shisi/memory/legacy/reflection_engine.py` 与 `shisi/memory/legacy/fact_extractor.py` 两个文件；与 S3（`has_reflection` 内侧引用）、S4（`add_reflection` / `get_reflections` 内侧引用）互为邻卡。

## ① 文件元信息

| 项 | reflection_engine.py | fact_extractor.py |
|----|----------------------|-------------------|
| 文件路径 | `shisi/memory/legacy/reflection_engine.py` | `shisi/memory/legacy/fact_extractor.py` |
| 文件总行数 | 218 行 | 216 行 |
| 在生产导入链中的位置 | 被 `memory_pipeline.py:25` 直接 import；`MemoryPipeline.__init__` 在 :218 实例化为 `self.reflection`；**未**进入包级 `__all__`（`legacy/__init__.py:11-16` 未导出本类）。 | 被 `memory_pipeline.py:23` 直接 import；`MemoryPipeline.__init__` 在 :207 实例化为 `self.fe`（可被构造参数 `fact_extractor` 注入替换，:160）；经 `legacy/__init__.py:4` re-export 并列入 `__all__`（:12）。 |
| 职责一句话 | 从既有事实 + 最近片段生成高层次反思洞察（LLM 优先、规则兜底），落向量库与结构化表，并在检索时按会话过滤召回。 | 从用户原话抽取偏好/习惯/事件/个人/关系/工作/健康/承诺/通用类事实，LLM 与规则双模，承诺类做清洗，输出带类别、置信度、topics 的事实条目。 |

## ② 符号表

> 引用数 = 本分片文件之外的 distinct `file:line` 引用点（含 getattr 字符串/hasattr 内省点）；内部自调用另注。

### reflection_engine.py

| 符号名 | 所属文件 | 类型 | 起始行 | 行数 | 全仓引用点（file:line） | 引用数 |
|--------|----------|------|--------|------|--------------------------|--------|
| `ReflectionEngine` | reflection_engine.py | 类 | 29 | 190（29–218） | 导入：`memory_pipeline.py:25`；实例化：`memory_pipeline.py:218` | 2 |
| `REFLECTION_PROMPT` | reflection_engine.py | 模块常量 | 13 | 16（13–28） | 内部：本文件 :93（`_reflect_with_llm` 格式化） | 0 |
| `__init__` | reflection_engine.py | 实例方法 | 30 | 13（30–42） | 内部：经 :218 构造 | 0（外） |
| `maybe_reflect` | reflection_engine.py | 实例方法 | 43 | 19（43–61） | 调用：`memory_pipeline.py:1010` | 1 |
| `reflect` | reflection_engine.py | 实例方法 | 62 | 13（62–74） | 内部：本文件 :57（`maybe_reflect` 调用）；外部 0 | 0（外） |
| `_reflect_with_llm` | reflection_engine.py | 实例方法 | 75 | 27（75–101） | 内部：本文件 :71 | 0 |
| `_reflect_with_rules` | reflection_engine.py | 实例方法 | 102 | 20（102–121） | 内部：本文件 :74 | 0 |
| `store_insights` | reflection_engine.py | 实例方法 | 122 | 30（122–151） | 内部：本文件 :59（`maybe_reflect` 调用）；外部 0 | 0（外） |
| `get_insights` | reflection_engine.py | 实例方法 | 152 | 43（152–194） | 调用：`memory_pipeline.py:641` | 1 |
| `_parse_json` | reflection_engine.py | 静态方法 | 195 | 17（195–211） | 内部：本文件 :100 | 0 |
| `health_check` | reflection_engine.py | 实例方法 | 212 | 7（212–218） | 无（详见 §④ 候选 1） | 0 |

### fact_extractor.py

| 符号名 | 所属文件 | 类型 | 起始行 | 行数 | 全仓引用点（file:line） | 引用数 |
|--------|----------|------|--------|------|--------------------------|--------|
| `FactExtractor` | fact_extractor.py | 类 | 65 | 152（65–216） | 导入：`memory_pipeline.py:23`；类型注解：`memory_pipeline.py:160`；实例化：`memory_pipeline.py:207`；包级 re-import：`legacy/__init__.py:4`；`__all__` 登记：`legacy/__init__.py:12` | 5 |
| `FACT_CATEGORIES` | fact_extractor.py | 模块常量 | 10 | 11（10–20） | 内部：本文件 :116（LLM 提示词类别枚举） | 0 |
| `PATTERNS` | fact_extractor.py | 模块常量 | 21 | 33（21–53） | 内部：本文件 :138（规则遍历）、:215（health_check 正则计数） | 0 |
| `_COMMITMENT_MIN_LEN` | fact_extractor.py | 模块常量 | 54 | 1 | 内部：本文件 :58 | 0 |
| `_COMMITMENT_FORBID` | fact_extractor.py | 模块常量 | 55 | 1 | 内部：本文件 :60 | 0 |
| `normalize_commitment_text` | fact_extractor.py | 模块函数 | 56 | 9（56–64） | 内部：本文件 :81（`extract_facts` 承诺清洗）；外部 0 | 0（外） |
| `__init__` | fact_extractor.py | 实例方法 | 66 | 2（66–67） | 内部：经 :207 构造 | 0（外） |
| `extract_facts` | fact_extractor.py | 实例方法 | 68 | 26（68–93） | 调用：`memory_pipeline.py:968` | 1 |
| `extract_from_chat` | fact_extractor.py | 实例方法 | 94 | 6（94–99） | 无（详见 §④ 候选 2） | 0 |
| `_extract_with_llm` | fact_extractor.py | 实例方法 | 100 | 35（100–134） | 内部：本文件 :70 | 0 |
| `_extract_with_rules` | fact_extractor.py | 实例方法 | 135 | 20（135–154） | 内部：本文件 :72 | 0 |
| `_rule_fact_text` | fact_extractor.py | 静态方法 | 155 | 4（155–158） | 内部：本文件 :141 | 0 |
| `_topics_from_text` | fact_extractor.py | 静态方法 | 159 | 14（159–172） | 内部：本文件 :146 | 0 |
| `deduplicate` | fact_extractor.py | 静态方法 | 173 | 20（173–192） | 调用：`memory_pipeline.py:969`（`FactExtractor.deduplicate`） | 1 |
| `_parse_json_result` | fact_extractor.py | 静态方法 | 193 | 19（193–211） | 内部：本文件 :125 | 0 |
| `health_check` | fact_extractor.py | 实例方法 | 212 | 5（212–216） | 调用：`memory_pipeline.py:1142` | 1 |

## ③ 内部依赖

### 本分片 import 了谁

**reflection_engine.py**
- 标准库（:1–10）：`hashlib`、`json`、`logging`、`re`、`threading`、`time`、`collections.abc.Callable`、`typing.Any`。
- 方法内延迟导入：`utils.prompt_sanitize.looks_like_dialogue`（:159，检索结果对话口吻过滤）。
- 鸭子类型持有的跨模块契约面（S3/S4 邻卡）：
  - 向量记忆：`self._vm.store_text_sync`（:145）、`self._vm.search_sync`（:170）；
  - 结构化记忆：`self._sm.add_reflection`（:147，:146 `hasattr` 守卫）、`self._sm.get_reflections`（:187）、`self._sm.has_reflection`（:178，`getattr` 内省）。

**fact_extractor.py**
- 标准库（:1–7）：`json`、`logging`、`re`、`collections.abc.Callable`、`typing.Any`。
- 方法内延迟导入：`utils.prompt_sanitize.is_injectable_fact`（:87，可注入事实闸门；异常吞掉走放行 :90–91）。

### 被谁 import（精确到 file:line）

- `shisi/memory/legacy/memory_pipeline.py:23` — `from .fact_extractor import FactExtractor`（生产管线持有）。
- `shisi/memory/legacy/memory_pipeline.py:25` — `from .reflection_engine import ReflectionEngine`（生产管线持有）。
- `shisi/memory/legacy/__init__.py:4` — re-import `FactExtractor`（**仅 FactExtractor；ReflectionEngine 未进包级出口**）。
- 包外（`api/`、`orchestrator/`、`proactive/`、`tools/`、`shisi/application/`）：无直接 import 本两模块的代码；`shisi/application/memory_service.py:10` 只 import `MemoryPipeline`，经 `self._pipeline.fe`（:95–96）、`self._pipeline.reflection`（:101–102）透传。

### 四类隐形引用排查结论

| 类别 | 证据 | 结论 |
|------|------|------|
| `__all__` re-export | 两文件均无 `__all__`；包级 `legacy/__init__.py:11-16` 仅列 9 个类，含 `FactExtractor`、不含 `ReflectionEngine` | 无经包名再导出的隐形引用 |
| `getattr(obj, "名")` 字符串 | 全仓 `getattr(` 字符串扫描：无一处取本两模块类名/方法名；reflection_engine 自身 :178 的 `getattr(self._sm, "has_reflection", None)` 是向内依赖 S3，非外部对本分片的内省 | 无隐形方法回访 |
| 字符串动态 import（`importlib` / `__import__`） | 全仓 `importlib.util` 仅 `persona_extractor/web_enricher.py:322` 探测 crawl4ai；`__import__` 仅 `tools/builtin/profile_agent_tools.py:555`（asyncio）与 `docs/` 计划稿示例；均不加载本两模块 | 无动态导入 |
| `try/except ImportError` 兜底 | 全仓 `except ImportError` 站点均为可选第三方依赖降级（voice/security/llm_provider/observability/tools 等），无一处包裹本两模块导入；两模块在 pipeline 顶部是普通相对 import，失败即启动报错 | 无降级兜底掩盖 |

## ④ 可删候选

> 裁决口径："可删"必须证明零调用点；下列四类隐形引用已在 §③ 逐类覆盖。下表区分"零调用候选"与"低引用观察项（内部链活，不可独立删）"。

| # | 符号/整文件 | 行号区间 | 行数 | 零引用证据 | 置信度 |
|---|-------------|----------|------|------------|--------|
| 1 | `ReflectionEngine.health_check` | 212–218 | 7 | ① 全仓 grep `health_check`：命中 `memory_pipeline.py:1142`（`self.fe.health_check()`，FactExtractor 侧）、`vector_memory.py`/`structured_memory.py` 各自 health_check，**无一处调用 `self.reflection.health_check()`**；② `memory_pipeline.py:1135-1144` 的 health_check 字典未纳入 reflection；③ `__all__`/getattr/动态 import/ImportError 四类均无（§③）。 | **高**：代码事实零调用；对称探测接口，删除无行为影响。 |
| 2 | `FactExtractor.extract_from_chat` | 94–99 | 6 | ① 全仓 grep `extract_from_chat`：1 命中 = 定义本身（:94）；② 内部亦无自调用——它反向委托 `extract_facts`，`extract_facts` 不调它；③ 四类隐形引用无（§③）。归档测试快照 `aoci.code.txt:742` 与旧 `tests/test_memory_confusion_guards.py` 只作历史痕迹，非可执行调用点。 | **高**：代码事实零调用；public 备用入口，删除不影响抽取链。 |
| 3 | `ReflectionEngine.store_insights` | 122–151 | 30 | 外部 0 调用；唯一 caller 是内部 :59（`maybe_reflect`）。① grep `store_insights`：:59 调用 + :122 定义；② 四类隐形引用无。 | **中**：非死代码（内部落库链活），若反思持久化路径重构可并入 `maybe_reflect`；不建议独立删除。 |
| 4 | `ReflectionEngine.reflect` | 62–74 | 13 | 外部 0 调用；唯一 caller 是内部 :57（`maybe_reflect`）。① grep `reflect(`：proactive 侧 `ase_engine.py:727/841` 调的是 `proactive/reflection.py:19` 同名类（见 §⑦ R2），与本文件无关；本文件仅 :57 内部调用。 | **中**：非死代码（薄 public 入口）；删除需同时改 `maybe_reflect` 直连 `_reflect_with_llm/_reflect_with_rules`。 |
| 5 | `normalize_commitment_text` + `_COMMITMENT_MIN_LEN` + `_COMMITMENT_FORBID` | 54–64 | 11 | 外部 0 调用；唯一 caller 是内部 :81（`extract_facts` 承诺清洗）。① grep `normalize_commitment_text`：:81 调用 + :56 定义；② 常量 `_COMMITMENT_MIN_LEN`/`_COMMITMENT_FORBID` 仅本函数使用；③ 四类隐形引用无。 | **中**：非死代码（承诺清洗闸门在抽取链上）；仅在重构承诺校验为内联逻辑时可一并精简。 |

### 低引用但非死代码（不可删，观察项）

| 符号 | 行号区间 | 行数 | 存活证据 | 备注 |
|------|----------|------|----------|------|
| `FactExtractor` 类本体 | 65–216 | 152 | `memory_pipeline.py:207` 实例化、:968 `extract_facts`、:969 `deduplicate`、:1142 `health_check`；包级 re-export `legacy/__init__.py:4,12` | 抽取链主类，必须保留 |
| `FactExtractor.extract_facts` | 68–93 | 26 | `memory_pipeline.py:968` 真调用 | 抽取主入口 |
| `FactExtractor.deduplicate` | 173–192 | 20 | `memory_pipeline.py:969` 静态调用 | 去重闸门 |
| `ReflectionEngine` 类本体 | 29–218 | 190 | `memory_pipeline.py:218` 实例化、:641 `get_insights`、:1010 `maybe_reflect` | 反思链主类，必须保留 |
| `ReflectionEngine.maybe_reflect` | 43–61 | 19 | `memory_pipeline.py:1010` 真调用 | 反思触发入口 |
| `ReflectionEngine.get_insights` | 152–194 | 43 | `memory_pipeline.py:641` 真调用 | 反思召回入口 |

## ⑤ 必须保留（生产调用链证据）

**裁决：两个模块都不是"仅在初始化时被 import 但从未被调用"——二者在事实抽取链与反思/检索链上均被实际调用。**

1. **FactExtractor 在事实抽取主链真被调用**
   - 装配：`memory_pipeline.py:23` import → :207 `self.fe = fact_extractor or FactExtractor(llm_func=llm_callable)`（可注入替换，:160 构造参数）。
   - 调用点：:968 `facts = self.fe.extract_facts(user_msgs)`；:969 `deduped = FactExtractor.deduplicate(facts)`；:1142 `"fact_extractor": self.fe.health_check()`。
   - 链证据：`orchestrator/optimized_orchestrator.py:1537/1555` 调 `memory.after_chat(**kw)` → `memory_pipeline.py:353` `after_chat` → :416 线程池提交 `_do_fact_extraction` → :919 `_do_fact_extraction` → :952 `_extract_fact_snapshot` → :968/:969 真执行抽取与去重。

2. **ReflectionEngine 在反思/检索链真被调用**
   - 装配：`memory_pipeline.py:25` import → :218 `self.reflection = ReflectionEngine(llm_func=..., vector_memory=..., structured_memory=..., reflection_interval=...)`。
   - 检索调用：`memory_pipeline.py:641` `context["reflections"] = self.reflection.get_insights(query=..., top_k=3, session_id=..., character_id=...)`，位于 :561 `retrieve_context`；上游 `orchestrator/optimized_orchestrator.py:996` 调 `self.components["memory"].retrieve_context(...)`。
   - 反思触发调用：`memory_pipeline.py:1010` `self.reflection.maybe_reflect(facts=..., episodes=..., session_id=..., character_id=...)`，位于 `_extract_fact_snapshot`（抽取入库 count>0 后触发）。

3. **对外适配面与注入扩展点**
   - `shisi/application/memory_service.py` 透传暴露：`.fe`（:95–96）、`.reflection`（:101–102）；`ShisiMemoryService` 构造参数 `fact_extractor`（:26）→ `MemoryPipeline`（:52）。当前 orchestrator 装配（`orchestrator/_init_mixin.py:119-126`）未注入自定义抽取器，走 pipeline 兜底实例化。
   - 跨模块契约面（拆删前必须连同调用方评估）：向量记忆 `store_text_sync/search_sync`、结构化记忆 `add_reflection/get_reflections/has_reflection`（S3/S4 邻卡已登记内侧引用点）。

## ⑥ 行为契约草案（可直接翻译 pytest）

1. `extract_facts`：非 dict 条目跳过；`category` 缺省为 `"general"`；`commitment` 类事实先经 `normalize_commitment_text` 清洗，返回 `None` 的丢弃；`is_injectable_fact` 判为不可注入的丢弃；LLM 分支异常时 `raise`（不静默吞错），由上层保留抽取水位；LLM 条目标 `source="llm"`，规则条目标 `source="rule"`、`confidence=0.5`。
2. `deduplicate`：按 `category` 分组，组内按 `confidence` 降序，同文本只保留首条；空入参返回 `[]`。
3. `extract_from_chat`：只取 `role == "user"` 的 `content`，委托 `extract_facts`；行为与 `extract_facts` 等价（保留为备用/兼容入口）。
4. `maybe_reflect`：按 `(session_id, character_id)` 累计 facts 条数；累计值 `< reflection_interval` 返回 `[]`；达阈后清零并触发 `reflect`；有洞察时落库——向量库写 `store_text_sync`，结构化表写 `add_reflection`（`hasattr` 守卫，缺方法不报错）。
5. `reflect`：`facts` 为空返回 `[]`；LLM 可用走 `_reflect_with_llm`，异常回退 `_reflect_with_rules`；规则兜底按 category 各取末条，最终洞察总数 ≤ 3。
6. `get_insights`：`top_k <= 0` 返回 `[]`；向量路先按 `session_id`/`character_id` 元数据过滤，`has_reflection` 校验为假的丢弃；结构化路回落 `get_reflections`；两路结果均经 `looks_like_dialogue` 过滤（对话口吻内容不进反思），返回前截断到 `top_k`。
7. `store_insights`：空 `insights` 直接返回；`insight_id` 格式为 `ref_{int(timestamp)}_{idx}_{md5(text)[:6]}`；metadata 必带 `type="reflection"`、`session_id`、`character_id`、`timestamp`；向量/结构化写入异常只记 warning 不中断后续条目。
8. `health_check`：`FactExtractor` 返回 `{"llm_available": bool, "rule_patterns": int}`（规则正则总数）；`ReflectionEngine` 返回 `{"llm_available": bool, "vector_available": bool, "structured_available": bool, "reflection_interval": int}`；两者探测均不抛异常。

## ⑦ 阻塞 / 风险

- **R1（历史残留，非阻塞）**：`config/prompts/fact_extractor.yaml` 全仓零代码读取（grep `fact_extractor.yaml` 仅 `aoci.code.txt:112` 归档快照命中）；抽取提示词实际内联在 `fact_extractor.py:104-122`。yaml 与代码双轨并存，后续可单独清理，不影响本分片裁决。
- **R2（同名类混淆风险）**：仓内存在两个 `ReflectionEngine`——本文件 `shisi/memory/legacy/reflection_engine.py:29` 与 `proactive/reflection.py:19`；`proactive/ase_engine.py:18` import 的是后者，:727/:841 的 `self._reflection.reflect(...)` 调用与本分片无关。审计、删改、写测试时必须按模块路径区分，勿把 proactive 独白引擎的调用证据记到本文件头上。
- **R3（联动评估）**：reflection_engine 对 `structured_memory` 的 `add_reflection`/`get_reflections`/`has_reflection` 与对向量记忆的 `store_text_sync`/`search_sync` 是跨模块事实契约；今后裁剪或删除任一落库/检索路径前，必须连同 S3/S4 调用方一并评估，避免反思写入或召回静默失效。
- 阻塞项：无。
