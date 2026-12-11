# S7 契约卡片 — legacy/vector_memory.py（VectorMemory 向量存储 / 检索 / 归属清理）

> 审计基线：worktree `D:\Desktop\ai-girlfriend-refactor`，分支 `wt/refactor-legacy-wechat`，HEAD `e128297`。
> 审计方式：只读源码；grep 排除 `data/archive/`、`大创赛报名以及后期发展/`、`node_modules/`、`frontend/node_modules/`、`.git/`、`backups/`（共 299 个 py 文件口径同 `DEPGRAPH.md`）。
> 零引用覆盖四类隐形引用：`__all__` re-export、`getattr(obj, "名")` 字符串、字符串动态 import（`importlib` / `__import__`）、`try/except ImportError` 兜底。

## ① 文件元信息

| 项 | 内容 |
|----|------|
| 文件路径 | `shisi/memory/legacy/vector_memory.py` |
| 文件总行数 | 411 行（末行 411；无尾部空行） |
| 在生产导入链中的位置 | ① `MemoryPipeline.__init__` 直接构造并持有 `self.vm`（`shisi/memory/legacy/memory_pipeline.py:28,191,194`）；② `MemoryPipeline` 把 `self.vm` 注入 `EpisodicMemory`（:203）、`SemanticMemory`（:204）、`ReflectionEngine`（:220-221）；③ `ShisiMemoryService._build_default_memory_backends` 缺省装配（`shisi/application/memory_service.py:15-16,49-50`）；④ 账号注销/清理/核验链路懒加载构造（`api/routers/character_routes.py:551-553`、`api/lifecycle.py:257,318,427,432,438,443`）；⑤ 类经 `shisi/memory/legacy/__init__.py:9` re-export 入 `__all__`（`__init__.py:11`）。 |
| 本分片职责一句话 | ChromaDB 持久化向量后端的单例封装：五个集合（chat_history / user_facts / emotion_logs / episodic_memory / semantic_knowledge）的写入、同步/异步成对检索、事实派生清理、按归属键的批量清除与残留计数、健康探针。 |
| 向量后端与降级口径 | 后端为 **chromadb**（`vector_memory.py:33-35`：`PersistentClient` + `DefaultEmbeddingFunction`）。**缺依赖时静默降级**：`except ImportError` 置 `HAS_CHROMADB=False`（:37-39），`__init__` 仅记 warning「runs in fallback mode」（:126），所有集合保持 `None`；此后各 store 方法返回 `None/False`、各检索方法返回 `[]`，**不抛异常**。注意：这不是切到另一个已删 TTS/向量引擎（不触 L6），属后端不可用的静默退化分支，改造时不得把它误判为可删路径。 |

## ② 符号表

> 外部引用数 = 本分片文件之外的 distinct `file:line` 引用点；内部自调用另注。零引用候选见 §④。

### 模块级符号

| 符号名 | 类型 | 起始行 | 行数 | 全仓引用点（file:line） | 外部引用数 |
|--------|------|--------|------|--------------------------|------------|
| `logger` | 模块常量 | 13 | 1 | 无（仅本文件 `logger.xxx`） | 0 |
| `VectorScopeError` | 异常类 | 14 | 2 | 无（仅本文件 :284 raise） | 0 |
| `_SCOPE_OWNER_KEYS` | 模块常量 | 16 | 1 | 无（内部 :25 用） | 0 |
| `_scope_guard_enabled` | 模块函数 | 17 | 4 | 无（内部 :283 用） | 0 |
| `_where_has_owner_key` | 模块函数 | 21 | 11 | 无（内部 :283 用） | 0 |
| `HAS_CHROMADB` | 模块标志 | 36/38 | 1 | 无（本文件 :123,:406 用；`my_character/tone_mimic.py:50,52,78,206` 为其独立同名定义，非引用） | 0 |
| `Collection` | 类型别名 | 39 | 1 | 无（其余 80 处 `Collection` 命中均为 `typing.Collection`，无关） | 0 |
| `_silence_once` | 模块全局 | 40 | 1 | 无 | 0 |
| `_silence_lock` | 模块全局 | 41 | 1 | 无 | 0 |
| `_embedding_function` | 模块全局 | 42 | 1 | 无 | 0 |
| `_embedding_lock` | 模块全局 | 43 | 1 | 无 | 0 |
| `_silence_stdout` | 上下文管理器 | 44 | 13 | 无（内部 :99 用；`my_character/tone_mimic.py:15,86` 为同名本地实现） | 0 |
| `_do_silence_stdout` | 上下文管理器 | 57 | 32 | 无（内部 :55 用） | 0 |
| `_run_async` | 模块函数 | 89 | 3 | 无（内部各 `_sync` 包装用；其余 7 处 `_run_async` 命中均为各模块本地 `utils.async_utils.run_async` 导入） | 0 |
| `_get_default_embedding_function` | 模块函数 | 92 | 10 | 无（内部 :132 用） | 0 |

