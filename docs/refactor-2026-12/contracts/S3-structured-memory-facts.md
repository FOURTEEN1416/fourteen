# S3 契约卡片 — structured_memory.py 事实增删查改 / 检索 / 置信度 / 软删·回收站·水位 / 语义相似（边界）

> 审计基线：worktree `D:\Desktop\ai-girlfriend-refactor`，分支 `wt/refactor-legacy-wechat`，HEAD `e128297`。
> 审计方式：只读源码；grep 排除 `data/archive/`、`大创赛报名以及后期发展/`、`node_modules/`、`frontend/node_modules/`、`.git/`、`backups/`（`data/` 已在 `.gitignore`）。
> 跨分片归属：顶层 def/class（含类内 def 取起始行）落在 655–1042 区间者归本分片。

## ① 文件元信息

| 项 | 内容 |
|----|------|
| 文件路径 | `shisi/memory/legacy/structured_memory.py` |
| 文件总行数 | 1876 行（本分片区间 655–1042，共 388 行） |
| 在生产导入链中的位置 | `MemoryPipeline` 持有 `self.sm`（`shisi/memory/legacy/memory_pipeline.py:193-195`）；`MemoryService` 默认装配（`shisi/application/memory_service.py:18-19, 43-51`）；orchestrator 挂 `components["structured_memory"]`（`orchestrator/_init_mixin.py:129`）；账号 purge/preview/verify 路径直连构造（`api/lifecycle.py:365, 375, 385, 1043`）。类经 `shisi/memory/legacy/__init__.py:8` re-export。 |
| 本分片职责一句话 | 事实层主表 `user_facts` 的写入（去重合并/回执）、查询与 FTS/LIKE 检索、置信度与访问计数更新、软删连带清理与删除水位、回收站 TTL 出库与水位裁剪。 |
| 相邻分片边界 | `fact_semantic_similarity`（1043 起）、`find_semantic_duplicate_candidates`（1055 起）、`dedupe_exact_facts`（1087 起）、`add_facts_batch`（1156 起）归属下一分片；本分片不负责语义相似判定本体。 |

## ② 本分片符号表

> 引用数 = 本分片文件之外的 distinct `file:line` 引用点（含 getattr 字符串/hasattr 内省点）；内部自调用另注。

