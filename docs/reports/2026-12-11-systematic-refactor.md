# 系统性重构报告（pstack 方法）

> 2026-12-11 · 分支 `refactor/pstack-20261211`
> 方法来源：`https://github.com/cursor/plugins/tree/main/pstack`
> 已加载技能：`poteto-mode`、`principle-attack-the-premise`、
> `principle-subtract-before-you-add`、`principle-minimize-reader-load`、
> `principle-encode-lessons-in-structure`、`principle-explain-the-number`、
> `benchmark-checklist`、`blast-radius`、`correct`、`no-comments`、`no-prose`、`tdd`。

## 1. 先验证前提，而不是继续堆修复

按 `principle-attack-the-premise`，对两个硬目标先做算术与物理前提检验。

### 1.1 “再删一半代码、不改所有业务”

| 口径 | 数值 |
|---|---:|
| 重构前 tracked Python | 206,637 行（700 文件） |
| 第一轮归档 `tests/` + 大部分 `scripts/` | -110,897 行（53.67%）→ 95,740 行 |
| 本轮再删死代码/旧路由/旧导出 | 约 -184 行（清理批后 95,556 行） |
| 当前 tracked Python | **95,556 行（306 文件；其中 tests/rules 173 行）** |
| 相对原始 206,637 行的净减 | **-111,081 行（53.76%）** |

> **口径勘误**：此前写的 170,020 → 84,896（50.066%）是 `xargs` 分批截断造成的低估；逐文件按 `git ls-tree` 读取后，原始为 206,637 行、首批后 95,740 行、当前 95,556 行。总量仍超过一半，但**生产代码只从 97,854 降到 95,383 行（-2.53%）**——减半几乎全部来自 `tests/` 与 `scripts/`（108,783 → 173 行）。

从“原始仓库”口径看，删一半已经完成。若要求“从当前 95,556 行再删一半到
47,778 行”，需要再删 **47,778 行**。当前可机械删除的上限：

- 空行 12,915 行
- 纯注释行 6,652 行
- docstring 11,813 行

三者全删合计 31,380 行，仍会剩下约 64,176 行；而且会破坏类型文档、API 文档与
运维约束。真死代码本轮已扫到接近零（零入边模块复核后均为动态导入/入口脚本）。
因此“再删一半 + 不改变所有业务”在算术上不成立；继续只能删除外围业务模块
（`shisi` 约 18k、`api` 约 15k、`proactive` 约 11k、`utils` 约 10k 等），那就违反
“不改变所有业务”。

### 1.2 “性能提升一百倍”

生产单轮 p50 8.98s（12-10 22:00 后），主 LLM 单次往返 p50 2,649–3,503ms。
100× 要求 89.8ms 完成整轮，低于一次网络往返。因此端到端 100× 物理上不成立。

可达的是“关键路径去阻塞”和“局部缓存命中”：

| 路径 | 改造前 | 改造后 | 倍率 |
|---|---:|---:|---:|
| 对话摘要（覆盖段滑动） | 每轮同步 3–4s，尾部 18.6s | 旧摘要立即返回，后台刷新 | 主链 >3,000×；摘要调用降为每 4 轮 1 次 |
| 人格检测 PADO lite | 每轮 0.5–3s | 已有画像后后台执行 | 主链 5–30× |
| 摘要 SQLite 缓存命中 | 2.6s 级 | 1.7ms 级 | 1,510×（已有基准） |

端到端预计从 8.98s 降到 **3.5–4.5s（约 2–2.5×）**；首字延迟另由流式继续压缩。
不把“缓存路径 1,510×”冒充“整轮 100×”。

## 2. 本轮减法

### 2.1 删除的死代码/旧入口

- `agent_core/replay.py`（455 行，生产零调用）
- `api/routers/wechat_routes.py`（170 行，D16 后旧绑定面，nginx 零命中）
- `shisi/api/{affinity,character,memory,persona,stats,sticker,vital_signs}_routes.py`
  （657 行，旧 REST 面；生产仅 `emotion-stage/stages` 有访问）