### `VectorMemory` 类成员

| 符号名 | 类型 | 起始行 | 行数 | 全仓引用点（file:line） | 外部引用数 |
|--------|------|--------|------|--------------------------|------------|
| `COLLECTIONS` | 类常量 | 103 | 1 | 无（内部 :121,:133,:368,:394 用） | 0 |
| `_instances` | 类缓存 | 104 | 1 | 无（单例池，内部 :108-114 用） | 0 |
| `_instance_lock` | 类锁 | 105 | 1 | 无 | 0 |
| `__new__` | 构造重载 | 106 | 10 | 经类构造点隐式生效（见下「类引用点」） | — |
| `__init__` | 初始化 | 116 | 12 | 同上 | — |
| `_init` | 私有初始化 | 128 | 18 | 无（内部 :124 调） | 0 |
| `document_id` | 静态方法 | 147 | 7 | 无外部调用；内部 :166,:184,:333,:346 用（`api/routers/knowledge_routes.py:177,191` 的 `doc_id` 为本地变量，非本方法） | 0 |
| `store_chat` | 异步实例方法 | 153 | 20 | 无外部直调；仅被 `store_chat_sync`（:174）内部委托 | 0 |
| `store_chat_sync` | 同步实例方法 | 173 | 2 | `shisi/memory/legacy/memory_pipeline.py:397` | 1 |
| `search_chats` | 异步实例方法 | 175 | 2 | 无（详见 §④ 候选 1） | 0 |
| `search_chats_sync` | 同步实例方法 | 177 | 2 | 无（详见 §④ 候选 1） | 0 |
| `store_fact` | 异步实例方法 | 179 | 18 | 反射调用：`shisi/memory/legacy/semantic_memory.py:85`（`getattr(self._vm, "store_fact", None)`），协程分支 :91-94 经 `run_async` 调用 | 1 |
| `store_fact_sync` | 同步实例方法 | 197 | 3 | 无（详见 §④ 候选 6） | 0 |
| `add_batch` | 异步实例方法 | 200 | 14 | 无（详见 §④ 候选 2） | 0 |
| `add_batch_sync` | 同步实例方法 | 214 | 3 | 无（详见 §④ 候选 2） | 0 |
| `search_facts` | 异步实例方法 | 217 | 2 | 无（注意：`semantic_memory.py:183,184,188`、`tools/builtin/extra_tools.py:62,64`、`structured_memory.py:756` 均为 `StructuredMemory.search_facts`，接收方是 `self._sm`，不是 vm；详见 §④ 候选 4） | 0 |
| `search_facts_sync` | 同步实例方法 | 219 | 2 | 无（详见 §④ 候选 4） | 0 |
| `get_all_facts` | 异步实例方法 | 221 | 10 | 无（详见 §④ 候选 3） | 0 |
| `get_all_facts_sync` | 同步实例方法 | 231 | 2 | 无（详见 §④ 候选 3） | 0 |
| `store_emotion_log` | 异步实例方法 | 233 | 18 | 无外部直调；仅被 `store_emotion_log_sync`（:252）内部委托 | 0 |
| `store_emotion_log_sync` | 同步实例方法 | 251 | 2 | `shisi/memory/legacy/memory_pipeline.py:420` | 1 |
| `get_recent_emotions` | 异步实例方法 | 253 | 15 | 无（详见 §④ 候选 5） | 0 |
| `get_recent_emotions_sync` | 同步实例方法 | 268 | 2 | 无（详见 §④ 候选 5） | 0 |
| `_search` | 私有异步检索 | 270 | 38 | `shisi/memory/legacy/semantic_memory.py:154,158,160`（`hasattr` 探测后直调） | 3 |
| `_SEARCH_ROUTES` | 类路由表 | 308 | 5 | 无（内部 :317 用） | 0 |
| `search` | 异步实例方法 | 313 | 13 | 无外部直调；仅被 `search_sync`（:327）内部委托 | 0 |
| `search_sync` | 同步实例方法 | 326 | 2 | `shisi/memory/legacy/_legacy_episodic_memory.py:58`；`shisi/memory/legacy/reflection_engine.py:170`；`shisi/memory/legacy/semantic_memory.py:163`（兜底分支） | 3 |
| `store_text` | 异步实例方法 | 328 | 12 | 无外部直调；仅被 `store_text_sync`（:341）内部委托 | 0 |
| `store_text_sync` | 同步实例方法 | 340 | 3 | `shisi/memory/legacy/_legacy_episodic_memory.py:41`；`shisi/memory/legacy/reflection_engine.py:145`；`shisi/memory/legacy/semantic_memory.py:103` | 3 |
| `invalidate_fact_derivatives` | 实例方法 | 343 | 10 | 装配点：`memory_pipeline.py:196`（`getattr(self.vm, "invalidate_fact_derivatives", None)`）挂为 `self.sm._derived_memory_invalidator`；回调点：`structured_memory.py:926` 以 `(fact, user_key)` 调用 | 1（接线） |
| `purge_owner_data` | 实例方法 | 353 | 26 | `api/routers/character_routes.py:553`；`api/lifecycle.py:321,434` | 3 |
| `count_owner_data` | 实例方法 | 379 | 25 | `api/lifecycle.py:445` | 1 |
| `health_check` | 实例方法 | 404 | 8 | `memory_pipeline.py:1140`（管线状态快照）；`observability/health.py:92-93`（组件健康探针注册） | 2 |

