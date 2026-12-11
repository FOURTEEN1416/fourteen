# 2026-12-11 生产诊断与改造报告

> 项目：unique-you / ai-girlfriend（唯一的你·十四）
> 取证时间：2026-12-11 00:05（UTC+8）
> 生产：`/opt/ai-girlfriend`，4 worker，运行 189 天
> 取证样本：`data/app.log` 51,752 行（2026-11-21 06:40:57 → 2026-12-11 00:05:06）；`data/sqlite.db` 5,332 条聊天；`data/agent_plane.db` 5,377 条事件；`data/runtime_plane.db`

---

## 0. 结论摘要

| # | 结论 | 证据 | 状态 |
|---|------|------|------|
| 1 | 12-10 部署已修复最大延迟源 | agnes 域名迁 `api.agnes-ai.cn` + connect 10s→3s 后，单轮 p50 从 12-08 的 24.15s、12-09 的 30.92s 降到 **8.98s**（22:00 后样本） | 已上线 |
| 2 | **主动消息自 11-22 09:15 后归零** | `chat_history` 中 `channel=proactive` 最后一条 2026-11-22 09:15:55；之后 19 天 0 条。同期 `proactive_skip` 1,208 次：`never_logged_in` 161、`token_window_dead` 107、`quiet_hours` 100、`unanswered_limit` 13、`cooldown_after_reply` 12 | **P0，待修** |
| 3 | 摘要每轮重算的真根因是**窗口滑动 + 整段指纹**，不是 `refresh_every` | 生产 90 条历史窗每轮新增 2 条、最老 2 条滑出；旧指纹覆盖“窗口起点→last_key”，窗口一滑整段就变。22:00 后 7/7 轮都打 `Conversation summary generated (70 messages)` | **已修并部署（a13f358）** |
| 4 | “代码砍半”不可行 | 生产 Python 105,091 物理行 / 83,785 代码行；零入边模块仅 48 个 / 8,077 行（7.7%）。砍半需删 52,545 行，即使删光全部零入边仍剩 92.3% | 需改目标 |
| 5 | “性能提升 100 倍”不可行 | 单次 LLM 往返 1.8–3.5s；8.98s → 0.09s 比单次网络往返低一个数量级。可做的是 2–4 倍 + 缓存命中路径 >100 倍 | 需改目标 |
| 6 | RAG `indexed=False` 是**健康探针误报** | `character_knowledge_service.get_stats()` 只查进程内 `_retrievers`（懒加载）；磁盘 `data/knowledge` 有 60 个索引 / 7.1MB，`ensure_index` 在首次检索时加载。27 次告警集中在启动期 | 改探针口径 |
| 7 | nex 仍在链中且欠费 | 20 天 118 次调用 / 13 次成功（11%）；HTTP 402 共 109 次（`api.mosi.cn`）；agnes 429 后回退到 nex 会再吃一次 402 | P1 |
| 8 | Redis 未部署，缓存回落内存 | `2026-12-11 00:05:00 [cache.redis] ERROR: Redis连接失败: Error 111`；不影响正确性，但多 worker 缓存不共享 | P2 |
| 9 | 搜索工具长期不可用 | 20 天 `search` 工具仅 9 次调用；DuckDuckGo/Bing 多起 WARNING 返回 None | P1 |
| 10 | 聊天质量三类硬伤 | `你好呀` 14 次；心理热线模板 5 次；`问几遍了，记性借我用用？` 6 次；`<tool_wait>` 泄漏 3 次（已在 `da5af2b` 修复，历史行仍在库） | 部分已修 |

---

## 1. 取证范围与方法

