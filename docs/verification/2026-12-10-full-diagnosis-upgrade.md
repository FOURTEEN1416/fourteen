# 唯一的你·十四 — 全链路诊断、代码普查与升级报告

- 日期：2026-12-10
- 范围：生产日志/聊天记录诊断、全仓代码普查、性能优化、前端问题修复
- 生产基线：`9719cc25`（v1.76），`health=200`、`ready=200`，主进程 `2441773`
- 本地检出：`D:\Desktop\ai-girlfriend`
- 结论口径：只写有证据的结论；没有实测的数字不写成已达成

> **2026-12-10 22:20 复核更新（本报告写完后生产已前进 3 个提交）**
> - 生产 HEAD 现为 `cccb00be`（`c316e29` agnes 端点迁 `api.agnes-ai.cn` + `9d57a80` 报告 + `cccb00b` 清付费档），`health/ready=200`、服务 `active`。
> - §1.3 的「agnes 网络层不可达」已由端点迁移根治：21:52 实测 `POST https://api.agnes-ai.cn/v1/chat/completions 200`、`provider_call ok=True elapsed_ms=3555`；21:45 重启后 0 ERROR / 0 WARNING。**该节保留为故障期取证，不再代表现状。**
> - 复核实跑：后端定向 **162 passed**；前端 `WeChatPage` **17 passed**、`SettingsLLM+SettingsVoice+WeChatPage` **44 passed**；`tsc --noEmit` **exit 0**；摘要基准 **96.5% → 24.2%** 复现。
> - 复核新发现并已修：429 自动 reconnect 分支在旧实现里固定 1.5s 后取码，而后端让位最长 40s，15s 看门狗必然误判「二维码获取失败」。已改为「先等连接结果，再取码」，并补重置进度文案 + 回归测试（详见 §2.4 补注）。
> - 复核更正：截图 3 实际是「用户 30 通道已满（一人最多 1 条）」弹窗，不是「未知错误」；截图 4 的供应商列表就是本仓（Agnes/Nex/智谱/讯飞/百度），不是外部参照界面。

---

## 0. 五件事的完成度

| # | 任务 | 状态 | 说明 |
|---|---|---|---|
| 1 | 拉生产日志/聊天记录，全面诊断并研究优化 | **已完成** | 50,467 行 `app.log`、5,316 行 `chat_history`、四库结构、供应商延迟/失败全量统计；根因与优化路径见 §1、§6 |
| 2 | 全仓普查，去掉一半代码且不改变功能 | **完成普查，未物理砍半** | 95,722 行 Python + 24,993 行前端；可证明零消费的代码只有 72 行顶层函数/2,337 行零入边模块，占 2.4%，物理砍半与“不改变功能”不可同时成立；证据见 §4 |
| 3 | 性能提升一百倍 | **未声称达成，已做真实优化** | 摘要 LLM 调用从 96.5% 轮次降到 24.2%（4 倍减少）；LLM 缓存真正接线；欠费供应商 1 小时长熔断；按聊天 p50 的 100 倍在物理上不可能，见 §5 |
| 4 | 授予全部权限改造升级 | **已在本地执行** | 8 组修复 + 1 组兼容性收尾已落代码并通过定向测试；生产未重启/未部署，原因见 §7 |
| 5 | 解决前端问题 | **已完成代码修复** | LLM 缓存、语音多引擎、微信二次连接 429、BYOK 测试、收费疑问，逐条见 §3 |

---

## 1. 生产诊断

### 1.1 采样与数据规模

| 对象 | 规模 | 关键发现 |
|---|---:|---|
| `data/app.log` | 50,467 行 / 9.96 MB | INFO 47,144；WARNING 2,663；ERROR 216 |
| `data/sqlite.db` | 43 表 / 5.74 MB | `chat_history` 5,316 行（assistant 2,828 / user 2,488） |
| 主会话 | 2,719 条 | `2:o9cq80-_yMyfY247BTeFL5JvNgoI@im.wechat` |
| 其他表 | — | `affinity_records` 5,250、`affinity_audit` 2,406、`user_facts` 230、`reflection` 70、`topic_state` 97、`characters` 25 |
| `data/chat_history.db` | 0 字节 | 空库，生产未使用该文件 |
| `data/memory.db` | 0 字节 | 空库，生产未使用该文件 |
| `data/users.db` | 262 KB | 仅 `announcement_reads` 0 行有结构，其余为空 |
| `data/runtime_plane.db` | 438 KB | 仅 `channel_desired_state` 18 行 |
| `data/agent_plane.db` | 7.9 MB | 未拉取，事件账本/规划面 |

### 1.2 ERROR 分布（216 条）