> 类 `VectorMemory` 本身的外部引用点：`api/routers/character_routes.py:551`（import）、`api/lifecycle.py:257,427,438`（import）、`shisi/application/memory_service.py:15`（import）、`memory_pipeline.py:28`（import）、`shisi/memory/legacy/__init__.py:9`（re-export）；构造点：`character_routes.py:552`、`lifecycle.py:318,432,443`、`memory_service.py:16`、`memory_pipeline.py:191`。

## ③ 内部依赖

### 本文件 import 了谁

- 标准库（:3-11）：`asyncio`、`contextlib`、`hashlib`、`json`、`logging`、`os`、`threading`、`datetime.timezone`、`typing.Any`。
- 可选第三方（:32-39）：`chromadb`、`chromadb.api.models.Collection.Collection`、`chromadb.utils.embedding_functions`；`ImportError` 时降级（见 §①）。
- 方法内延迟导入（:90）：`utils.async_utils.run_async`（`_run_async` 包装）。
- 文件内依赖：`_get_default_embedding_function` ← `_init`；`_silence_stdout` ← embedding 初始化；各 `_sync` 包装 ← `_run_async` + 对应异步方法；`document_id` ← `store_chat/store_fact/store_text/invalidate_fact_derivatives`。

### 被谁 import（精确到 file:line）

| 引用方 | 行 | 取的符号 / 用途 |
|--------|----|----------------|
| `shisi/memory/legacy/memory_pipeline.py` | 28 | `from .vector_memory import VectorMemory`（管线持有 `self.vm`） |
| `shisi/memory/legacy/__init__.py` | 9 | re-export 入包；`__all__` :11 导出类名，**不导出任何方法** |
| `shisi/application/memory_service.py` | 15 | 懒加载 import，:16 缺省装配 |
| `api/routers/character_routes.py` | 551 | 懒加载 import，:552 注销角色时清向量 |
| `api/lifecycle.py` | 257 | 懒加载 import（`_character_instances_purge._vectors`） |
| `api/lifecycle.py` | 427 | 懒加载 import（`_memory_vectors_purge`） |
| `api/lifecycle.py` | 438 | 懒加载 import（`_memory_vectors_verify`） |

> 无 `importlib` / `__import__` 动态指向本模块；无任何 `try/except ImportError` 包裹本模块导入；`tests/` 现役规则测试（`tests/rules/`）0 命中本模块。

## ④ 可删候选

> 裁决口径：下列符号已逐一覆盖四类隐形引用——`__all__`（仅导出类）、`getattr` 字符串名、动态 import、ImportError 兜底。grep 模式：方法名 `Select-String -SimpleMatch` 全仓 299 个 py 文件（排除清单同 §0），再扫 `frontend/src`、`config/`、yaml/json/toml/html/ts/tsx/js 资产。