| 符号名 | 类型 | 起始行 | 行数 | 全仓引用点（file:line） | 外部引用数 |
|--------|------|--------|------|--------------------------|------------|
| `add_fact` | 实例方法 | 655 | 14 | 调用：`tools/builtin/profile_agent_tools.py:259`；`shisi/memory/legacy/semantic_memory.py:68, 74, 76`；`api/routers/safety_routes.py:146`。内省：`semantic_memory.py:66`（`_accepts_user_key(self._sm.add_fact)`）。内部：本文件 659 调 `add_fact_receipt` | 6 |
| `add_fact_receipt` | 实例方法 | 669 | 56 | getattr：`semantic_memory.py:59`。内部调用：本文件 659（`add_fact`）、1161（`add_facts_batch`，跨分片） | 1 |
| `get_facts` | 实例方法 | 725 | 31 | `api/routers/character_routes.py:1002`；`api/routers/misc_routes.py:272`；`tools/builtin/profile_agent_tools.py:365, 399, 525(hasattr), 526`；`tools/builtin/extra_tools.py:70, 75`；`shisi/memory/legacy/semantic_memory.py:217(内省), 218, 222, 224`；`shisi/memory/legacy/memory_pipeline.py:436, 627, 800, 886, 1096`；`proactive/proactive_hooks.py:122`；`shisi/application/memory_service.py:351`；`shisi/agent_plane/curator.py:73` | 17 |
| `search_facts` | 实例方法 | 756 | 52（嵌套 `_filter` 774–784） | `semantic_memory.py:183(内省), 184, 188`；`tools/builtin/extra_tools.py:62(hasattr), 64` | 5 |
| `is_deleted_source` | 实例方法 | 808 | 9 | getattr：`shisi/memory/legacy/memory_pipeline.py:971`。内部调用：本文件 686 | 1 |
| `has_active_fact` | 实例方法 | 817 | 2 | getattr：`semantic_memory.py:175`。内部：本文件 818 委托 `find_active_fact_id` | 1 |
| `find_active_fact_id` | 实例方法 | 819 | 10 | `memory_pipeline.py:533` | 1 |
| `has_reflection` | 实例方法 | 829 | 6 | getattr：`shisi/memory/legacy/reflection_engine.py:178` | 1 |
| `update_fact_confidence` | 实例方法 | 835 | 7 | `shisi/agent_plane/curator.py:103(hasattr), 105`；`semantic_memory.py:242` | 3 |
| `increment_fact_access` | 实例方法 | 842 | 12 | `memory_pipeline.py:832(hasattr), 834`；`tools/builtin/extra_tools.py:82(hasattr), 84` | 4 |
| `delete_fact` | 实例方法 | 854 | 76 | `tools/builtin/profile_agent_tools.py:352, 369`；`shisi/agent_plane/curator.py:84, 93`；`shisi/application/memory_service.py:322`；`memory_pipeline.py:909, 1106, 1127`；`semantic_memory.py:244(内省), 245, 247` | 10 |
| `restore_fact_from_recycle` | 实例方法 | 930 | 42 | 无（详见 §④ 候选 1） | 0 |
| `purge_expired_recycle_bin` | 实例方法 | 972 | 40 | getattr 字符串调度：`memory_pipeline.py:688` | 1 |
| `prune_deletion_watermarks` | 实例方法 | 1012 | 29 | getattr 字符串调度：`memory_pipeline.py:689` | 1 |

## ③ 内部依赖

### 本分片 import 了谁

- 文件顶层（`structured_memory.py:14-21`）：
  - `utils.session_key`（别名 `session_key_mod`）
  - `utils.local_time`：`local_day_utc_bounds`、`local_text_to_utc_text`、`now_utc_naive`、`to_utc_naive`、`utc_text_to_local_text`
- 方法内延迟导入：`pathlib.Path`（25、34）、`utils.project_paths`（27、38）、`json`（856、931）、`datetime.timedelta`（857）。
- 依赖同文件其他分片的符号：
  - `_conn`（618，读写连接上下文）
  - `identity_keys`（404，跨身份组键展开）
  - `facts_near_duplicate`（633，近重复判定）
  - `_dedup_identity_equivalents`（638，等价身份结果去重）
  - `_has_table`（1768，表存在性探测）
  - `_write_jsonl_backup`（31，清理前 JSONL 归档）

### 被谁 import（精确到 file:line）

- `shisi/memory/legacy/memory_pipeline.py:27` — `from .structured_memory import StructuredMemory`（生产管线持有）
- `api/lifecycle.py:95`（`import structured_memory as _sm_mod`）、`:360`、`:370`、`:379`、`:1040`、`:1044`
- `api/routers/training_routes.py:292`
- `orchestrator/optimized_orchestrator.py:1601-1602`
- `proactive/target_eligibility.py:127`
- `shisi/agent_plane/curator.py:45, 68`
- `shisi/application/memory_service.py:18, 272, 317, 343`
- `tools/builtin/profile_agent_tools.py:215, 340, 396`
- 包级 re-export：`shisi/memory/legacy/__init__.py:8`（`__all__` 11-16 仅导出类，不导出任何方法）

## ④ 可删候选

> 裁决口径：“可删”必须证明零调用点；下列四类隐形引用已逐一覆盖——`__all__` re-export、`getattr(obj, "名")` 字符串、字符串动态 import（`importlib` / `__import__`）、`try/except ImportError` 兜底。