1. **生产日志**：`scp` 拉取 `data/app.log`，按天统计 ERROR/WARNING、供应商调用、HTTP 状态码、`[wx][step=llm_done]` 耗时、摘要事件。
2. **聊天记录**：`sqlite3` 只读查询 `chat_history`，统计角色分布、字数、重复回复、会话集中度、主动/被动通道。
3. **事件账本**：`agent_plane.db.event_ledger` 统计 `user_message` / `assistant_reply` / `proactive_skip` / `proactive_send` / `tool_call`。
4. **代码核对**：`git ls-files` + AST/正则 import 图，统计零入边模块；对可疑模块做二次引用扫描（含 `__init__.py` 延迟导入、字符串引用、测试消费者）。
5. **修复验证**：本机 Python 3.12 + pytest 定向用例 + 模拟 4 worker 的摘要基准；全量回归门禁单独执行。

> 口径说明：生产 `/opt/ai-girlfriend` 的 Python 文件数与仓库 tracked 数不同（sparse-checkout 不部署部分脚本/文档）。下文分别标注“仓库”与“生产”。

---

## 2. 日志诊断

### 2.1 日志级别趋势

| 日期 | ERROR | WARNING | INFO | 说明 |
|------|------:|--------:|-----:|------|
| 2026-12-02 | 2 | 38 | 521 | |
| 2026-12-03 | 0 | 18 | 393 | |
| 2026-12-04 | 8 | 101 | 976 | |
| 2026-12-05 | 16 | 166 | 1,853 | |
| 2026-12-06 | 0 | 24 | 434 | |
| 2026-12-07 | 5 | 606 | 1,019 | agnes 大量失败 + 1 条 `needs_reauth` |
| 2026-12-08 | 0 | 1,038 | 976 | agnes SNI 阻断高峰 |
| 2026-12-09 | 0 | 82 | 564 | |
| 2026-12-10 | 2 | 275 | 2,071 | 22:00 部署后回落 |
| 2026-12-11 | 1 | 0 | 27 | 仅 Redis 连接失败 |

20 天合计：ERROR 219、WARNING 2,705、INFO 48,379。11-21 的 159 ERROR 主要是微信 `-14` 死会话风暴（连续 333→352 次，79 次 relogin 失败），11-22 后降到个位数，属历史问题。

### 2.2 供应商调用（20 天）

| 供应商 | 调用 | 成功 | 失败 | 成功率 | p50 | p90 | 备注 |
|--------|-----:|-----:|-----:|-------:|----:|----:|------|
| agnes | 1,226 | 727 | 499 | 59.3% | 2,649ms | 10,010ms | 12-10 前域名被 SNI 阻断；现走 `api.agnes-ai.cn` |
| zhipu | 378 | 377 | 1 | 99.7% | 3,503ms | — | `glm-4.5-flash`，稳定兜底 |
| nex | 118 | 13 | 105 | 11.0% | 309ms | — | 402 `insufficient_credits` + 429 并发 |
| xunfei | 1 | 0 | 1 | 0% | — | — | 基本未用 |
| baidu | 1 | 0 | 1 | 0% | — | — | 基本未用 |

HTTP 状态：402 = 109（全部 `api.mosi.cn`）、429 = 97（`apihub.agnes-ai.com` 93 + `api.mosi.cn` 4）。宽限降级 `quality_degraded` 132 次。

**判断**：12-10 之前，agnes 每轮先白等 10s 连接超时再降级 zhipu，是 24–31s 延迟的主因；迁移后已消失。nex 是纯负资产（0 成功、402 欠费），应从链中移除或置 `enabled=false`。

### 2.3 端到端耗时（`[wx][step=llm_done] elapsed`）

| 日期 | p50 | 说明 |
|------|----:|------|
| 2026-11-21 | 12.84s | agnes 偶发慢 |
| 2026-12-05 | 9.69s | |
| 2026-12-08 | 24.15s | SNI 阻断 + 10s connect timeout |
| 2026-12-09 | 30.92s | 同上 |
| 2026-12-10 全天 | 18.49s | 白天仍走旧链路，22:00 部署 |
| 2026-12-10 22:00 后 | **8.98s** | 7 轮样本，avg 11.48s，max 23.57s（一次异常） |

### 2.4 单轮串行链实证（22:24:23 → 22:24:32）