| # | 符号 | 行号区间 | 行数 | 零引用证据 | 置信度 |
|---|------|----------|------|------------|--------|
| 1 | `search_chats` + `search_chats_sync` | 175–178 | 4 | ① 方法名全仓 py：0 外部命中（定义本身除外）；② 非 py 资产：0；③ 前端 `frontend/src`：0；④ `__all__`：无方法导出；⑤ getattr 字符串枚举：无 `"search_chats"` 名；⑥ 无动态 import；⑦ 无 ImportError 兜底。与结构化层 S3 的 `get_facts/search_facts` 不同接收器，不存在功能替代但也无调用方。 | **高** |
| 2 | `add_batch` + `add_batch_sync` | 200–216 | 17 | ① py 全仓 `add_batch`：0 外部命中（`semantic_memory.add_facts_batch` 为结构化层符号，无关）；② 非 py 资产：0；③ 其余四类隐形引用：均未命中。批量写入面从未被管线/工具/适配器使用。 | **高** |
| 3 | `get_all_facts` + `get_all_facts_sync` | 221–232 | 12 | ① py 全仓：0 外部命中；② 非 py 资产：0；③ 无 getattr 字符串、无动态 import、无 ImportError 兜底。结构化层等价能力走 `StructuredMemory.get_facts`（S3 卡片已证 17 处调用），向量全量拉取面无人用。 | **高** |
| 4 | `search_facts` + `search_facts_sync`（vm 侧） | 217–220 | 4 | ① 同名 grep 外部命中 6 处，逐处核对接收方均为 `self._sm`：`semantic_memory.py:183,184,188`、`extra_tools.py:62,64`、`structured_memory.py:756`（定义）；无一处经 `self.vm` / `self._vm` / `vector_memory` 接收；② py 其余位置：0；③ 非 py 资产：0；④ 四类隐形引用：未命中。 | **高** |
| 5 | `get_recent_emotions` + `get_recent_emotions_sync` | 253–269 | 17 | ① py 全仓：0 外部命中；② 非 py 资产：0；③ 无 getattr 字符串 / 动态 import / ImportError 兜底。情绪检索面无 caller。 | **高** |
| 6 | `store_fact_sync` | 197–199 | 3 | ① py 全仓：0 外部命中；② 异步孪生 `store_fact` 由 `semantic_memory.py:85` 反射存活，同步孪生无人调；③ 四类隐形引用：未命中。 | **高** |

### 低引用但链活（不可删，观察项）

| 符号 | 行号区间 | 存活证据 | 备注 |
|------|----------|----------|------|
| `search`（异步） | 313–325 | 经 `search_sync:327` 委托；`search_sync` 有 3 处外部调用（episodic:58、reflection:170、semantic:163） | 仅同步包装可达，不可随 `search_sync` 一并拆 |
| `store_text`（异步） | 328–339 | 经 `store_text_sync:341` 委托；`store_text_sync` 有 3 处外部调用 | 同上 |
| `store_chat` / `store_emotion_log`（异步） | 153–172 / 233–250 | 分别被各自 `_sync` 包装委托，`_sync` 管线在用 | 异步本体不直调但链活 |
| `semantic_memory.py:162-165` 的 `search_sync` 兜底分支 | — | 进入条件是 `self._vm` 无 `_search`；当前 `VectorMemory` 恒有 `_search`，该分支对现后端休眠，属鸭子类型兼容层 | 拆 `_search` 前必须先评估此分支 |
| `_collections`（私有 dict） | 120 | `semantic_memory.py:111` 跨模块直读（`getattr(self._vm, "_collections", None)`）取 `semantic_knowledge` 集合直写 | 私有字段已是跨模块事实契约，重命名字段须同步 |

## ⑤ 必须保留（生产调用链证据）

1. **向量写入主链（聊天 / 情绪 / 事实 / 情节与反思文本）**：
   - 聊天向量落库：`memory_pipeline.py:397` → `self.vm.store_chat_sync(...)`，回执 `stored_vector` 写入结果快照。
   - 情绪向量落库：`memory_pipeline.py:420` → `self.vm.store_emotion_log_sync(...)`。
   - 事实向量落库：`semantic_memory.py:85-94` 反射取 `self._vm.store_fact`（协程经 `run_async` 调用），失败回落 `store_text_sync`（:102-106）。
   - 情节 / 反思向量落库：`_legacy_episodic_memory.py:41`、`reflection_engine.py:145` → `store_text_sync`。
2. **向量召回面**：`semantic_memory.py:151-161` 经 `hasattr(self._vm, "_search")` 直调 `_search("user_facts", ...)`（`scope="global"` 或带归属键）；情节召回 `_legacy_episodic_memory.py:58`、反思召回 `reflection_engine.py:170` 经 `search_sync`；管线召回链路 `memory_pipeline.py:590,599,606` 汇总 episodic / semantic 结果。
3. **账号注销清理与核验链（合规/多用户隔离硬约束）**：
   - `purge_owner_data`：注销角色 `character_routes.py:553`；清账号向量 `lifecycle.py:321`（按 character_id）、`:434`（按 user_key/session_id/character_id）。
   - `count_owner_data`：账号核验 `lifecycle.py:445`，与 purge 成对注册在 `lifecycle.py:766` 的 `("memory_vectors", ...)` 维护项。
   - 事实派生清理接线：`memory_pipeline.py:196` 把 `invalidate_fact_derivatives` 挂为结构化层 `_derived_memory_invalidator`；结构化删事实时 `structured_memory.py:922-926` 逐受害者回调，清理向量侧事实 / 反思 / 派生知识。
