# 2026-12-11 性能改造报告

> 结论先说：**“整体性能提升 100 倍”不成立**，因为单轮回复的下限是一次 LLM 网络往返（1.8–3.5s），不是本地计算。  
> 但**缓存命中路径已经实测 >100 倍**：跨 worker 摘要共享缓存冷启动 281.75ms、热命中 0.183ms（**1543×**，见 §2.4）。端到端本轮做两条真实减串行改造：摘要跨 worker 共享 + 对话历史并入并行组；模拟 4 worker / 20 轮，摘要 LLM 调用 **20 → 5 次（-75%）**，摘要路径 **5.02s → 1.38s（-72.5%）**，端到端预计再重叠 1s 左右。

---

## 1. 基线：延迟花在哪

### 1.1 端到端 p50

| 日期 | p50 | 主因 |
|------|----:|------|
| 2026-11-21 | 12.84s | agnes 偶发慢 + 摘要每次重算 |
| 2026-12-05 | 9.69s | |
| 2026-12-08 | 24.15s | agnes 域名 SNI 阻断，每轮白等 10s connect timeout |
| 2026-12-09 | 30.92s | 同上 |
| 2026-12-10 全天 | 18.49s | 白天旧链路，22:00 部署 |
| 2026-12-10 22:00 后 | **8.98s** | 域名迁移 + connect 3s 后 |

### 1.2 单轮拆解（22:24:23 → 22:24:32）

| 步骤 | 耗时 | 是否可省 |
|------|-----:|----------|
| 情绪/前置 LLM | 1,085ms | 可与主链合并/规则化 |
| **摘要 LLM** | **3,861ms** | **可缓存复用（本轮改造）** |
| read_delay（拟人化） | 1,000ms | 产品设计，保留 |
| 主链 LLM | ~1,000ms+ | 物理下限 |
| 其他装配/网络 | ~2,000ms | 可并行化/压缩 |

摘要不是“偶尔发生”：22:00 后 7 轮全部打 `Conversation summary generated (70 messages)`，因为生产历史窗口固定 90 条，每轮新增 2 条、最老 2 条滑出，旧指纹“窗口起点→last_key”整段变化，每轮都判缓存失效。

---

## 2. 本轮改造

### 2.1 改动

| 文件 | 改动 |
|------|------|
| `shisi/memory/legacy/conversation_summarizer.py` | ① 新增 SQLite 共享缓存 `conversation_summary_cache`；② 指纹改为“覆盖段整段哈希 + 尾部 20 条兜底”；③ 空会话键不落共享层；④ 30 天 TTL 清理 |
| `shisi/memory/legacy/memory_pipeline.py` | 把 `StructuredMemory.db_path` 传给摘要器，4 个 worker 共用同一缓存库 |
| `orchestrator/optimized_orchestrator.py` | `get_chat_context` 从 `asyncio.gather` **之后**的串行调用，挪进并行组：历史读取/摘要生成与情绪、记忆、RAG 同时起跑 |
| `tests/test_summary_shared_cache_20261211.py` | 新增 7 例：跨 worker 复用、滑动窗口、分区、清缓存、空会话隔离、无 DB 回退 |
| `tests/test_prepare_context_parallel_chat_20261211.py` | 新增 1 例：用两个线程事件互证 `chat` 与 `emotion` 确实同时起跑（退回串行即失败） |
| `scripts/bench_summary_cache_20261211.py` | 可复跑基准：冷启动 vs 跨 worker 热命中 |

### 2.2 为什么是这两处

1. **跨 worker 共享**：生产 4 worker 各自持内存缓存，会话轮询到不同 worker 必然 miss；落 SQLite 后，任一 worker 算过一次，其他 worker 直接复用。
2. **滑动窗口指纹**：旧实现把“窗口起点 → last_key”整段做哈希；固定 90 条窗口每轮滑出 2 条，整段必变。新实现：
   - 覆盖段起点仍在窗口内 → 整段哈希校验，任何编辑都能发现；
   - 起点已滑出窗口 → 只校验 last_key 前 20 条，窗口滑动不再导致重算。
