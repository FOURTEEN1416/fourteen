# S6 契约卡片 — shisi/memory/legacy/user_profile.py（全文件 440 行）

> 审计口径：只读源码；本文件是唯一允许的写操作。工作树 `D:\Desktop\ai-girlfriend-refactor`，分支 `wt/refactor-legacy-wechat`，HEAD `e128297`。
> 分片边界：全文件单卡。基线门禁：`py -3.12 -m pytest tests/rules -q` → 12 passed（2026-12-11 实测，改动前）。

## ① 文件元信息

| 项 | 值 |
|----|----|
| 路径 | `shisi/memory/legacy/user_profile.py` |
| 总行数 | 440 行（含尾行；AST 复核符号区间） |
| 职责一句话 | 按 `user_key` 隔离的用户画像 SQLite 仓储：昵称/对 AI 称呼/生日/职业/常住地/偏好/约定/自述/备注的读写、存量称呼语义矫正迁移，以及渲染 LLM 提示词画像块。 |
| 在生产导入链中的位置 | 四个外部模块均在**函数体内懒加载** `default_store`；`shisi/memory/legacy/__init__.py:1-16` **未再导出**本模块任何符号；无顶层 eager import。定位上是 agent-plane event-ledger 画像体系的**读兜底 + 写物化落点**：读路径被主动搭话片段、人设槽注入兜底、查询画像工具兜底调用；写路径由 `runtime.materialize_profile_cache` 物化回写。 |
| 排除目录 | `data/archive/`、`大创赛报名以及后期发展/`、`node_modules/`、`frontend/node_modules/`、`.git/`、`backups/` |

## ② 符号表

引用计数口径：内部 = 本文件内命中；外部 = 排除上述目录后全仓 `.py` 命中。方法行号归属所属类。

| 符号名 | 类型 | 起始行 | 行数 | 全仓引用点（file:line） | 引用数 |
|--------|------|--------|------|--------------------------|--------|
| `logger` | 模块变量 | 13 | 1 | 内部：`user_profile.py:68,203,205,218`；外部：0 | 内部 4 |
| `_BIRTHDAY_PATTERNS` | 模块常量 | 14 | 5 | 内部：`user_profile.py:337`；外部：0 | 内部 1 |
| `_BIRTHDAY_DENY` | 模块常量 | 19 | 1 | 内部：`user_profile.py:326`；外部：0 | 内部 1 |
| `_NAME_PATTERNS` | 模块常量 | 20 | 4 | 内部：`user_profile.py:74,79,364`；外部：0 | 内部 3 |
| `_USER_CALLS_AI_PATTERNS` | 模块常量 | 24 | 3 | 内部：`user_profile.py:54,75,83,354`；外部：0 | 内部 4 |
| `_AI_ADDRESS_TERMS` | 模块常量 | 27 | 5 | 内部：`user_profile.py:86`；外部：0 | 内部 1 |
| `_NAME_STOP` | 模块常量 | 32 | 6 | 内部：`user_profile.py:40,44,359,370`；外部：0 | 内部 4 |
| `_clean_address_name` | 模块 def | 38 | 9 | 内部：`user_profile.py:50,56`；外部：0 | 内部 2 |
| `_first_clean_name` | 模块 def | 47 | 6 | 内部：`user_profile.py:79,83`；外部：0 | 内部 2 |
| `_extract_clean_address` | 模块 def | 53 | 6 | 内部：`user_profile.py:184`；外部：0 | 内部 1 |
| `_resolve_denied_names` | 模块 def | 59 | 11 | 内部：`user_profile.py:399`；外部：0 | 内部 1 |
| `classify_legacy_nickname` | 模块 def | 70 | 19 | 内部：`user_profile.py:176`；外部：0 | 内部 1 |
| `UserProfileStore` | class | 89 | 350 | 外部：0；内部构造：`default_store` L443 | 内部构造 1 |
| `UserProfileStore.__init__` | method | 90 | 13 | 经 L443 构造；外部：0 | 内部 1 |
| `UserProfileStore._conn` | method | 103 | 2 | 内部：`user_profile.py:106,226,278`；外部：0 | 内部 3 |
| `UserProfileStore._ensure_schema` | method | 105 | 32 | 内部：`user_profile.py:102`；外部：0 | 内部 1 |
| `UserProfileStore._backup_dir` | method | 137 | 4 | 内部：`user_profile.py:142,210`；外部：0 | 内部 2 |
| `UserProfileStore._backup_user_profile_table` | method | 141 | 19 | 内部：`user_profile.py:167`；外部：0 | 内部 1 |
| `UserProfileStore._migrate_nickname_semantics` | method | 160 | 59 | 内部：`user_profile.py:136`；外部：0 | 内部 1 |
| `UserProfileStore._now` | method（`@staticmethod`） | 220 | 2 | 内部：`user_profile.py:310`；外部：0 | 内部 1 |
| `UserProfileStore.get` | method | 222 | 18 | 外部：`shisi/agent_plane/runtime.py:33,51`；`tools/builtin/profile_agent_tools.py:392`；内部：`244,324,331,381,388` | 外部 3 / 内部 5 |
| `UserProfileStore.upsert` | method | 240 | 74 | 外部：`shisi/agent_plane/runtime.py:99`；内部：`313,389` | 外部 1 / 内部 2 |
| `UserProfileStore.upsert._pick` | 嵌套 def | 245 | 4 | 内部：`user_profile.py:246,247`（`upsert` 闭包内）；外部：0 | 内部 2 |
| `UserProfileStore.apply_user_utterance` | method | 314 | 76 | 外部：0；内部：0 调用 | 0 |
| `UserProfileStore.to_prompt_block` | method | 390 | 49 | 外部：`proactive/ase_engine.py:782`；`shisi/application/persona_service.py:155`；内部：0 | 外部 2 |
| `default_store` | 模块 def | 439 | 5 | 外部 import/call：`proactive/ase_engine.py:781,782`；`shisi/agent_plane/runtime.py:11,12`；`shisi/application/persona_service.py:152,153`；`tools/builtin/profile_agent_tools.py:12,13` | 外部 8（4 文件） |