```
22:24:24 agnes 1085ms            ← 情绪/前置跳
22:24:28 agnes 3861ms            ← 摘要 LLM（70 messages → 171 chars）
22:24:28 [prompt] total=8016 character=1188 rag=480 memory=1583 summary=171 world=51 hist_msgs=20
22:24:29 [humanize][step=read_delay] delay_ms=1000
22:24:31 agnes（主链）
22:24:32 llm_done elapsed=8.98s llm_time=8.746
```

`_prepare_context` 的 persona/emotion/memory/rag/topic_state 已用 `asyncio.gather` 并行，但 `get_chat_context` 原先在 gather **之后**串行执行，且内部同步调摘要 LLM。摘要是 8.98s 中最大的一块（约 3.9s），且 7/7 轮都发生。**本批已改**：`get_chat_context` 并入同一并行组，并用 `test_prepare_context_parallel_chat_20261211.py` 钉住“两条分支必须同时起跑”。

---

## 3. 聊天记录诊断

### 3.1 基本盘

| 指标 | 数值 |
|------|------|
| 总行数 | 5,332 |
| user / assistant | 2,496 / 2,836 |
| assistant 平均长度 | 57.1 字 |
| 通道 | 空 4,990 / proactive 223 / wechat 112 / proactive_voice 4 / reminder 3 |
| 会话集中度 | Top1 2,735 行（51.3%）；Top4 合计约 80% |

Top 会话：
1. `2:o9cq80-_yMyfY247BTeFL5JvNgoI@im.wechat` — 2,735 行，最后活跃 2026-12-10 14:27
2. `22:o9cq80-YDHkhdL2W-p5BMiLbRo7g@im.wechat` — 719 行，最后 2026-11-17
3. `20:o9cq803ifyrSlNgBjc9BitQUU8ns@im.wechat` — 455 行，最后 2026-12-07
4. `4:o9cq805ifqDz9eaFN5YWuUFHF-10@im.wechat` — 371 行，最后 2026-11-11

### 3.2 重复回复（≥3 次，共 9 种 / 49 条）

| 次数 | 回复 | 问题 |
|----:|------|------|
| 14 | `你好呀` | 无信息量开场，主动/被动都在用 |
| 6 | `我理解你可能很生气，但暴力不是解决问题的办法。我们可以聊聊发生了什么吗？` | 安全模板，情境误触发 |
| 6 | `问几遍了，记性借我用用？` | 同一句吐槽反复出现 |
| 5 | `嗯？刚才没接上，再说一句？` | 失败兜底句被当正常回复 |
| 5 | `我注意到你可能正在经历一些困难……请考虑和专业人士聊聊好吗？` | 心理热线模板重复 |
| 4 | `哼，你终于想起我了？今天过得怎么样？` | 模板化开场 |
| 3 | `嗯。` | 过短、无推进 |
| 3 | `亲亲，今天过得怎么样？` | 模板化 |

**判断**：重复主要来自“兜底句/安全模板/固定开场”三条路径，不是模型随机复读。兜底句应只在真正失败时出现，且不应连续复用；安全模板需要意图分类，不应由关键词直接触发。

### 3.3 主动消息断崖

| 指标 | 数值 |
|------|------|
| 历史主动消息落库 | 223 条（proactive）+ 4 条语音 |
| 最后一条 | 2026-11-22 09:15:55 |
| 之后 19 天 | 0 条 |
| 同期 `proactive_skip` | 1,208 次（11-09 起） |
| 11-23 后跳过原因 | never_logged_in 161、token_window_dead 107、quiet_hours 100、unanswered_limit 13、cooldown_after_reply 12、token_window_dying 9、model_degraded 4、min_interval 2 |

用户并未消失：12-04 30 条、12-05 72 条、12-07 20 条、12-10 37 条用户消息。**“用户在聊，但 bot 不再主动”** 是产品级退化。