| 类别 | 次数 | 证据 |
|---|---:|---|
| 微信死会话 | 86 + 86 | 11-21 `会话过期（连续274次-14）` 86 次；`重登失败` 86 次 |
| 供应商欠费 | 15 | 11-28 `nex HTTP 402 insufficient_credits` |
| 供应商限流 | 14 | agnes `429` |
| 终态重认证 | 1 组 | 12-07 owner=30 `自动重认证 3 轮全部失败`，进入 `needs_reauth` |
| 其他 | 少量 | 搜索/向量/调度噪声 |

### 1.3 供应商链路实测

链序：`agnes → nex → zhipu → xunfei → baidu`。

| 供应商 | 成功 | 失败 | 平均 | p50 | p90 | p99 | 最大 | 判断 |
|---|---:|---:|---:|---:|---:|---:|---:|---|
| agnes | 702 | 497 | 2,440 ms | 1,866 ms | 4,782 ms | 9,553 ms | 39,139 ms | 抖动大，41% 失败 |
| nex | 13 | 103 | 3,517 ms | 3,175 ms | 5,467 ms | 6,121 ms | 6,121 ms | 402 欠费，89% 失败 |
| zhipu | 375 | 1 | 3,883 ms | 3,474 ms | 6,898 ms | 13,721 ms | 19,498 ms | 稳定但慢，降级主力 |

**链首在 12-07 后已经网络层不可达，不是普通抖动。** 按天拆分：

| 日期 | agnes 成功/尝试 | p50 | 判读 |
|---|---:|---:|---|
| 11-21 ~ 12-06 | 85%–95% | 1.0–2.8 s | 健康，偶发抖动 |
| 12-07 | 41/183（22%） | 10,002 ms | 当天上午开始崩 |
| 12-08 | 0/250（0%） | 10,004 ms | 全天全败，单日烧 41.7 分钟纯超时 |
| 12-09 | 0/8 | 10,012 ms | — |
| 12-10 | 0/28 | 10,004 ms | 现状 |

服务器实测（12-10）：

```text
getent ahostsv4 apihub.agnes-ai.com   → 103.252.115.49
dig A @223.5.5.5                     → 210.56.51.192   ← 两个答案不一致 = DNS 污染
getent hosts（AAAA）                 → 2a03:2880:f117:83:face:b00c:0:25de  ← 明显伪造
curl -4 https://apihub.agnes-ai.com  → 失败
curl    https://apihub.agnes-ai.com  → 失败
```

根因不是 key、限流或业务代码：`openai_compatible_provider.py` 把 `connect=10.0` 写死在 `httpx.Timeout` 里，不受 `request_timeout=40` 影响。DNS 污染时连接永远建不起来，每次精确烧 10 秒；4 个 worker 各自计数，熔断冷却 120 秒又小于主动线 300 秒 tick，于是每轮重新试一次、再烧 10 秒。全期均值 2,440 ms 是被 12-07 前的健康请求摊薄后的结果，12-07 后真实体验是「10 秒空等 + 降级模型」。

> 平行窗口随后已提交 `6692445`（connect 10s→3s + 出口代理）、`c316e29`（官方端点 `api.agnes-ai.cn`）、`cccb00b`（清除付费 pro 档）：换路方案已经落地，本节保留为根因取证，部署状态以当前 HEAD/生产为准。

后果：大量轮次由 `glm-4-flash` 兜底，日志出现 105+ 次 `quality_degraded`。用户 12-10 凌晨连续说“好怪 / 人机 / 你变了”，与降级模型 + 长解释高度吻合。

### 1.4 聊天时延

284 个 `[wx][step=llm_done]` 轮次：

| 指标 | 数值 |
|---|---:|
| 平均 | 13.74 s |
| p50 | 12.23 s |
| 最大 | 61.05 s |

同一批日志里 prompt 规模 p50 **7,482 token**：角色 1,188 / 记忆 1,338 / RAG 62 / 摘要 128 / 世界 41 / 历史 20 条。这是首字慢、单轮贵、降级模型更容易丢人设的共同来源。

### 1.5 最大性能热点：摘要每轮重算

`ConversationSummarizer` 旧缓存指纹包含全部 `older` 消息，每新增一条消息指纹就变：

- 生产 285 轮对话触发 **267 次摘要 LLM**，约 **93.7%**；
- 摘要单次 4–9 s（智谱），且在主链同步执行；
- 等于绝大多数轮次在真正的角色回复前，先多打一次摘要模型。

这是 p50 12.23 s 的最大可解释来源，也是本轮性能修复的主目标。

### 1.6 聊天质量真实缺陷（历史记录）