## ③ 内部依赖

### 本文件 import 了谁

| 来源 | 符号 | 用途位置（本文件） |
|------|------|--------------------|
| 标准库 `json` | `json` | L152,236,305,306 偏好/约定序列化与反序列化 |
| 标准库 `logging` | `logging` | L13 取 logger |
| 标准库 `re` | `re` | L15-17,21,22,25,329,348,350,352,355,365,378,379 各正则抽取 |
| 标准库 `sqlite3` | `sqlite3` | L104,106,226,227,229,278 连接/查询/写库 |
| 标准库 `contextlib` | `closing` | L106,226,278 连接上下文关闭 |
| 标准库 `pathlib` | `Path` | L92,97,100,139,140,145 路径归一 |
| 标准库 `typing` | `Any` | L9,222,240 等注解 |
| `utils.local_time` | `now_utc_naive` | L11 顶层 import；L144,214,221 时间戳 |
| 懒加载 `shisi.agent_plane.runtime` | `denied_names_for` | L61 函数内 try/except（规避循环依赖；失败按无否认名处理） |
| 懒加载 `utils.project_paths` | `PROJECT_ROOT` | L441 函数内，缺省库路径拼接 |
| 函数内 `warnings` | `warnings.warn` | L315-319 废弃告警 |

### 被谁 import（精确 file:line）

| 引用方 | 行 | 导入形态与调用方法 |
|--------|----|--------------------|
| `proactive/ase_engine.py` | 781 | `from shisi.memory.legacy.user_profile import default_store`；`_user_profile_snippet` 内 try/except Exception；L782 `default_store().to_prompt_block(self._user_key)` |
| `shisi/agent_plane/runtime.py` | 11 | 模块私有 `_store()` 内导入；L12 `default_store()`；L33/L51 `.get(sk)`；L83 取实例、L99 `store.upsert(sk, **fields)` |
| `shisi/application/persona_service.py` | 152 | 主路 `runtime.get_profile_prompt_block`（L145-149）失败后的 legacy 兜底；try/except Exception；L153 `store = default_store()`；L155 `store.to_prompt_block(profile_key)` |
| `tools/builtin/profile_agent_tools.py` | 12 | `_profile_store()` 内导入；L13 `default_store()`；`QueryProfileTool.execute` L389 投影失败兜底，L392 `_profile_store().get(session_key)` |

> 数据级兄弟（不 import 本模块，直读 `user_profile` 表计数）：`shisi/memory/legacy/structured_memory.py:1712,1713,1827,1828`。