| 符号 | 行号区间 | 行数 | 零引用证据 | 置信度 |
|------|----------|------|------------|--------|
| `restore_fact_from_recycle` | 930–971 | 42 | ① 全仓 grep 方法名（`*.py`）：1 命中 = 定义本身（`structured_memory.py:930`）；② 前端 `frontend/src` + e2e grep `restore/recycle`：无回收站恢复调用；③ `config/` 下 yaml/json/toml 无方法名映射；④ `__all__`：本文件无，`legacy/__init__.py:11-16` 仅导出类；⑤ getattr 字符串枚举（`getattr(..., "<S3 方法名>")`）未命中本符号；⑥ 全仓无 `importlib` / `__import__` 指向本模块；⑦ 无包裹本模块导入的 `try/except ImportError` 兜底。历史痕迹仅 `LOG.md:1420`（批次记录）与 `aoci.code.txt:874`（归档测试认知快照），均非可执行调用点。 | **中**：代码事实零调用；但它是 B5「回收站可恢复」设计的预留出口，删除后回收站行只能 SQL 手工恢复，属数据安全兜底类接口，建议确认产品/运维侧无人工恢复诉求后再删（见 §⑦ 风险 R1） |

### 低引用但非死代码（不可删，列为观察项）

| 符号 | 行号区间 | 行数 | 存活证据 | 备注 |
|------|----------|------|----------|------|
| `has_active_fact` | 817–818 | 2 | `semantic_memory.py:175-177`：`getattr` 取到后在向量召回过滤中条件调用 | 薄包装，仅服务 `search` 向量分支 |
| `is_deleted_source` | 808–816 | 9 | `memory_pipeline.py:971-972` getattr 调用；内部 686 调用 | 事实抽取防重放闸门 |
| `prune_deletion_watermarks` | 1012–1040 | 29 | `memory_pipeline.py:689` 日维护 getattr 调度链（见 §⑤-2） | 低频但链活 |
| `purge_expired_recycle_bin` | 972–1011 | 40 | `memory_pipeline.py:688` 日维护 getattr 调度链（见 §⑤-2） | 低频但链活 |

## ⑤ 必须保留（生产调用链证据）

1. **事实写入主链不可替代**：消息抽取/工具写入经 `SemanticMemory` 包装层落到 `add_fact` / `add_fact_receipt`——`memory_pipeline.py:989`（抽取入库）、`semantic_memory.py:68/74/76`、`profile_agent_tools.py:259`（remember_facts 工具）、`safety_routes.py:146`（上传文档分片入库）。回执 action（`inserted` / `reinforced` / `invalid` / `skipped_deleted_source`）与返回码 -1 / -2 被调用方语义化处理（`profile_agent_tools.py:250-274`、`semantic_memory.py:78-79`）。
2. **删除隔离 + 兜底清理链活**：`delete_fact` 在 `curator.py:84/93`（记忆整理归档）、`memory_service.py:322`（forget_fact）、`memory_pipeline.py:909/1106/1127`（遗忘/去重/批量清理）、`profile_agent_tools.py:352/369`（forget_facts 工具）被调用；回收站 TTL 出库与水位裁剪由 APScheduler 每日 0:05 任务驱动：`proactive/scheduler.py:502-504`（job 注册，cron 配置 :81）→ `_run_daily_maintenance` :2505-2522 → `memory_pipeline.daily_maintenance` :654 → getattr 调度 :687-700。
3. **结构化事实检索面**：`get_facts` 服务画像查询（`profile_agent_tools.py:399/526`、`memory_service.py:351`）、主动搭话承诺事实召回（`proactive/proactive_hooks.py:122`）、curator 全量扫描（`curator.py:73`）、管理端列表（`character_routes.py:1002`、`misc_routes.py:272`）；`search_facts` 服务工具模糊检索（`extra_tools.py:64`）与语义层结构化分支（`semantic_memory.py:184/188`）。身份隔离统一经 `identity_keys` 展开后按 `user_key` 过滤。