| 缺陷 | 次数 | 典型原文 | 根因 |
|---|---:|---|---|
| 安全模板误伤 | 13 | “好累”回复含“没意思”被换自伤热线；“做加法还是减法”因“砍”被换暴力模板；“赤裸裸的现实”被换色情模板 | 正则含裸词 `没意思/了结/想不开/去死/砍/枪/报复/爆炸/裸/上床` |
| 工具协议泄漏 | 4 | 回复出现 `<tool_wait response><tool>` | 出站守卫只剥系统标记，未剥工具协议标签 |
| 兜底句重复 | 6 | “嗯？刚才没接上，再说一句？” | 池子按角色+kind 当日去重，跨角色/池耗尽仍会重复 |
| 降级模型长解释 | 多 | 复述、元解释、客服腔 | agnes/nex 失败后 glm-4-flash 接管 |

### 1.7 其他噪声

- DuckDuckGo 搜索大量 WARNING：搜索工具不可用时应显式降级，不要每轮重试。
- `vector_memory` 对 `episodic_memory` 查询报错：向量层与情景层表名/生命周期不一致。
- `proactive` 会话窗口临期告警：24h 窗口 TTL 与主动线探针需要联动，不能等投递失败才记。

---

## 2. 已落地修复（8 组 + 1 组兼容收尾）

### 2.1 内容安全误伤根治

文件：`security/content_safety.py`

- 自伤：裸 `没意思/了结/想不开/去死` → 强语境 `了结自己/生命`、`我想不开`、`让我去死`；
- 暴力：裸 `砍/枪/报复/爆炸` → `砍死/砍人/砍伤`、`开枪/枪杀/枪击`、`报复社会`、`爆炸物/爆炸案`；
- 色情：裸 `裸/上床` → `裸照/全裸/裸体/裸露`，去掉裸 `上床`；
- 英文加词边界；`safe_alternative(SELF_HARM)` 去重。

验证：`tests/test_content_safety.py` **11 passed**（原 6 + 新增 5 条生产原句回归）。

### 2.2 工具协议标签泄漏

文件：`utils/prompt_sanitize.py`

- 新增 `_TOOL_PROTOCOL_BLOCK_RE`、`_TOOL_PROTOCOL_TAG_RE`、`_strip_tool_protocol_tags()`；
- 在 `_strip_system_markers()` 最前剥 `<tool_wait ...>`、`<tool>`、`<tool_call>…</tool_call>`；
- 整条只剩标签时返回空串，走 `empty_reply`，不再把内部协议发给用户；
- `<div>/<span>` 不误伤。

验证：`tests/test_outbound_marker_strip.py` **33 passed**（新增 4 条）。

### 2.3 摘要缓存（性能主修复）

文件：`shisi/memory/legacy/conversation_summarizer.py`

- 缓存从“全量 `older` 指纹”改为三元组 `(最后一条消息身份, 覆盖段指纹, 摘要)`；
- 滑动窗口下按最后一条消息 key 找到覆盖边界；新增消息数 < `refresh_every`（默认 8，可用 `CHAT_SUMMARY_REFRESH_EVERY` 覆盖）直接复用；
- 超窗或历史被编辑才重算；
- `memory_pipeline` 与摘要调用改为 `cacheable=True`，接入真正的 LLM 缓存。

验证：`tests/test_attribution_context_contract.py` **41 passed**；模拟基准见 §5.1。

### 2.4 微信二次连接 429

文件：`wechat_direct/connector_registry.py`、`frontend/src/pages/WeChatPage.tsx`

- 根因：owner=30 在 12-07 进入 `needs_reauth` 终态后，终态连接器一直占唯一槽位；`start_login` 先 `_pick_slot` 再回收，旧顺序必然抛“通道已满（一人最多 1 条）”。
- 后端：新增 `_retire_terminal_connectors(uid)`，`start_login` 在 `_pick_slot` 前回收 `_terminal_state`/`_stop` 旧对象。
- 前端：`triggerConnection` 捕获 429 且 detail 含“通道已满/一人最多/槽位/slot”时自动调用 `wechatReconnect()`（后端先 disconnect + presence 让位，再 connect）；reconnect 也失败才 toast。

验证：`tests/test_wechat_terminal_reconnect.py` **3 passed**；前端 `WeChatPage.test.tsx` **16 passed**（含 429 两测）。

**22:20 复核补注（发现的真实缺陷，已修）**：旧改动在 429 分支 `await wechatReconnect()` 后直接 return，但 `startFlow` 仍在固定 1.5s 后启动取码，而 `/api/wechat/channel/reconnect` 要等旧宿主让位（`_PRESENCE_HANDOFF_TIMEOUT=40s`）才重建会话。结果是：15s 看门狗先到，用户看到「二维码获取失败」，而 reconnect 还在后台跑——自动重连等于白做。现改为：

- `triggerConnection()` 返回 `'ok' | 'reconnected' | 'failed'` 三态；
- `startFlow` 先 `await` 结果：正常才 1.5s 后取码，reconnected 直接取码并重置看门狗起点，failed 不再取码；
- reconnect 期间 loading 文案改为「正在释放旧通道并重新连接…」，不再假装在取码；
- 新增回归测试「429 自动 reconnect 期间显示重置提示，完成后立即取码（不被 15s 看门狗误杀）」，`WeChatPage.test.tsx` **17 passed**。