已排除：
- 不是全局开关关闭（无 `PROACTIVE_ENABLED` 覆盖，调度器仍在跑并写 skip）。
- 不是 LLM 全挂（zhipu 99.7% 成功）。
- 不是投递层 100% 失败（历史投递 accepted；skip 发生在决策/投递前）。

按活跃会话（`2:...`，307 条用户消息，最后活跃 12-10 14:27）拆分 11-23 后的 65 次跳过：

| 原因 | 次数 | 判断 |
|------|-----:|------|
| `quiet_hours` | 18 | 调度 tick 落在 23:00–07:00，属无效窗口 |
| `token_window_dead` | 14 | 用户超过 24h 未发言的日子，窗口确实死了 |
| `unanswered_limit` | 13 | **可疑：用户明明在回复，闸却没清零** |
| `cooldown_after_reply` | 10 | 回复后 15 分钟冷却，正常 |
| `token_window_dying` | 7 | 20–24h 临期，正常 |
| 决策 LLM `should=False` | 2 | 只有 2 次，不是主因 |
| `llm_wait_window` | 1 | 正常 |

**根因收敛**：

1. `unanswered_limit` 的 13 次集中在 23:04 与少数白天；`data/ase_states/afc52b3a...json`（用户 2）里 `unanswered_streak=0`、`replied_since_proactive=true`，说明**磁盘已清零、调度 worker 内存没刷新**。12-10 22:00 重启后 23:04 不再出现 `unanswered_limit`，反向印证“重启清掉陈旧内存值”。这是 4 worker 下 `on_chat`（聊天 worker）与 scheduler（调度 worker）各持一份 `_unanswered_streak` 的隔离缺陷。
2. `token_window_dead/dying` 的 21 次集中在用户 24h 未发言的日子；`data/wechat_sessions/2/slot0/context_tokens.json` 最后写入 12-10 22:26（用户最后一条消息前 1 分钟），说明窗口刷新链正常，死窗是真实平台约束，不是探针误报。
3. `quiet_hours` 18 次说明调度 tick 有相当比例落在深夜，属于**调度时段的浪费**，不是产品逻辑错误。
4. 决策 LLM 只拒绝了 2 次，“主动线被 LLM 判死”不成立。

**下一步（P0）**：① scheduler 在每次决策前从共享状态文件刷新 `unanswered_streak` / `replied_since_proactive`（或改为 SQLite 单真源），修跨 worker 陈旧值；② 把夜间 tick 移到 09:00–22:00 的活跃窗；③ 补 `proactive_decision` 账本（should、reason、owner、engine_key、window_state），让下一次断崖在 24h 内可见；④ 不建议先放宽 LLM 规则——它只占了 2/65。

### 3.4 工具调用

20 天 `tool_call` 188 次：`remember_facts` 61、`update_user_profile` 49、`forget_facts` 30、`query_profile` 25、`search` 9、`memory` 6、`set_reminder` 3、`query_reminders` 2、`weather` 2。工具使用集中在记忆/画像，搜索几乎不可用（9 次），说明“工具型陪伴”能力实际未跑起来。

---

## 4. 问题清单与优先级

