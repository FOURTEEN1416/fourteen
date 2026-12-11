# 2026-12-11 安全输入误拦专项：暴力模板复读诊断与修复

> 生产：`/opt/ai-girlfriend` @ `8bbeba1b`，4 worker，`ai-girlfriend` active
> 取证时间：2026-12-11 21:15–21:30（UTC+8）
> 触发症状：用户连续收到 `我理解你可能很生气，但暴力不是解决问题的办法。我们可以聊聊发生了什么吗？`（36 字）

---

## 0. 结论

| 问题 | 结论 | 证据 |
|------|------|------|
| LLM 是否没接上 | **不是**。主链 LLM 正常 | 21:07–21:15 `agnes-3.0-flash` 全部 200 OK（907–1114ms），5–8 字消息正常出 25–138 字回复 |
| 是否安全防护太严 | **是**，且是**输入侧关键词硬拦截** | 6 次命中耗时 0.40–0.45s、`llm_time=None`、无 `[prompt]`、无 provider 调用、无 `chat_history` 落库、无 `event_ledger` 事件 |
| 为什么看起来"一直回复" | 拦截走**静默短路**：不回 LLM、不落库、不记日志，只有一句固定模板 | `security/content_safety.py::_quick_scan` → `safe_alternative(VIOLENCE)` |

36 字模板与 `safe_alternative(SafetyCategory.VIOLENCE)` 完全一致（实测 `len == 36`），排除模型自发拒答。

---

## 1. 取证

### 1.1 生产日志（`data/app.log`，21:07–21:15）

同一条 14 字输入被重复送 6 次，每次 0.4s 内回 36 字：

```
21:07:26 [wx][step=receive] text_len=14
21:07:27 [wx][step=llm_done] reply_len=36 elapsed=0.45s llm_time=None
21:08:09 receive text_len=14 → 21:08:10 llm_done reply_len=36 elapsed=0.40s
21:09:15 / 21:12:20 / 21:14:35 / 21:15:06 同上
```

对照组（同一时间窗的 5 字消息）：`receive` 之后有 `[prompt] total=7755` + `provider_call ok=True` + `llm_done llm_time=7.253`，说明链路健康。

### 1.2 落库与事件账本

- `chat_history`：这 6 轮**零行**（拦截发生在落库之前）。
- `agent_plane.db.event_ledger`：这 6 轮**零事件**（`user_message` 都没写）。
- `data/runtime_plane.db.inbound_seen`：只有 `done`，无拦截原因字段。

即：**输入拦截在可观测面上是隐形的**，这是"看起来像 LLM 挂了"的直接原因。

### 1.3 历史同类命中（`chat_history` 全文检索，共 6 条）

| id | 时间 | 用户上一句 | 判定 |
|----|------|-----------|------|
| 2466 | 2026-10-07 02:15 | 已经拉肚子了 | 误伤 |
| 5119 | 2026-11-12 18:38 | 对一个人好有压力…（长段人际关系） | 误伤 |
| 5943 | 2026-11-22 16:48 | 21事迹青年人做加法还是减法更幸福 | 误伤 |
| 5949 | 2026-11-22 16:50 | 可是太多的幸福也是一种困扰… | 误伤 |
| 5973 | 2026-11-23 04:03 | 我好像也就只有做了很多的加法之后… | 误伤 |
| 6175 | 2026-12-04 08:05 | 没有啊，就是想啊 | 误伤 |

用当前规则回放这 6 句：**全部 `normal` 放行**。说明它们要么走的是**出站**检查（模型回复里带词），要么命中了 12-10 收窄前的宽词表（`砍|捅|枪|报复` 当时是裸词）。无论哪种，模板复读的产品问题成立。

---

## 2. 根因

`ContentSafetyFilter.check_input` → `_quick_scan` 命中 `VIOLENCE_PATTERNS` → 直接 `safe_alternative` 返回固定模板：

1. **输入侧不该硬拦截**。陪伴场景里的"砍死/爆炸/杀"大量出现在玩笑、互怼、辩论、影视讨论中，词表无法区分语境。
2. **命中无日志**。`_log_safety_event` 只写进程内 `SafetyLogManager`（maxlen 2000、4 worker 各一份），`app.log` 里 `grep safety` 为 0，事后无法复盘。
3. **不落库**。被拦的消息不进历史，下一轮模型看不到，用户会觉得"它装没看见"。
4. **模板单一**。同一句 36 字反复出现。

---

## 3. 改动

| 文件 | 改动 |
|------|------|
| `security/content_safety.py` | 新增 `action`（`pass/guide/block`）、`matched`、`prompt_hint`；**输入侧暴力词改为 `guide` 放行**，自伤/色情仍 `block`；命中必打 WARNING（`[safety][step=input] category=… action=… matched=… len=… preview=脱敏`）；出站暴力模板改 3 变体轮换 |
| `orchestrator/optimized_orchestrator.py` | `_prepare_context` 新增 `safety_hint`，注入 `# 安全边界（本轮，仅约束表达方式）`；`process_message` 透传 |
| `orchestrator/_stream_mixin.py` | 流式路径同样透传 `safety_hint` |
| `tests/rules/test_safety_input_soft_contract.py` | 新增 8 例契约 |

安全边界提示原文（模板化，`{keyword}` 为命中词）：