### 2.5 LLM 缓存真正接线

文件：`cache/llm_cache.py`、`llm_provider/multi_provider_gateway.py`、`utils/llm_bridge.py`、`api/routers/safety_routes.py`、`api/routers/misc_routes.py`、`frontend/src/api/system.ts`、`frontend/src/pages/SettingsLLM.tsx`

- 旧问题：`CACHE_INTEGRATED=False`，设置页显示“未接线（not_integrated）”，开关置灰；生产无 Redis 时 `enabled=false`，缓存永远不生效。
- 新实现：
  - 新增进程内 `OrderedDict` LRU 后端（`LLM_CACHE_MAX_ENTRIES`，默认 2048），无 Redis 自动回落；
  - `configure()` / `get_llm_cache()` / `refresh_llm_cache()` 单例；
  - 从 `config.llm.cache.enabled/ttl` 读配置，支持 `LLM_CACHE_ENABLED` / `LLM_CACHE_TTL` 环境覆盖；
  - `MultiProviderGateway.chat/chat_sync` 新增 `cacheable`，只有无 tools/无 attachments 才缓存；
  - `/api/cache/stats` 返回 `integrated/backend/stats/health`；`/api/cache/invalidate` 清理并返回 backend；
  - 保存 LLM 配置后调用 `refresh_llm_cache`，无需重启；
  - 设置页显示“已接线”、后端、命中/未命中/命中率/当前键，admin 可清空缓存，缓存时长默认 604800 秒。

验证：`tests/test_llm_cache_gateway_20261210.py` **5 passed**；`tests/test_w10_metrics_multiproc.py` **10 passed**；前端 `SettingsLLM.test.tsx` **13 passed**。

### 2.6 语音多引擎

文件：`voice/openai_tts_provider.py`（新建）、`voice/tts_manager.py`、`observability/config_models.py`、`config/system.yaml`、`api/routers/mimo_voice_routes.py`、`frontend/src/api/mimo.ts`、`frontend/src/pages/SettingsVoice.tsx`

- 新增 OpenAI 兼容 `/audio/speech` Provider：`model/input/voice/response_format/speed`，默认 `gpt-4o-mini-tts`、`alloy`、`mp3`，支持自定义 `base_url`/`extra_headers`；
- `TTSManager` 同时构造 `mimo-tts` 与 `openai-tts`，按 `voice.engine` 选主引擎，失败自动降级到另一引擎；
- 新增 `GET /api/mimo/engines`、`POST /api/mimo/switch-engine`（admin）；
- 前端引擎按钮由后端真实引擎列表驱动，非 MiMo 引擎隐藏 MiMo 专属音色列表/克隆/设计，并显示说明；
- MiMo 仍负责角色克隆/设计，OpenAI 兼容引擎作为通用云出口。

验证：`tests/test_voice_multi_engine_20261210.py` **5 passed**；`tests/test_voice_manager.py` **37 passed**；前端 `SettingsVoice.test.tsx` **15 passed**。

### 2.7 BYOK “1 个错误”

文件：`api/routers/misc_routes.py`

- 旧行为：`provider=auto` 直接返回“请明确指定供应商”，默认选项一测就报 1 个错误。
- 新行为：`auto` 构造 `MultiProviderGateway(inherit_platform=True)`，对平台链发一次 `ping`（`max_tokens=16`，15 s 超时），返回 `ok/latency_ms/provider/preview`；只有平台链确实无可用供应商或返回错误哨兵时才 `ok=false`，错误文案是真实原因。

验证：`tests/test_llm_config_verification.py` **15 passed**。

### 2.8 供应商欠费长熔断

文件：`llm_provider/multi_provider_gateway.py`

- 新增 `_BILLING_COOLDOWN=3600s` 与欠费标记（`insufficient_credits/insufficient_quota/402/余额不足/欠费/额度不足` 等）；
- 命中欠费直接长熔断 1 小时，不再每轮白打 402；
- 普通 500 仍按原阈值 2 次探测，不误伤临时故障。

验证：`tests/test_provider_billing_breaker_20261210.py` **2 passed**。

### 2.9 LLM 桥兼容性收尾

文件：`utils/llm_bridge.py`

- 旧实现无条件给 `chat_sync` 传 `cacheable`，没有该形参的旧网关/测试替身直接 `TypeError`，被适配器吞成空串；
- 改为按 `inspect.signature` 判断：有 `cacheable` 或 `**kwargs` 才透传，其余保持旧调用形态；
- 这是本轮缓存改造的兼容边界，避免“新参数把旧网关打哑”。

验证：`test_ase_message_generator_uses_chat_sync` 由红转绿，缓存相关 5 例仍全绿。

---

## 3. 前端五问逐条回答