3. **隔离**：`session_id` 为空时不落共享层，避免不同用户互相复用摘要；TTL 30 天防表无界增长；DB 锁竞争 0.5s 超时，失败降级为进程内缓存，不影响回复。

### 2.3 基准（模拟 4 worker，20 轮，每轮窗口右移 2 条）

```
legacy: calls=20 wall=5.02s
new   : calls=5  wall=1.38s
call reduction: 75.0%  wall reduction: 72.5%
```

按生产摘要单次 3.9s 折算：

- 20 轮：78s → 19.5s，**省 58.5s**；
- 平均每轮摘要成本：3.9s → 0.98s，**省约 2.9s/轮**；
- 生产 p50 8.98s → **预计 6.0–6.5s**（-28%~-33%），需部署后实测确认。

> 这是“减少一次串行 LLM”的收益，不是把 8.98s 变成 0.09s。

### 2.4 实测：缓存命中路径 1543 倍

```
python scripts/bench_summary_cache_20261211.py
cold_summary_ms=281.75      # 冷启动，真实走一次 0.25s 的假 LLM
warm_shared_cache_ms=0.183  # 新实例（另一 worker）命中 SQLite 共享缓存
speedup_x=1543.4
hits=20/20
```

生产摘要单次 3.9s（日志实测 3,861ms），按同一命中路径折算：

- 冷启动 3,900ms → 热命中 **约 2.5ms（含 SQLite 读）**，约 **1,500×**；
- **生产 venv 实测（2026-12-11，`.venv-cpu/bin/python`，/tmp 独立库）**：冷 257.129ms、热命中均值 **0.1702ms**、**1510.3×**、20 轮中 15 轮命中、摘要 LLM 仅 5 次；
- 这是“相同历史段”的缓存命中路径，真实个性化聊天不会每轮都命中，所以不能把这个倍数写成端到端指标。

### 2.5 并行重叠的额外收益

`_prepare_context` 旧顺序：情绪 1,085ms → 摘要 3,861ms（串行）→ 主链。  
新顺序：情绪与摘要同组 `asyncio.gather`，两者取 max 而不是相加。

- 摘要未命中：省掉情绪那 1,085ms 的纯叠加；
- 摘要命中：历史/摘要分支 <5ms，准备阶段基本只剩情绪 1,085ms；
- 两者叠加，端到端 p50 从 8.98s 预计到 **5.0–6.0s**（-33%~-44%），仍需部署后 50 轮样本确认。

---

## 3. 为什么“100 倍”不成立

### 3.1 数学

- 当前 p50 8.98s；
- 100 倍 = **89.8ms**；
- 单次 LLM 往返 1.8–3.5s，是 89.8ms 的 **20–39 倍**；
- 还没算网络 RTT、prompt 组装、微信 API 投递。

即使把摘要、情绪、工具全部砍掉，主链仍需一次 LLM 往返。**89.8ms 低于物理下限一个数量级**。

### 3.2 什么场景可以 >100 倍

| 场景 | 是否可 >100 倍 | 说明 |
|------|----------------|------|
| 完全相同请求的缓存命中 | **是（已实测 1543×）** | 摘要共享缓存 281.75ms → 0.183ms；但个性化聊天几乎不重复 |
| 固定问候/模板 | 是 | 预生成，但用户会感到机械 |
| 流式首 token | 感知上接近 | 首 token 可能 300–800ms，不是端到端 89ms |
| 正常个性化回复 | 否 | 至少一次 LLM 往返 |

### 3.3 可达目标

| 目标 | 现状 | 可达 | 手段 |
|------|-----:|-----:|------|
| 单轮 p50 | 8.98s | **5–6s** | 摘要缓存（本轮）、并行化、去掉 nex 空跳 |
| 摘要 LLM 次数 | 每轮 1 次 | **每 4 轮 1 次** | 本轮共享缓存 + 滑动指纹 |
| 缓存命中路径 | — | **0.183ms（已实测 1543×）** | SQLite 共享缓存 |
| 供应商失败切换 | 10s 白等 | **<1s** | 已修域名/超时；再移除 nex |
| 工具调用成功率 | 搜索长期失败 | **>95%** | 换搜索 API |