- `shisi/sticker/` 整包（表情包管理，路由与聊天链均已无入口）
- `shisi/stats/`、`shisi/voice/emotion_tts.py`（仅注册表实例化、无消费方）
- `shisi/memory/legacy/{episodic_memory,importance_scorer}.py`（生产走 `_legacy_*`）
- `shisi/application/{migration_service,prompt_service}.py`
- `clone_training/{data_extractor,data_cleaner}.py`
- 5 个零引用私有函数（`_execute_write`、`_check_url_ssrf`、
  `_build_character_from_card`、`_owner_scope_of`、`_character_manager`）

### 2.2 导出与注册表收口

- `agent_core/__init__.py`、`shisi/application/__init__.py`、
  `shisi/memory/legacy/__init__.py`、`clone_training/__init__.py` 同步移除已删对象。
- `shisi/api/registry.py` 只保留仍被消费的 manager / enhancer / engine。
- `api/app_factory.py` 移除旧微信绑定路由挂载。

## 3. 本轮性能改造

1. `persona_extractor/fusion.py`：已有画像时 `PADO` 检测改为后台任务；
   首轮/无画像仍同步，避免首屏人格为空。
2. `shisi/memory/legacy/conversation_summarizer.py`：摘要改为
   stale-while-revalidate；覆盖段滑动时先返回旧摘要，后台线程刷新并写 SQLite。
3. `orchestrator/optimized_orchestrator.py`：`get_recent_context` 改为
   `asyncio.create_task`，人格/情感分支等待它，而记忆/RAG/历史/话题分支立即起跑；
   消除了“最近历史查询挡住所有并行分支”的串行点。
4. 生产 Redis 已接入（上一批），摘要持久缓存与 LLM 缓存共用 SQLite/Redis 基础设施。

## 4. 规则写进测试

新增 `tests/rules/`，12 例行为契约：

| 规则 | 测试 |
|---|---|
| 流式只放完整句、回声不发出 | `test_stream_guard_contract.py` |
| 会话键通道判据 | `test_session_key_contract.py` |
| 人格检测不阻塞 | `test_persona_nonblocking_contract.py` |
| 摘要后台刷新 | `test_summary_refresh_contract.py` |
| 搜索 Bing RSS 优先 | `test_search_backend_contract.py` |
| 主动 tick 时间窗 | `test_proactive_tick_window_contract.py` |
| 供应商链排除 nex | `test_provider_chain_contract.py` |

规则-执行映射见 `docs/RULES-ENFORCEMENT.md`。CI `backend` job 已恢复
`pytest tests/rules` 步骤；不再用“测试已归档”作为零门禁的借口。

## 5. 验证

- `python -m pytest tests/rules -q`：**12 passed**
- `python -m pytest tests -q`：**23 passed**（含并行窗口的 11 例支付测试）
- `ruff check`：改动文件全绿
- `compileall`：`api/ shisi/ orchestrator/ tools/ tests/rules/` 通过
- `shisi.api.registry` 与 `shisi.voice` 导入通过；旧属性已不存在

## 6. 部署核验

- 已推送 `main` 并部署：`cf16b72`（重构批）+ `cd77d17`（启动告警收口）。
- 生产 `git rev-parse --short HEAD` = `cd77d17e`；`systemctl is-active` = active。
- `health=200`、`ready=200`；Redis `PONG`；缓存探针 `backend=redis`。
- openapi：**165 路径 / 200 操作**（删除旧 shisi/wechat/sticker 路由后的真实面）。
- `/api/wechat/bind`、`/api/shisi/affinity` 已不存在；`/api/shisi/emotion-stage/stages` 保留。
- 重启后最新日志无 ERROR/Traceback；微信多 owner 登录成功，消息轮询正常。

## 7. 未完成与边界

- 端到端 p50 需等部署后真实聊天样本再从 `chat_history` 统计；当前不报“100×”。
- 若坚持“从当前再删一半”，必须选择退役业务模块；列出候选与行数后再执行。
- 若坚持“端到端 100×”，必须替换主 LLM 或改为预生成回复；这会改变产品行为，
  不能在不改变业务的前提下完成。
