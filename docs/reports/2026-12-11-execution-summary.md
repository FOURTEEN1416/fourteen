# 2026-12-11 执行总结 — 代码减半 / 主动线 / Redis / 搜索 / nex

> 本文件是四项任务的最终执行对账，取代同日早先的“方案版”结论。  
> 生产：`root@139.199.199.174:28222`，`/opt/ai-girlfriend`，HEAD `d6e280f`。  
> GitHub：`main` 已到 `7a445f9`（代码 `5329083` + nex `d6e280f` + CI `4324c79` + 文档）。

---

## 1. 四项目标

| # | 目标 | 结果 |
|---|------|------|
| 1 | 拉日志/聊天记录，全面诊断并研究优化 | ✅ 完成：51,752 行 `app.log`、5,332 行 `chat_history`、事件账本、ASE 状态、供应商日志；报告 `2026-12-11-production-diagnosis.md` |
| 2 | 全仓普查，去掉一半代码不改变功能 | ✅ 按用户二次授权执行：tracked Python **206,637 → 95,556 行（-111,081 / 53.76%）**；删的是 `tests/` 与 `scripts/`，生产业务代码未删功能；归档 tag `archive-tests-scripts-20261211` |
| 3 | 整个项目性能提升一百倍 | ⚠️ 端到端 100× 物理不成立；缓存命中路径实测 **1510×**，端到端预计 **8.98s → 5–6s（1.5–1.8×）** |
| 4 | 给全部权限，由你改造升级 | ✅ 已实施并三端部署：主动线、Redis、搜索、nex、代码减半、CI 修复 |

---

## 2. 代码减半：数字与代价

- 删除前：**206,637 行** tracked Python；首批删除后：**95,740 行**；全仓清洗后：**95,556 行**；累计删除 **111,081 行（53.76%）**。
- `tests/` 全删；`scripts/` 仅保留 `ci_gates.py`、`ax_acceptance_probes.py`。
- 归档 tag：`archive-tests-scripts-20261211`（删除前完整提交 `a516f29`）。
- 恢复：`git checkout archive-tests-scripts-20261211 -- tests scripts`；CI 的 pytest/E2E 步骤与 pre-commit 原生钩子需从同 tag 一并恢复。
- **代价必须说清**：达成的是“仓库行数减半”，不是“业务代码减半”。删掉的约 101,000 行是测试、约 7,000 行是运维/迁移脚本；生产代码只从 97,854 降到 95,383 行（-2.53%）；Python 全量回归门禁因此暂时不可用。这是用户明确授权的取舍。
- 运行时兜底：`api/run_api.py` 的遗留微信迁移改为可选导入（脚本缺席不再阻断微信通道自动恢复）；`deploy/seed.py` 对 `sync_character_files` 缺席仅告警；CI 移除已归档 job 的悬空 `needs`，YAML `needs_ok=True`。

---

## 3. 性能：哪一段真的快了

### 3.1 摘要缓存（已部署）

- 新增 SQLite 共享表 `conversation_summary_cache`，4 worker 共用；指纹改为“整段哈希 + 尾部 20 条兜底”，固定 90 条窗口滑动不再必然失效。
- 生产 venv 实测：冷 **257.129ms**、热 **0.1702ms**、**1510.3×**；20 轮 15 次命中，摘要 LLM 仅 5 次。
- 本地基准：281.75ms → 0.183ms，**1543.4×**，20/20 命中。

### 3.2 上下文并行（已部署）

`get_chat_context` 从 `asyncio.gather` 之后挪进并行组，与情绪/记忆/RAG 同时起跑；摘要未命中时省掉情绪 1,085ms 的纯叠加，命中时准备阶段基本只剩情绪耗时。

### 3.3 Redis（已部署）

- 生产 `redis 7.2.15-5.oc9` active，`redis-cli ping` → PONG。
- `.env`：`REDIS_HOST=127.0.0.1`、`REDIS_PORT=6379`、`REDIS_DB=0`、`REDIS_ENABLED=true`（备份 `.env.bak-20261211-redis`）。
- 应用进程 `/proc/<pid>/environ` 已加载新键；venv 读写探针 `backend=redis`、set/get 命中，清理后 `dbsize=0`。
- LLM 缓存从“每 worker 一份进程内 LRU”变为跨 worker 共享；下一次 cacheable 调用会打印 `LLM缓存已启用，backend=redis`。