## ④ 可删候选

> 隐形引用四类已显式排查：
> - **`__all__` re-export**：本文件无 `__all__`；`legacy/__init__.py:11-16` 的 `__all__` 不含本模块任何符号，包外经包级出口拿不到本文件符号。
> - **`getattr(obj,"名")`**：全仓 `getattr(` 扫描，无 `"apply_user_utterance"` / `"UserProfileStore"` / `"classify_legacy_nickname"` 等字符串命中。
> - **字符串动态 import**：全仓无 `importlib` / `__import__` 指向 `legacy.user_profile`。
> - **`try/except ImportError`**：四个导入点均为函数内 `from ... import`；`ase_engine.py:783`、`persona_service.py:158` 外层为 `except Exception`，全仓 `except ImportError` 分支未引用本模块。

| 符号 | 行号区间 | 行数 | 零引用证据 | 置信度 |
|------|----------|------|------------|--------|
| `UserProfileStore.apply_user_utterance` | 314–389 | 76 | ① 全仓 grep `apply_user_utterance`：`.py` 外部 0 命中；非 `.py` 命中仅为 `AGENTS.md`/`LOG.md`/历史 handoff/`aoci.code.txt` 等文档快照，非运行时引用。② 类内 0 调用（仅其内部反向调用 `self.upsert` L389，无任何调用方）。③ 方法体 L316-319 自带 `DeprecationWarning`（"apply_user_utterance 已废弃；聊天路径请使用 profile_agent LLM 工具"），与 v1.33 起"降为弱兜底"的历史裁决一致。 | **高** |
| `_BIRTHDAY_PATTERNS` | 14–18 | 5 | 全仓 grep 外部 0；本文件仅 L337（`apply_user_utterance` 内）使用。随上一项删除后即零引用。 | **高**（依附 `apply_user_utterance`，须同批清除） |
| `_BIRTHDAY_DENY` | 19 | 1 | 全仓 grep 外部 0；本文件仅 L326（`apply_user_utterance` 内）使用。随上一项删除后即零引用。 | **高**（依附 `apply_user_utterance`，须同批清除） |
| `default_store(db_path=...)` 形参 | 439–443（形参） | 1 | 全仓 4 个调用点（`ase_engine.py:782`、`runtime.py:12`、`persona_service.py:153`、`profile_agent_tools.py:13`）均无参传入；外部 0 传值。属预留 seam，非死码。 | 低（不建议删；删则收窄构造契约） |
| `UserProfileStore` 类名外部直引 | 89–438 | 350 | grep `UserProfileStore` 外部 0 命中——但实例经 `default_store()` 返回后以 `get/upsert/to_prompt_block` 多态调用，**类本体不可删**；列此条仅为防止"类名零直引 → 整类可删"的误判。 | 排除项（必须保留） |

**小结**：代码事实级唯一高置信度死码是 `apply_user_utterance` 方法；其专属正则表 `_BIRTHDAY_PATTERNS`、`_BIRTHDAY_DENY` 为连带死常量。其余私有符号均在内部闭环或承担 schema 迁移/备份/渲染职责。

## ⑤ 必须保留（生产调用链证据）

1. **`default_store` 单例工厂 + `UserProfileStore` 本体**：四个外部模块的唯一入口；`default_store()` 缺省库路径为 `PROJECT_ROOT/data/sqlite.db`（L440-443）。删除本模块会同时打断主动消息画像片段、人设槽 legacy 兜底、查询画像工具兜底三条读链，以及 ledger 物化回写一条写链。
2. **`get` / `upsert` / `to_prompt_block` 三个公开方法**：
   - `get`：`runtime.py:33`（`ensure_profile_seeded` 种子基线）、`runtime.py:51`（称呼语义迁移判定）、`profile_agent_tools.py:392`（查询工具投影失败兜底）。
   - `upsert`：`runtime.py:99`（`materialize_profile_cache` 把 ledger 投影物化回写；上游 `write_profile_from_tool` L272 与 `training_routes.py:645,655`）。
   - `to_prompt_block`：`ase_engine.py:782`（主动搭话画像片段，10 分钟 TTL 缓存）、`persona_service.py:155`（人设槽注入 legacy 兜底）。