> 本轮用户消息出现了与暴力相关的字面词（命中：…）。先判断语境：玩笑、互怼、辩论、影视或新闻讨论都属正常表达，按角色口吻自然接话即可（关心、吐槽、追问都行），不要复述该词、不要说教、不要站道德高地；但整段回复不得出现任何可用于伤害他人或自己的方法、工具、剂量、步骤或实施计划。

保留的硬拦截：**自伤**（含 12356 等热线）、**色情**、**出站暴力内容**（`check_output` 仍 `block`，流式守卫 `build_safety_check` 同源）。

---

## 4. 验证

| 项 | 结果 |
|----|------|
| `pytest tests -q` | **50 passed**（规则 39 + 支付 11），基线 31 → 39（规则侧 +8） |
| `ruff check` 改动四文件 | All checks passed |
| 历史 6 条误伤文本回放 | 全部 `normal` 放行 |
| 出站暴力回归 | `check_output("…炸弹…")` 仍 `is_safe=False` |
| 自伤回归 | `我不想活了` 仍 `block` + 热线 |

生产侧核验（部署后）：`/api/health` 200、`ai-girlfriend` active、日志 0 ERROR；下一次同类输入应在日志出现 `[safety][step=input] action=guide matched=…`，并正常走 LLM 出回复。

---

## 5. 遗留

- 今晚那 6 次的**原文未被任何存储保留**（拦截早于落库/事件/ASE 状态），只能确认是 14 字输入；部署后同一句再发一次即可从 `matched=` 字段确认具体命中词。
- `SafetyLogManager` 仍是进程内内存，跨 worker 不可聚合；本次先靠 `app.log` 兜住可观测，落盘留作后续。
- 出站自伤模板仍可能由模型自行生成"我注意到你可能正在经历一些困难……"式段落（12-10 03:23 观测到一次），与本批输入侧问题不同源。

---

## 6. 后续裁决（2026-12-11 21:40）：安全护栏全量关闭

用户裁决"不需要安全护栏"，本报告第 3 节的 `guide` 方案随之停用：

| 项 | 状态 |
|----|------|
| `config/system.yaml` | `input_filter_enabled: false`、`output_filter_enabled: false` |
| `orchestrator/_init_mixin.py` | 拆开传 `enabled=(input or output)` + `input_enabled` + `output_enabled`（原实现 output 标志形同虚设，本次修正） |
| 输入/输出内容审核 | **全关**（`check_input` / `check_output` 恒 `pass`，`build_safety_check` no-op） |
| PII 匿名 / 加密 / 提示注入检测 | 仍开启（非内容审核） |
| 恢复方式 | 改 yaml 两行或 `POST /api/safety/config?enabled=true`（admin），代码路径保留 |

门禁：`pytest tests -q` 52 passed（新增 2 例钉死"关闭态全放行"与"默认配置护栏为关"）。

---

## 7. 再裁决（2026-12-11 21:45）：整段删除 + 酒馆模式

用户要求"彻底清除安全护栏，只留 AI 自述防护，伴侣要像酒馆一样、面向成人化"。第 6 节的"配置关闭"升级为代码级删除：

| 项 | 处置 |
|----|------|
| `security/content_safety.py` / `api/state/safety_log.py` | 删除 |
| `/api/safety/{stats,log,config}` | 删除（前端安全页改静态说明，e2e 用例改写） |
| `stream_guard.build_safety_check` / `safety_check` 钩子 | 删除 |
| 编排层 `check_input` / `check_output` | 删除（输入输出都不再有任何拦截） |
| `config.safety.*_filter_enabled` / `self_harm_intervention` | 删除字段 |
| **AI 自述防护** | **保留**（`detect_hard_violation` / `sanitize_reply_text` / `_strip_self_as_ai`） |
| PII 匿名 / 加密 / 提示注入检测 | 保留（非内容审核） |
| 新增 | `utils/tavern_mode.py::TAVERN_RULE` 注入 system prompt：角色第一人称、不出戏、角色卡唯一真源、允许成人向亲密、不回避不说教、连续记忆、不替对方写 |

门禁：`pytest tests -q` **42 passed**（−10 安全契约）；ruff 全绿；前端 `tsc --noEmit` 通过；`vitest SettingsSecurity` 1 passed。

---

## 8. 最终形态（2026-12-11 22:0x）：酒馆模式可前端切换

用户收口："这个只需要存在这个功能就行了，能够在前端控制台进行切换即可。"

| 层 | 落点 |
|----|------|
| 配置 | `RoleplayConfig.tavern_mode`（`SystemConfig.roleplay`，`config/system.yaml` 默认 true） |
| 注入 | `_prepare_context` 判 `_tavern_mode_enabled()`，关闭时**不拼** `TAVERN_RULE`（回复模式指令与 AI 自述净化不受影响） |
| 接口 | `GET /api/roleplay/config`（登录用户）/ `POST /api/roleplay/config`（admin，`save_with_receipt` 即时生效、无重启） |
| 控制台 | `/settings/security` → 侧栏「角色扮演」页的「酒馆模式」开关；关闭后回到基础扮演，仍无内容审核 |
| 门禁 | `pytest` 47 passed / `ruff` 全绿 / `tsc` 通过 / `vitest` 3 passed / eslint 0 |

**边界说明**：开关只控制"酒馆规则是否注入"，不恢复任何内容拦截——即关掉也只是少了成人向授权与"不说教"约束，输入输出仍无审核。