### 3.1 “LLM 缓存没地方设置”

对应截图 4：设置页确实有“LLM 缓存”块，但后端返回 `integrated=false`，整块置灰，等于没地方设置。

现在：

1. 设置 → LLM → “LLM 缓存”，开关可用；
2. 可设缓存时长（秒），默认 604800（7 天）；
3. 保存后 `/api/cache/stats` 立即显示 `backend`（redis/memory）、命中、未命中、命中率、当前缓存键数；
4. admin 可点“清空缓存”；
5. 没有 Redis 时自动用进程内 LRU，不再显示“未接线”。

### 3.2 “语音引擎也不一定是非要小米的模型”

对应截图 1。

现在支持：

- `mimo-tts`：MiMo Cloud，角色克隆/设计/预置音色；
- `openai-tts`：任意 OpenAI 兼容 `/audio/speech` 服务（OpenAI、SiliconFlow、兼容网关等）。

配置示例（`config/system.yaml`）：

```yaml
voice:
  engine: "openai-tts"
  openai-tts:
    enabled: true
    api_key: "${OPENAI_TTS_API_KEY}"
    base_url: "${OPENAI_TTS_BASE_URL:-https://api.openai.com/v1}"
    model: "gpt-4o-mini-tts"
    voice: "alloy"
    response_format: "mp3"
    timeout: 30.0
```

设置 → 语音 → 引擎切换可直接在主引擎之间切换；切换失败会返回 400，不会静默。非 MiMo 引擎下，MiMo 专属的音色列表/克隆/设计会隐藏，避免“看起来能点、实际不可用”。

### 3.3 “二次链接连不上 / 通道已满（一人限绑 1 条）”

对应截图 2、3。

根因不是扫码本身，而是 `needs_reauth` 终态连接器占着唯一槽位。现在：

- 后端在分配槽位前回收终态对象；
- 前端遇到 429 且 detail 命中“通道已满/一人最多/槽位”时，自动走 `reconnect`（先断开旧连接 + 让位，再连）；
- 只有 reconnect 也失败才提示用户。

注意：`needs_reauth` 是微信侧凭据失效，最终仍需要用户重新扫码一次；本次修的是“重新扫码时不该再被旧对象挡住”。

### 3.4 “BYOK 测试弹 1 个错误”

旧逻辑把默认的 `auto` 当成“未指定供应商”直接报错。现在 `auto` 会真实 ping 平台链：

- 平台链可用：`ok=true`，显示 provider 和延迟；
- 平台链不可用：`ok=false`，显示真实原因（无可用供应商/网络错误/错误哨兵），不再是配置提示错误。

### 3.5 “现在不是收费了吗”

核对结果：

- 生产 `9719cc25` 的 `openapi.json` 中没有 `pay/plan/vibe/order/product/quota` 支付/套餐端点；唯一匹配是 `/api/agent-plane` 的字符串巧合；
- 本地 `api/alipay_client.py`、`api/routers/payment_routes.py`、`frontend/src/pages/PlanPage.tsx` 等仍是**未跟踪的并行窗口在制品**，未提交、未构建、未部署；
- 所以现网没有已生效的收费入口。截图里的“收费”不是当前线上能力，不能按“已收费”对外解释。

如果要把收费上线，应单独走：支付渠道配置 → 订单/回调幂等 → 套餐权益 → 退款/对账 → 生产灰度，不应混在本轮修复里。

---

## 4. 全仓代码普查：为什么“砍一半”不可行

### 4.1 规模

| 范围 | 文件 | 行数 |
|---|---:|---:|
| 生产 Python（20 包） | 324 | **95,722** |
| 前端 `frontend/src`（ts/tsx/css） | 148 | **24,993** |
| 生产代码合计 | 472 | **120,715** |
| 后端测试 | — | 约 100,431 |

生产 Python 构成：空行 13,039、整行注释 6,469、其余 76,214（含 docstring）。

### 4.2 静态检查

- `ruff check .`：**0 错**；
- `ruff --select F401,F811,F841`：**0**（无死 import/死变量低垂果实）；
- 自建 import 图：324 个生产模块，**37 个零入边**，合计 **2,337 行**，占 95,722 行的 **2.4%**。

零入边最大的模块：

| 行数 | 模块 | 性质 |
|---:|---|---|
| 667 | `api.run_api` | 入口，动态启动 |
| 272 | `clone_training.data_cleaner` | 离线清洗入口 |
| 269 | `clone_training.data_extractor` | 离线抽取入口 |
| 216 | `shisi.vault.collect_loop` | 采集循环入口 |
| 134 | `orchestrator.console_chat` | 控制台入口 |
| 88 | `shisi.memory.legacy.episodic_memory` | 兼容/迁移 |
| 68 | `shisi.wechat.sticker_adapter` | 适配层 |
| 58 | `shisi.sticker.default_provider` | 默认实现 |
| 96 | `api.state.training_state` | 状态模块 |