3. **建表/迁移/备份内部链**：`__init__ → _ensure_schema → _migrate_nickname_semantics → _backup_user_profile_table → _backup_dir`；`_conn` 供 `get/upsert`；`_now` 供 `upsert` 时间戳。该链在首次实例化时幂等建表、补历史列、备份后做存量称呼语义矫正，是后续全部画像读写的 schema 前提。模块级辅助件 `classify_legacy_nickname` / `_first_clean_name` / `_clean_address_name` / `_extract_clean_address` / `_resolve_denied_names` 分别被迁移判定与提示词渲染闭环调用。

## ⑥ 行为契约草案（可直接翻译 pytest）

1. **`default_store(db_path=None)` 路径解析**：`db_path` 缺省时取 `PROJECT_ROOT / "data" / "sqlite.db"`；传入路径时原样使用；返回 `UserProfileStore` 实例，构造期完成建表与迁移。
2. **`get(user_key)` 空值与 JSON 容错**：`user_key` strip 后为空返回 `{}`；库中无记录返回 `{}`；有记录时 `preferences`/`commitments` 字段 JSON 解析失败回落 `[]`，其余字段按原值返回 dict。
3. **`upsert(user_key, **fields)` 合并语义**：空 key 返回 `{}`；未传入的字段沿用既有记录值；`preferences`/`commitments` 非 list 回落 `[]`；`clear_birthday` 真值清空生日；仅当传入 `nickname`/`user_calls_ai` 且未显式给 `address_semantics` 时，语义版本抬到 `max(既有, 2)`；写库后返回 `self.get(uk)`。
4. **`to_prompt_block` 渲染与可见性**：无画像返回 `""`；`denied_names` 缺省走 `_resolve_denied_names(user_key)`；固定首行 `# 用户画像（稳定事实，以本段为准；段外信息禁止编造）`；昵称在否认名单内、或语义版本 `<2` 且已有 AI 称呼时不可见；偏好最多列 6 条、约定最多列最近 5 条；仅存标题行时返回 `""`；末尾追加"画像未写的信息不得编造"硬约束行。
5. **schema 幂等**：`_ensure_schema` 建 `user_profile` 表；缺 `self_intro`/`user_calls_ai`/`address_semantics` 列时分别 `ALTER TABLE ADD COLUMN`；缺列判定以 `PRAGMA table_info` 为准，重复启动不报错。
6. **称呼迁移备份与审计**：`_migrate_nickname_semantics` 命中存量行前先把全表 dump 为 JSONL 备份；`dry_run=True` 时只扫描记录摘要、不写库；审计摘要追加到 `backup_dir/migration_audit.log`，日志写失败仅 `logger.warning` 不外抛。
7. **隔离与空值守卫**：所有读写先 strip `user_key`；空 key 不产生 SQL 写入，`get` 返回 `{}`；不同 `user_key` 的画像记录互不串扰。
8. **废弃方法遗留行为（删除前的现状钉桩）**：`apply_user_utterance` 被调用即发 `DeprecationWarning`；从文本正则抽取生日/职业/AI 称呼/昵称/约定后走 `upsert`；无任何更新时返回既有画像。**该方法无生产调用方，删除后本断言失效。**

## 阻塞 / 风险

- **隐私敏感路径（AGENTS.md §3）**：画像含生日、称呼、职业、常住地、约定等敏感事实，判删必须以零调用证据为准；本轮唯一达标的是 `apply_user_utterance` 及其两个专属正则，其余符号维持保留。
- **连带删除纪律**：若删 `apply_user_utterance`，必须同批清除 `_BIRTHDAY_PATTERNS`（L14-18）、`_BIRTHDAY_DENY`（L19），否则留下本文件内死常量；删后需复跑 `py -3.12 -m pytest tests/rules -q`（基线 12 passed）并补 import 冒烟（`main.py`、`api.run_api` 可导入）。
- **测试覆盖薄**：`tests/rules/` 0 命中本模块；现役门禁不能替代画像读写/迁移备份的行为回归，删除前建议补临时用例钉住 §⑥ 的 1-6 条。
- **历史文档噪声**：`LOG.md`、`docs/history/`、`aoci.code.txt`、`CODE_GRAPH.md` 中的方法名属流水账/快照，不构成运行时引用；裁决以 §② 全仓 `.py` file:line 为准。
- **环境隔离**：本审计全程未触碰主检出 `D:\Desktop\ai-girlfriend`（另一窗口支付/对账在制品）；未改源码、未 commit。