| 优先级 | 问题 | 证据 | 根因 | 建议动作 | 状态 |
|--------|------|------|------|----------|------|
| P0 | 主动消息 19 天零发送 | 活跃会话 65 次跳过：quiet 18 / token_dead 14 / **unanswered 13（陈旧内存）** / cooldown 10 / dying 7 / LLM 仅 2 | 4 worker 各自持 `_unanswered_streak`，聊天 worker 清零、调度 worker 不刷新；夜间 tick 浪费；真实死窗 | scheduler 决策前刷新共享状态；夜间 tick 移至日间；补 decision 账本 | **已修 @ 5329083**：`on_chat` 立即落盘 + 闸位回灌 + `force=True` 刷新 + `PROACTIVE_TICK_WINDOW=09:00-22:00`；09:31 tick 恢复，无 `unanswered_limit` |
| P0 | 摘要每轮同步重算 | 22:00 后 7/7 轮，70 messages，3.9s/次 | 固定窗口滑动 + 整段前缀指纹；4 worker 内存缓存不共享；`get_chat_context` 串行在并行组之后 | 已改：共享 SQLite + 分段指纹 + 并入 `asyncio.gather`（见性能报告） | 已部署（a13f358） |
| P1 | nex 402 欠费仍在链中 | 118 调用 13 成功；402 109 次 | 未从 fallback_chain 移除 | 生产 `enabled=false` 或链中移除；保留一行回滚 | **已完成 @ d6e280f**：三处链序真源同步移出，生产 active 链无 nex |
| P1 | 搜索工具不可用 | DuckDuckGo/Bing 返回 None；20 天仅 9 次 | 免费搜索源失效/被限 | 换 Bing API / SerpAPI / 自建 SearXNG；加降级与告警 | **已完成 @ 5329083**：Bing RSS 第一后端免 Key，生产实测 3 条结果 |
| P1 | 重复兜底/安全模板 | `你好呀` 14、热线模板 5、`问几遍了` 6 | 兜底句未去重；安全模板关键词触发 | 兜底句按会话冷却 + 多样化；安全模板改意图分类 | 安全模板侧已修 @ **02204e0**（暴力模板 3 变体 + 输入侧不再硬拦）；兜底句冷却仍待修 |
| P1 | 安全模板误触发 | 5 条热线模板 | 关键词（暴力/困难）直接命中 | 加“是否真实危机”判定；模板只在高置信时用 | **已修 @ 02204e0**：输入侧暴力词改 `guide` 放行 + `# 安全边界` 提示注入；自伤/色情/出站暴力仍硬拦截；命中必打 `[safety][step=input] … matched=…` 日志 |
| P2 | Redis 未部署 | 00:05 ERROR 111 | 环境无 Redis | 装 Redis 或显式禁用并降日志级别 | **已完成**：redis 7.2.15 active、`.env` 已加载、llm cache `backend=redis` |
| P2 | RAG 健康探针误报 | 27 次 `indexed=False` | `get_stats` 只看内存 `_retrievers` | 探针改查磁盘索引文件 / 首次 ensure 后再报 | 待修 |
| P2 | `config/system.yaml` 仍是 dev/debug | `env: dev` / `debug: true` | 生产覆盖未落 | 用 env 覆盖或 prod 配置；关闭 debug | 安全项 |
| 已修 | `<tool_wait>` 作为正文泄漏 | 历史 id 4510/4520/4536 | 工具协议标签未剥 | `da5af2b` 已修 + `test_outbound_marker_strip.py` 钉死 | 已上线 |
| 历史 | 微信 -14 死会话风暴 | 11-21 连续 352 次 | 平台 token 失效 | 六态状态机 + 重新扫码引导 | 已修 |

---

## 5. 优化改造路线图

### 第一阶段（本周，P0）

1. **主动线状态跨 worker 刷新**：scheduler 每次决策前从共享状态文件重读 `unanswered_streak` / `replied_since_proactive`，修“聊天 worker 清零、调度 worker 仍按 4 拦截”；同时把 23:04 的夜间 tick 移到 09:00–22:00。
2. **主动线可观测**：新增 `proactive_decision` 事件（`should`、`reason`、`window_state`、`engine_key`、`owner`），不改发送行为；跑 24h 后确认是否还有第二层拦截。
3. **摘要共享缓存 + 并行化上线**：本次已实现，门禁通过后按 A 档部署；观察 `Conversation summary generated` 次数应从“每轮”降到“每 4 轮 1 次”，端到端 p50 预计 5–6s。
4. **nex 移出链**：生产配置 `enabled=false`（或从 `fallback_chain` 删除），保留 `NEX_*` 环境变量以便回滚。

### 第二阶段（两周，P1）