4. **健康探针**：`memory_pipeline.py:1140` 状态快照 `"vector_memory": self.vm.health_check()`；`observability/health.py:92-93` 注册到组件健康检查（`api/run_api.py:67` 启动期探针）。

## ⑥ 行为契约草案（可直接翻译 pytest）

1. **单例**：相同 `chroma_path` 绝对路径的多次 `VectorMemory(...)` 构造返回同一实例；不同路径返回不同实例；构造过程经 `__new__` 双检锁，不重复 `_init`。
2. **缺后端降级**：`HAS_CHROMADB=False` 时构造不抛异常，`_collections` 全为 `None`；任意 store 方法返回 `None`（或 `False`），任意检索方法返回 `[]`，`health_check()["chromadb_available"]` 为 `False`。
3. **文档 ID 幂等**：`document_id(kind, text, metadata)` 对相同输入产出稳定的 `{kind}_{sha256}`；`metadata` 中 `session_id/user_key/character_id/...` 任一归属键不同则 ID 不同。
4. **写入容错**：各 `store_*`/`add_batch`/`store_text` 在集合缺失时提前返回 `None/False`；ChromaDB 操作抛异常时记 warning 并返回 `None/False/[]`，不向调用方抛出。
5. **作用域检索闸门**：`scope="scoped"` 且 `where` 为 `None`、或递归遍历后不含 `user_key`/`session_id` 归属键时，`_search` 抛 `VectorScopeError`；`scope="global"` 显式放行并记 warning；环境变量 `VECTOR_SCOPE_GUARD=0/false/off` 关闭闸门。
6. **检索路由与排序**：`search` 的 `filter_dict.type` 命中 `episode/fact/reflection` 时路由到 `_SEARCH_ROUTES` 指定集合；未命中则跨全部集合召回并按 `distance` 升序截断 `top_k`；`top_k <= 0` 返回 `[]`。
7. **归属清除**：`purge_owner_data` 在三类键全空时返回 `{}`；非空时按 `$or` 组合条件逐集合 `delete`，回执 `{collection: 删除条数}`（before-after 计数差，下限 0）；任一集合清除失败抛 `RuntimeError`，不吞错。
8. **残留计数**：`count_owner_data` 在三类键全空时返回 `{}`；非空时逐集合 `get(where, include=[])` 统计 `ids` 长度；任一集合查询失败抛 `RuntimeError`；返回 dict 键为集合名、值为残留条数。

## ⑦ 阻塞 / 风险

- **R1（静默降级可见性，按 L6 口径标记为风险而非可删）**：chromadb 缺失时整体进入 fallback mode（:126），写/检索静默返回空值，调用方 `semantic_memory.py:179` 外层虽有兜底 warning，但向量退化在主链上不报错。后续若拆减 §④ 候选方法，勿把 `HAS_CHROMADB` 分支本身当死代码；它是后端不可用的保护路径。
- **R2（异常吞噬面）**：`_init` 捕获 `BaseException`（:142）仅放行 `KeyboardInterrupt/SystemExit`，其余初始化失败记 error 不阻断启动；各方法检索/写入 except 后返回空。删除候选方法时不要连带改动这些容错边界。
- **R3（闸门异常类型未被上层兜底）**：`_search` 在 scope 闸门失败时抛 `VectorScopeError`；`semantic_memory.py:159` 的兜底只接 `TypeError`，不捕获本异常。若后续调整闸门语义，需同步评估 `semantic_memory.search` 的异常面。
- **R4（私有字段跨模块契约）**：`semantic_memory.py:111` 直读 `self._vm._collections` 写 `semantic_knowledge`；`memory_pipeline.py:196` 以 getattr 取 `invalidate_fact_derivatives`。这两处是鸭子类型契约，重构字段名/方法名前必须同步。
- **R5（同名歧义提醒）**：`search_facts` / `add_batch` 在结构化层与向量层同名，后续任何跨层检索清理必须按接收方（`self.sm` vs `self.vm`）区分，不可仅凭方法名判死。
- 阻塞项：无。未改源码、未 commit；现役基线 `py -3.12 -m pytest tests/rules -q` 保持 12 passed（基线见 `DEPGRAPH.md` §5，本卡片未跑测试、未触代码）。