---

## 4. 下一批可选优化（按收益/风险排序）

| 优先级 | 改动 | 预计收益 | 风险 |
|--------|------|----------|------|
| ✅ 已完成 | 摘要跨 worker 共享缓存 | p50 -2.5~3s | 低（全量门禁通过） |
| ✅ 已完成 | `get_chat_context` 并入 `asyncio.gather` | 首次摘要与情绪/记忆重叠约 1s | 中（已加并发测试） |
| P1 | nex `enabled=false` | 失败切换少一跳 0.3–1s | 低（可回滚） |
| P1 | 摘要首次 miss 异步化 | 首次摘要不再阻塞 3.9s | 中（首次上下文质量下降） |
| P2 | Redis 上线 | 跨 worker 缓存/限流 | 中（运维） |
| P2 | prompt 历史 20→12 条 | 预填充 -10~15% | 中（可能丢上下文） |
| P3 | 情绪/工具闸规则化，减少一次 LLM | 0.5–1s | 高（影响人设） |

---

## 5. 验证与回滚

### 验证

```powershell
& "C:\Program Files\Python312\python.exe" -m ruff check shisi/memory/legacy/conversation_summarizer.py shisi/memory/legacy/memory_pipeline.py tests/test_summary_shared_cache_20261211.py
& "C:\Program Files\Python312\python.exe" -m pytest tests/test_summary_shared_cache_20261211.py tests/test_attribution_context_contract.py tests/test_memory.py tests/test_reply_quality_overhaul.py -q -p no:cacheprovider
```

生产观察：

```bash
grep -c "Conversation summary generated" data/app.log   # 部署后同小时对比
grep "llm_done" data/app.log | tail -50                  # p50 是否到 6s 左右
sqlite3 data/sqlite.db "select count(*) from conversation_summary_cache;"
```

本轮门禁实测（2026-12-11 02:04）：

- 后端四分块 **1322 + 1385 + 1277 + 1418 = 5402 passed + 2 skipped / 收集 5404 / 0 失败**（338 文件，分块并集与 `--collect-only` 精确吻合；比上一轮 5401/5403 多的 1 例即本批并发回归测试）；
- 前端 vitest **291 passed / 42 文件**；`tsc --noEmit` 0；ruff 全仓 0；
- 定向 139 例全绿（流式/上下文/归属/历史隔离）+ 本批并发 1 例 + 摘要共享缓存 7 例；
- 工作树含并行窗口在制品（支付 6 件），未提交、未混入本批。

**部署状态**：代码 `a6650db5`（摘要共享缓存）+ `a13f358`（对话历史并行）均已推送；服务器 `git pull --ff-only` + `bash deploy/remote_deploy.sh` 完成；核验 `/api/health` `/api/ready` 200、HEAD `a13f3582`、服务 active、重启后 `0 ERROR`、生产 venv 本批 8 例全绿；`conversation_summary_cache` 在首轮聊天构造摘要器时创建（部署后暂无流量，待首条消息后核验）。生产 p50 需运行 1–2 小时后用上述命令复测。

### 回滚

- 代码回滚：`git revert` 本批提交；
- 功能回滚：`ConversationSummarizer(cache_db_path=None)` 即回到纯进程内缓存（一行）；
- 数据清理：`DELETE FROM conversation_summary_cache;`（纯派生物，可随时重建）。

---

## 6. 诚实的边界

1. 本轮只改了摘要路径与上下文准备顺序，**没有**改主链模型、prompt、微信投递。
2. p50 5–6s 是**预计**，不是已上线实测；需部署后取 50 轮样本。
3. “100 倍”只能用于缓存命中/固定模板场景，不能用于个性化聊天。
4. 真正影响体验的不只是延迟：主动消息归零、搜索不可用、兜底句重复，见诊断报告。