4. **搜索工具替换**：接一个稳定搜索 API；失败时明确告诉用户“搜索暂不可用”，不要静默返回空。
5. **兜底句治理**：按会话 30 分钟冷却 + 至少 3 种变体；连续失败时只发一次，不刷屏。
6. **安全模板治理**：把“暴力/困难/伤害”关键词触发改为“意图 + 上下文”双判；高风险才出模板，普通情绪先共情。（**2026-12-11 输入侧已落地** @ `02204e0`：暴力词 `guide` 放行 + 安全边界提示；自伤/色情/出站暴力仍拦截，见 `docs/reports/2026-12-11-safety-input-false-positive.md`）
7. **RAG 探针修正**：`get_stats` 增加磁盘索引检查，区分 `not_loaded` 与 `missing`。

### 第三阶段（一个月，P2）

8. **Redis 上线**：多 worker 共享缓存、限流、会话锁；没有 Redis 就明确 `CACHE_BACKEND=memory`，不再每轮 ERROR。
9. **代码减量**：按“死代码 → 重复 owner → 测试冗余”三步走，目标 10–15%（见代码普查报告），不追求 50%。
10. **性能目标**：单轮 p50 从 8.98s 降到 5–6s（摘要缓存 + 并行化）；缓存命中路径已实测 **0.183ms / 1543×**（见性能报告），不承诺端到端“100 倍”。

---

## 6. 验证方式

| 项 | 命令/观察点 | 通过标准 |
|----|-------------|----------|
| 摘要共享缓存 | `pytest tests/test_summary_shared_cache_20261211.py tests/test_attribution_context_contract.py` | **7 + 120 全绿** |
| 记忆回归 | `pytest tests/test_memory.py tests/test_reply_quality_overhaul.py` | **全绿（含在定向 127 例内）** |
| 全量门禁 | `python scripts/regression_gate.py` 四分块 | **5401 通过 + 2 跳过 / 收集 5403 / 0 失败**（1247+1614+1324+1216） |
| 生产摘要次数 | `grep "Conversation summary generated" data/app.log` | 从每轮 1 次降到 ≤1/4 轮 |
| 生产单轮耗时 | `grep "llm_done" data/app.log` | p50 ≤6s |
| 主动线 | `event_ledger` 新增 `proactive_decision` | 能按 owner 解释 should/reason |

---

## 7. 本次改动清单

| 文件 | 改动 | 目的 |
|------|------|------|
| `shisi/memory/legacy/conversation_summarizer.py` | 新增 SQLite 共享缓存；指纹改为“整段 + 尾部兜底”；空会话不落共享层 | 跨 worker 复用摘要，滑动窗口不再每轮重算 |
| `shisi/memory/legacy/memory_pipeline.py` | 把 `StructuredMemory.db_path` 传给摘要器 | 生产 4 worker 共用同一缓存库 |
| `tests/test_summary_shared_cache_20261211.py` | 新增 7 例 | 钉死跨 worker 复用、滑动窗口、分区、空会话隔离 |

未改动：未删除任何业务代码；未修改生产配置。**已提交 `a6650db5` 并推送；生产已 `git pull --ff-only` + `remote_deploy.sh` 部署，health/ready 200、重启后 0 ERROR**（见 `docs/reports/2026-12-11-performance-upgrade.md` 第 5 节与 LOG）。

### 全量门禁证据（2026-12-11 01:20）

| 块 | 用例 | 结果 | 耗时 |
|----|------|------|------|
| 1 | 84 文件 | 1247 passed + 2 skipped | 471.6s |
| 2 | 84 文件 | 1614 passed | 228s |
| 3 | 84 文件 | 1324 passed | 539.3s |
| 4 | 85 文件 | 1216 passed | 467.7s |
| 合计 | 337 文件 | **5401 passed + 2 skipped / 收集 5403 / 0 失败** | — |

前端：vitest **291 passed / 42 文件**；`tsc --noEmit` 0；ruff 全仓 0。工作树含并行窗口在制品（支付 6 件等），未提交、未计入本批；收集数 5403 = v1.76 基线 5346 + 本批 7 + 并行在制品/角色卡浮动 50，分块并集与 collect-only 精确吻合。