## ⑥ 行为契约草案（可直接翻译 pytest）

1. `add_fact`：空/纯空白文本返回 `-1`；`source_last_id` 命中删除水位（`is_deleted_source` 为真）返回 `-2`；其余返回新事实或被合并事实的正整数 `fact_id`。
2. `add_fact_receipt`：与既有 active 事实近重复（`facts_near_duplicate` 为真）时走 UPDATE——`confidence` 取两者 max、`access_count + 1`、topics 去重合并、刷新 `last_seen_at` / `updated_at`，回执 `action="reinforced"`；无近重复时 INSERT 新行，回执 `action="inserted"`；返回 dict 必含 `fact_id` 与 `action` 键。
3. `get_facts`：结果仅含 `status='active'` 且 `confidence >= min_confidence` 的事实；`user_key` 非空时按 `identity_keys` 身份组集合过滤；`owner_prefix` 非空时按 `substr(user_key,1,n)` 前缀匹配；最终结果经 `_dedup_identity_equivalents` 等价去重。
4. `search_facts`：优先 FTS5 `MATCH` 按 rank 排序限 20 条；FTS 抛错时回落 `LIKE %kw%` 按 confidence 降序限 20 条；两路结果都必须 `status='active'` 且归属允许键集合（`include_legacy=True` 时额外允许空键）。
5. `delete_fact`：待删行不存在返回 `False`；调用键与归属键分属不同身份组时拒绝删除，记 warning 并返回 `False`；`recycle=True` 时先将被删事实（含近等价连带项）序列化写入 `memory_recycle_bin`，再删主表，并清理以该事实为来源的 `reflections`；删除后为每个身份组 upsert `fact_deletion_watermarks`（`through_chat_id` 取该组当前最大 chat id）；完成后返回 `True`；存在 `_derived_memory_invalidator` 时逐事实回调派生向量清理，回调异常不回滚主库删除。
6. `update_fact_confidence`：仅按 `id` 更新 `confidence` 与 `updated_at`，不改动其他列；`increment_fact_access` 对给定 `fact_ids` 批量 `access_count + 1`，空列表直接返回 `0`。
7. `purge_expired_recycle_bin`：`restore_before` 早于 `cutoff = now - grace_days` 的回收站行，先 JSONL 备份到 `data/backups/memory_lifecycle/`（或 `backup_dir`），再物理删除；表不存在时返回 `{"expired": 0, "deleted": 0, "backup": None}`；返回 dict 必含 `expired` / `deleted` / `backup`。
8. `prune_deletion_watermarks`：水位行 `through_chat_id < 该 user_key 最早 chat_history id` 判为死水位，先备份再删除；表不存在返回 `{"candidates": 0, "pruned": 0, "backup": None}`；返回 dict 必含 `candidates` / `pruned` / `backup`。

## ⑦ 阻塞 / 风险

- **R1（唯一实质风险）**：`restore_fact_from_recycle` 虽零调用，但其对应「B5 回收站可恢复」设计承诺。若直接删除，回收站存量行在代码层无任何恢复路径，只能 DBA SQL 手工回灌；建议在补齐/确认无 admin 恢复入口诉求后再删，勿与回收站写入路径（`delete_fact` 890-905）同步拆除。
- **R2（移交相邻分片）**：`structured_memory.py:1041-1042` 存在重复堆叠的 `@staticmethod` 装饰器，附着于下一分片符号 `fact_semantic_similarity`（1043），与本分片无关，移交 S4 清理。
- **R3（联动评估）**：`fact_deletion_watermarks` 表由 `delete_fact` 912-920 写入、`is_deleted_source` 808-816 读取、`prune_deletion_watermarks` 1012-1040 裁剪，三者联动；今后裁剪或删除任一写入路径前，必须连同读取方一并评估，避免防重放闸门失效。
- 阻塞项：无。