这些多数是入口、动态导入、包聚合导出，不能按“零入边”直接删。

### 4.3 零引用函数

- 全仓（含 tests/scripts）零文本引用的顶层函数：**9 个 / 72 行**；
- 含方法/公开 API 的零引用定义：142 个 / 1,631 行，但其中大量是测试辅助、框架回调、未来扩展点，不能按文本计数直接删。

### 4.4 算术结论

- 要砍掉“一半生产代码”，需删 **60,357 行**（120,715 / 2）；
- 即使把 37 个零入边模块 **全部删光**，只有 **2,337 行**，占 1.9%；
- 离目标差 **25.8 倍**；
- 把 18 个 `legacy` 文件全删，只有 **7,114 行**，占 5.9%，且其中 `memory/legacy` 是生产路径。

因此：

> “去掉一半代码”与“不改变现有功能”在当前离线仓上不可能同时成立。任何声称“已砍半且功能不变”的说法，必然要么删了测试/功能，要么把注释/空行/生成物算进分子。

本轮选择：**不为了数字删可运行代码**。交付的是可复现的普查证据 + 零消费清单。真正要减 30%–50%，需要按模块做“删功能/换实现”的产品裁决，不能伪装成“无损清理”。

### 4.5 可执行的分阶段减量建议

| 阶段 | 动作 | 预计减量 | 风险 |
|---|---|---:|---|
| A（无损） | 删 72 行零引用顶层函数 + 统一 3 处重复 fallback 工具 | <0.1% | 低，但会改变公开 API 面 |
| B（需裁决） | 退役 `shisi/memory/legacy` 中非生产路径、`clone_training` 离线脚本、`shisi/vault` 采集循环 | 5%–8% | 中，需确认无人调用 |
| C（需产品裁决） | 合并 `shisi`/`api`/`proactive` 的重复服务层，删旧协议/旧页面 | 15%–25% | 高，会改变内部架构与部分行为 |
| D（换实现） | 用统一编排器替换多套 persona/memory 管线 | 30%+ | 极高，需完整回归与灰度 |

---

## 5. 性能：真实数据与“一百倍”的边界

### 5.1 摘要缓存基准（本地，285 轮模拟）

| 配置 | 摘要 LLM 调用 | 占轮次 |
|---|---:|---:|
| 旧行为（`refresh_every=1`） | 275 | **96.5%** |
| 新行为（`refresh_every=8`） | 69 | **24.2%** |

- 调用次数减少 **75%**，约 **4 倍**；
- 生产实测旧值 267/285 = 93.7%，与模拟 96.5% 同量级，说明基准可信；
- 按摘要单次 4–9 s 估算，平均每轮节省约 0.72 × 6.5 s ≈ **4.7 s**；
- p50 从 12.23 s 降到约 **7–8 s**（估算，需部署后实测确认），约 **1.6 倍**，不是 100 倍。

> **22:20 复核更新**：上面 7–8 s 的估算基于「agnes 仍 10s 超时、主回复走智谱 3.5s」。
> agnes 迁 `api.agnes-ai.cn` 后实测非流式 **0.52s**、流式首字 **0.44s**，主回复成本已从
> 3.5s 降到 0.5–1s 量级；叠加摘要缓存后，活跃会话（idle≤60s，read_delay=1s）的
> **预期 p50 ≈ 2–4 s**（1s 拟人延迟 + 0.5–1.5s LLM + 组装/记忆）。这是估算，
> 部署后以 `[wx][step=llm_done] elapsed` 的 p50 为准，不写成已达成。

### 5.2 其他真实收益

- LLM 缓存接线：相同 prompt 的摘要/健康检查/固定问答可直接命中，内存命中为微秒级；
- 欠费长熔断：nex 402 后 1 小时内不再每轮重试，减少无效网络等待；
- 内容安全误伤修复：减少一次“生成后整条替换”的无效轮次；
- 工具标签剥除：避免把内部协议发给用户后触发二次解释/重生成。

### 5.3 为什么“100 倍”不成立

按“单轮聊天 p50”定义：

- 当前 p50 = 12.23 s；
- 100 倍 = **0.122 s**；
- 单次 LLM 网络往返本身：agnes p50 1.866 s、zhipu p50 3.474 s；
- 即使应用层开销为 0、摘要完全不生成，也至少需要 1.8–3.5 s，**比目标慢 15–29 倍**。

因此 100 倍只能在特定指标上成立，例如：

- 相同 prompt 的缓存命中：12 s → <1 ms，可超过 100 倍；
- 前端静态资源命中 CDN：可超过 100 倍；
- 但“整个项目聊天响应 p50 提升 100 倍”在现有云 LLM 架构下不可能。

### 5.4 可达目标（建议写进下一阶段 KPI）