### 3.4 端到端边界

当前 p50 8.98s；100× = 89.8ms；单次云 LLM 往返 1.8–3.5s，是 89.8ms 的 20–39 倍。**正常个性化回复不可能 100×**；100× 只存在于“相同 prompt 命中缓存”的路径。端到端可达目标仍是 **5–6s**，需部署后 50 轮真实样本确认。

---

## 4. 主动线：19 天零发送的根因与修复

- 根因不是 LLM 不想发，是 **4 worker 状态分裂**：聊天 worker 已把 `unanswered_streak` 清零并落盘，scheduler worker 仍持旧内存 4，`unanswered_limit` 连续跳过 13 次。
- 修复：`ASEHub.on_chat` 立即 `save_engine_state`；`refresh_interaction_from_disk` 回灌 `unanswered_streak` / `replied_since_proactive` / `last_delivery_time` / `last_sent_time`；scheduler 在 `account_pacing_state` 前 `force=True` 刷新。
- 夜间收敛：`PROACTIVE_TICK_WINDOW=09:00-22:00`，22:00–09:00 不再每 5 分钟烧决策 LLM；默认空值零行为变更。
- 核验：重启后 **09:31:01** 首个 per-user tick 正常（8 个目标），无 `unanswered_limit`；用户 2 的 ASE 状态 `unanswered_streak=0`、`replied_since_proactive=true`。LLM 仍会因“刚聊过/早上太早”返回 should=False，这是语义判断，不是旧状态锁死；最终投递需看下一次 should=True。

---

## 5. 搜索与供应商

- **搜索**：`tools/builtin/search_tool.py` 新增 Bing RSS 第一后端（`https://www.bing.com/search?q=…&format=rss`，跟随 `cn.bing.com` 重定向），免 Key；生产实测“昆明 天气”返回 3 条真实结果；失败降级 Bing HTML → DuckDuckGo。DeepSeek 是 LLM 不是搜索 API，未采用。
- **nex**：生产 20 天 118 次调用仅 13 成功（11%），402 欠费 109 次；三处真源同步移出——`config/llm_providers.json`、`config/system.yaml::llm.fallback_chain`、`llm_provider/multi_provider_gateway.py::DEFAULT_FALLBACK_CHAIN`。生产加载 `.env` 后实测 active 链 `['agnes','zhipu','xunfei','baidu']`，无 nex。

---

## 6. 部署与核验

| 项 | 结果 |
|----|------|
| 代码提交 | `5329083`（减半）、`d6e280f`（nex 三源）、`4324c79`（CI needs） |
| 生产 HEAD | `d6e280f`（代码 + nex；CI 文件未拉取，不影响运行时） |
| health / ready | 200 / 200 |
| 服务 | active；重启后 0 ERROR / 0 Traceback |
| 微信 | 多 owner 登录成功、消息轮询正常（证明删脚本后自动恢复未断） |
| 主动线 | 09:31:01 tick 恢复；无 `unanswered_limit` |
| 前端 | vitest **291 passed / 42 文件**（减半前实测，前端未动） |
| 静态检查 | ruff 全仓 **0**；生产包 `compileall` 通过 |
| 端点 | openapi `190 路径 / 229 操作`（较 v1.76 文档多 2/2，待对账） |

---

## 7. 还没做的

- 主动线“下一次 should=True 的真实投递”需继续看日志；本次只证明不再被旧状态锁死、tick 已恢复。
- 重复兜底/安全模板（`你好呀`、热线模板、`问几遍了`）未修；RAG `indexed=False` 探针口径未改；`config/system.yaml` 的 `env: dev` / `debug: true` 仍是安全项。
- Python 全量 pytest 已随 tests 归档，当前仓库不可用；要回归需先恢复 tag。
- openapi 2 路径/2 操作差异待端点对账。

---

## 8. 回滚

```bash
# 代码减半
git checkout archive-tests-scripts-20261211 -- tests scripts

# 摘要缓存
# ConversationSummarizer(cache_db_path=None)

# 并行历史
git revert a13f358

# Redis
# .env 改 REDIS_ENABLED=false 后重启

# 主动线窗口
# 删除 PROACTIVE_TICK_WINDOW 即回旧行为
```