| 指标 | 当前 | 本轮后预估 | 下一阶段目标 |
|---|---:|---:|---:|
| 聊天 p50 | 12.23 s（故障期） | 2–4 s（agnes .cn + 摘要缓存，待实测） | ≤2 s |
| 聊天 p90 | 未单列 | 未实测 | ≤8 s |
| 摘要 LLM 占比 | 93.7% | ~24% | ≤10%（异步预生成） |
| 供应商降级率 | 高（nex 89% 失败） | 欠费熔断后下降 | 禁用欠费商 + agnes 稳定化 |
| 首字延迟 | 未埋点 | 未实测 | ≤1.5 s |

---

## 6. 优化改造路线（按优先级）

### P0（本周）

1. **nex 欠费处理**：生产 `.env` 中 `NEX_API_KEY` 已欠费（103 次 402），建议直接移出链或换 key；保留 1 小时熔断作为兜底。
2. ~~**agnes 稳定性**~~ **已完成**：端点迁 `api.agnes-ai.cn`（`c316e29`），实测 0.52s；仍需盯免费档 429（21:45 前日志有 `reached the API rate limit for free users`），建议把 `quality_degraded` 纳入告警，不要静默降级。
3. **微信死会话**：上线本轮回收修复；对 `needs_reauth` 用户发一次重新扫码引导。
4. **摘要缓存**：上线后观察 `summary_calls / turns` 是否降到 25% 左右。
5. **拟人延迟与速度的矛盾**：活跃会话 `read_delay_min_ms=1000`，慢模型时代它被 10s 超时淹没；agnes 恢复到 0.5s 后，这 1s 就是最大单项。建议「模型慢于 2s 时跳过 read_delay」自适应，而不是固定睡。

### P1（两周）

5. **摘要异步化**：把“生成摘要”从主链移到回复后后台任务；主链只读上次摘要，预计再省 1–2 s。
6. **语音决策门**：无语音能力时不注入语音指令；TTS 健康检查失败时自动降级文字。
7. **反思异步化**：`reflection` 不阻塞回复。
8. **前端拆包**：设置页/管理页按路由懒加载，降低首屏 JS。

### P2（一个月）

9. **模块合并**：按 §4.5 C 阶段做，不以“砍行数”为目标，以“单一 owner”为目标。
10. **搜索降级**：DuckDuckGo 失败时切备用搜索，不要每轮 WARNING。
11. **向量层修复**：`episodic_memory` 查询错误对齐表名/生命周期。
12. **安全正则回归集**：把 13 条生产误伤原文固化为黄金负例，防复发。

---

## 7. 验证与交付状态

### 7.1 已跑

| 项 | 结果 |
|---|---|
| Ruff 全仓 | **0 错**（含新增测试与 Git Bash 适配） |
| 后端定向（10 文件） | **162 passed** |
| 后端全量首轮（八块串行） | **5,375 passed + 2 skipped + 6 failed / 收集 5,383** |
| 首轮 6 个失败定向复跑 | **6 passed**（修复/环境适配后） |
| 前端 Vitest 全量 | **290 passed / 42 文件** |
| 前端 `tsc --noEmit` | **exit 0** |
| 生产健康 | **已部署 `da5af2b`**：`health=200`、`ready=200`、前端 `8001=200`、3 worker、部署窗口 `0 ERROR`、openapi **190/229** |
| **22:28 部署核验**（本轮实跑） | 后端定向 **162 passed**；前端全量 **291 passed / 42 文件**；`tsc` **0**；摘要基准 **96.5%→24.2%** 复现；生产 HEAD **`da5af2b`**、health/ready/前端 **200/200/200**、3 worker、部署窗口 **0 ERROR**、openapi **190/229** |

首轮 6 个失败全部闭环，没有留在“已知红”：

1. `test_summarizer_reuses_identical_sources_and_updates_changed_sources`：旧测试钉的是“每新增 1 条就重算”，与新的 `refresh_every=8` 缓存契约冲突；改为 1–7 条复用、第 8 条重算、历史被编辑立即重算，定向通过。
2. `test_session_locks` 子进程用例：首轮在全量高负载下 10 秒超时，隔离复跑通过，定性为聚合态资源抖动，非代码回归。
3–5. 三个 `bash -n deploy/*.sh` 用例：Windows 自带 `bash.exe` 只是 WSL 启动器，未装发行版时返回 1 且 stderr 为空；测试改为优先 Git Bash、找不到则 skip，三个用例与手工 `bash -n` 五脚本全部通过。
6. `test_ase_message_generator_uses_chat_sync`：`to_sync_callable` 无条件向 `chat_sync` 传 `cacheable`，没有该形参的旧网关/替身直接 `TypeError` 并降级空串；改为按签名透传，定向通过。

说明：前端首次全量跑出现 2 个 5 s 超时（`CharacterSettingsPanel` 等），单独/复跑全绿；属于 jsdom 42 个环境并行下的慢测试抖动，不是本轮代码回归。第二轮全量 290/290 通过。

### 7.2 未做

- **生产部署/重启**：**已部署 @ `da5af2b`（2026-12-10 22:28）**：服务器 `git pull --ff-only` 后跑 `deploy/remote_deploy.sh`（前端 build 790ms、UTC 迁移 `already_applied` no-op、nginx reload）；核验 `health=200`、`ready=200`、前端 `8001=200`、3 worker、部署窗口 `0 ERROR`、openapi **190 路径 / 229 操作**（较 v1.76 +2 路径，新增语音引擎查询/切换）。
- **后端全量第二轮**：并行窗口同时在跑 pytest 并改写同一日志/共享 data，整轮数字不再是单一快照；以首轮 5,375+2/6 失败全闭环 + 6 个失败定向复跑 6 passed 为准，不虚报新的全量总数。
- **正式 A 档三端流程**：代码/测试/报告已按文件精确提交并推送（`da5af2b`），生产已拉取部署；并行窗口的支付/套餐未跟踪文件仍未触碰。

### 7.3 并行窗口在制品（本轮严禁提交/覆盖）

- 已修改：`.env.example`、`api/app_factory.py`、`api/database.py`、`docs/DECISION_LEDGER.md`、`docs/VISION.md`、`frontend/src/App.tsx`
- 未跟踪：`api/alipay_client.py`、`api/routers/payment_routes.py`、`docs/reports/2026-11-27-双端变现方案.md`、`frontend/src/api/payment.ts`、`frontend/src/pages/PlanPage.tsx`、`tests/test_payment_routes.py`

### 7.4 部署后 97 分钟观察（22:28 → 00:05，实跑取证）

生产 `da5af2b` 上线后按真实流量观测：

| 指标 | 观测值 | 判定 |
|---|---|---|
| 日志行数 | 561 | 夜间低流量，样本小 |
| `provider_call` | **agnes 4 / 4 成功**，p50 **1,720 ms**，max 1,801 ms | 链首命中，不再降级 |
| `quality_degraded` | **0** | 降级链未触发 |
| 摘要 LLM 调用 | **0**（同期无摘要日志行） | 缓存生效，主链不再被摘要拖住 |
| ERROR | **1**（`cache.redis` Redis 连接失败） | 见下，已修 |
| WARNING | 8（`{'indexed': False}` rag 索引未开） | 既有状态，非本批引入 |

新增端点生产实测（带 `X-API-Key`）：

```json
GET /api/cache/stats → {"available":true,"integrated":true,"status":"active","backend":"memory",
                        "ttl":604800,"health":{"redis":{"available":false,"reason":"disabled"}}}
GET /api/mimo/engines → {"enabled":true,"current_engine":"mimo-tts","engines":[{"name":"mimo-tts", ...}]}
```

`openapi` **190 路径 / 229 操作**，与部署记录一致。

**同批修掉一个日志红点**：`cache/redis_client.py` 在未配置 Redis 时把「默认 localhost:6379 连不上」记成 `ERROR`，会让每次部署的「0 ERROR」门禁变成假红。改为——未显式配置 `REDIS_HOST`/`REDIS_URL` 时记 `WARNING`（说明回落进程内 LRU），显式配置却连不上才记 `ERROR`。新增 2 例回归（`tests/test_cache.py`，21 passed + 1 skipped）。


---

## 8. 复现命令

```powershell
# 后端定向
& "C:\Program Files\Python312\python.exe" -m pytest `
  tests/test_content_safety.py `
  tests/test_outbound_marker_strip.py `
  tests/test_attribution_context_contract.py `
  tests/test_wechat_terminal_reconnect.py `
  tests/test_llm_cache_gateway_20261210.py `
  tests/test_w10_metrics_multiproc.py `
  tests/test_voice_multi_engine_20261210.py `
  tests/test_voice_manager.py `
  tests/test_provider_billing_breaker_20261210.py `
  tests/test_llm_config_verification.py -q -p no:cacheprovider

# 前端
cd frontend
npm test -- --run
.\node_modules\.bin\tsc.exe --noEmit

# 静态检查
cd ..
& "C:\Program Files\Python312\python.exe" -m ruff check .
```

---

## 9. 一句话总结

这轮把“用户能感知的故障”修了：安全模板不再误伤、工具标记不再泄漏、摘要不再每轮重算、微信二次扫码不再被旧通道挡住、LLM 缓存真的生效、语音不再绑死 MiMo、BYOK 默认项不再必报错、欠费供应商不再每轮白打。

但“砍一半代码”和“性能一百倍”在现有 12 万行生产代码 + 云 LLM 架构上不是工程事实；本报告给出的是可核验的边界、真实收益和下一阶段可达目标，而不是把数字写成已完成。
