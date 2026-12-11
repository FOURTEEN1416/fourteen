# W4 契约卡片 — wechat_connector.py 运行时分片（login / run / poll_loop / token 缓存 / outbox / humanize / 分段回复 / 入站配额）

> 审计基线：worktree `D:\Desktop\ai-girlfriend-refactor`，分支 `wt/refactor-legacy-wechat`，HEAD `e128297`。
> 审计方式：只读源码；grep 排除 `data/archive/`、`大创赛报名以及后期发展/`、`node_modules/`、`frontend/node_modules/`、`.git/`、`backups/`。
> 分片行号：1281–1835（`login` 起，`_inbound_quota_allow` 止）；类本体 `WeChatConnector` 定义于 :850。
> 裁决口径：登录 / 重连 / 出站队列属可用性主链，除有替代实现外一律保留；"可删"必须带 grep 证据并覆盖 `__all__`、getattr/hasattr 字符串、字符串动态 import、try/except ImportError 四类隐形引用，另查 `setattr(`、`connector.名(`、`self.名(`、`getattr(self`。

## ① 文件元信息

| 项 | 内容 |
|----|------|
| 文件路径 | `wechat_direct/wechat_connector.py` |
| 文件总行数 | 实测 2401 行（任务书口径 2397；差 4 行，疑为尾部空行 / 换行计数口径差异，以 `Get-Content` 实测为准） |
| 在生产导入链中的位置 | 包级出口 `wechat_direct/__init__.py:1` 导入 `WeChatConnector / get_connector / get_wechat_state` 并列 `__all__`（:3）；`main.py:160` 控制台模式 import `WeChatConnector`，:189 `connector.run()`；`api/deps.py:67` 取 `get_connector()`；`connector_registry.py:55/:185` 装配实例并在 :249/:289 后台线程调 `conn.run()`；`api/run_api.py:363` 经 registry `restore_on_boot` 拉起恢复线程。W4 方法本身不被按名 import，全部经 `WeChatConnector` 实例触达。 |
| 本分片职责一句话 | 通道登录（token/凭证快速重连 + 扫码轮询）、主消息轮询与重认证、context_token 落盘缓存、出站队列守护线程与投递执行、拟人度作用域解析、分段回复对外回执、入站日配额闸门。 |

## ② 本分片符号表

> 引用数 = 全仓 distinct `file:line` 引用点；类别分列：**类外实例调用**（点号/线程目标）、**类内自调**（`self.名`）、**getattr/hasattr 隐形引用**（字符串内省，拿不到不报错）。审计基准：HEAD `e128297`。

| 符号名 | 类型 | 起始行 | 行数 | 全仓引用点（file:line） | 引用数 |
|--------|------|--------|------|--------------------------|--------|
| `login` | 实例方法 | 1283 | 138（1283–1420） | 类内自调：`wechat_connector.py:1036`（`_auto_reauth` 内 `self.login(interactive=False)`）、`:1427`（`run` 内 `self.login(...)`）；类外实例调用 0；getattr 0 | 2（全类内） |
| `run` | 实例方法 | 1421 | 55（1421–1475） | 类外实例调用：`main.py:189` `connector.run()`；`wechat_direct/connector_registry.py:249` `conn.run()`；`connector_registry.py:289` `target=conn.run`（恢复线程）；类内 0；getattr 0 | 3（类外 3） |
| `_poll_loop` | 实例方法 | 1476 | 106（1476–1581） | 类内自调：`:1466`（`run` 内 `self._poll_loop()`）；类外 0；getattr 0 | 1 |
| `_get_context_token` | 实例方法 | 1582 | 10（1582–1591） | 类内自调：`:1131`、`:1161`、`:1189`、`:1238`、`:1265`（文字/语音/图片/表情发送链，邻片）、`:1712`（outbox 语音）、`:1802`（分段回复）、`:2162`（入站回复链）；类外 0；getattr 0 | 8（全类内） |
| `_load_context_tokens` | 实例方法 | 1592 | 23（1592–1614） | 类内自调：`:905`（`__init__` 构造期 `self._load_context_tokens()`）；类外 0；getattr 0 | 1 |
| `_save_context_tokens` | 实例方法 | 1615 | 8（1615–1622） | 类内自调：`:1634`（`_cleanup_context_tokens` 清到条目后回写）、`:1893`（`_handle_message` 收到 token 后写盘）；类外 0；getattr 0 | 2 |
| `_cleanup_context_tokens` | 实例方法 | 1623 | 13（1623–1635） | 类内自调：`:1889`（`_handle_message` 每条入站消息前）；类外 0；getattr 0 | 1 |
| `_peer_lock` | 实例方法 | 1636 | 3（1636–1638） | 类内自调：`:1105`（`send_text`）、`:1698`（outbox 语音合成/发送）、`:1899`（`_handle_message` 入站串行化）；类外点号 0；**getattr 隐形引用：`utils/humanize_delivery.py:65` `getattr(connector, "_peer_lock", None)`** | 4（类内 3 + getattr 1） |
| `_drain_outbox` | 实例方法 | 1639 | 107（1639–1745） | 类内自调：`:1749`（`_outbox_thread` 内 `self._drain_outbox()`）；类外 0；getattr 0 | 1 |
| `_outbox_thread` | 实例方法 | 1746 | 4（1746–1749） | 类内自调：`:1464`（`run` 内 `target=self._outbox_thread`，守护线程 `wx-outbox`）；类外 0；getattr 0 | 1 |
| `_character_id_for` | 实例方法 | 1750 | 9（1750–1758） | 类内自调：`:1760`（`humanize_scope`）；类外 0；getattr 0。⚠️ 同名前缀符号 `_character_id_for_session`（`api/run_api.py:88`、`shisi/vital_signs/vital_engine.py:35`）是独立模块内函数，**不构成本符号引用**（见 §⑦ R1） | 1 |
| `humanize_scope` | 实例方法（公有） | 1759 | 2（1759–1760） | 类内自调：`:1763`（`_humanize_for`）、`:1782`（`send_reply_segments_result`）、`:2150`、`:2186`（入站回复链）、`:2303`（媒体不支持兜底话术）；类外点号 0；**getattr 隐形引用：`utils/humanize_delivery.py:30` `getattr(connector, "humanize_scope", None)`** | 6（类内 5 + getattr 1） |
| `_humanize_for` | 实例方法 | 1761 | 4（1761–1764） | 类内自调：`:1767`（`_split_cap_for` 兜底读取）、`:1785`（`send_reply_segments_result`）；类外 0；getattr 0 | 2 |
| `_split_cap_for` | 实例方法 | 1765 | 6（1765–1770） | 类内自调：`:1791`（`send_reply_segments_result`）、`:2110`（入站 `publish` 闭包）；类外 0；getattr 0 | 2 |
| `send_reply_segments_result` | 实例方法（公有） | 1771 | 60（1771–1830） | 类内自调：`:1832`（`send_reply_segments` 包装器委托）、`:2106`（入站 `publish` 闭包消费 `DeliveryResult.accepted/accepted_text/segments`）；类外 0；getattr 0 | 2（全类内） |
| `send_reply_segments` | 实例方法（公有） | 1831 | 4（1831–1834） | 类内自调：`:2309`（`_send_media_unsupported_notice`）；类外点号 0；**getattr 隐形引用：`utils/humanize_delivery.py:54` `getattr(connector, "send_reply_segments", None)`** | 2（类内 1 + getattr 1） |
| `_inbound_quota_allow` | 实例方法 | 1835 | 10（1835–1844） | 类内自调：`:1853`（`_handle_message` 消息类型过滤后闸门）；类外 0；getattr 0 | 1 |

## ③ 内部依赖

### 本分片 import 了谁

**模块顶部（:1–25，本分片直接消费）**
- 标准库：`json`（:5）、`os`（:7）、`threading`（:10）、`time`（:11）、`typing.Any`（:17）。
- `utils.humanize_config`：`DELAY_MODES`（:22）、`MAX_SEGMENTS as _SPLIT_MAX_SEGMENTS`（:23）。
- `utils.local_time.now_local`（:24，入站配额日界）。

**方法内延迟导入（精确到行）**
- `wechat_direct.binding_sync.sync_login_binding`（:1408，登录确认后回填扫码人绑定）。
- `wechat_direct.connector_registry.get_registry`（:1442 降级回收、:1493 控制面 disconnect）。
- `utils.proactive_voice_delivery`：`synthesize_audio`（:1681）、`voice_send_blocked`（:1688）、`send_voice_clip_to`（:1708）。
- `utils.humanize_delivery.direct_send_proactive_result`（:1723，主动/日期/手动/提醒四类出站）。
- `utils.character_resolver.resolve_character_id`（:1752，角色 id 解析）。
- `utils.humanize_config.read_humanize`（:1762，拟人度快照读取）。
- `speaker`：`DeliveryResult, Speaker, UtteranceIntent`（:1774，分段拆条与回执类型）。

**邻片被调面（非本分片定义，仅登记契约）**：`_session_key`（:920）、`_state_lock`（:902）、`_peer_locks`（:906）、`_get_updates_buf`、`_msg_executor`、`send_text`（:1099）、`_auto_reauth`（:1020）、`_enter_needs_reauth`（:1047）、`_auth_send_blocked`（:956）、`_peer_wxid_from_session`（:925）、`_atomic_write_json`（:63）、`_segment_delay`（:492）、`_OUTBOX_TICK`（:389）、`_INBOUND_DAILY_LIMIT`（:60）、`_CONTEXT_TOKENS_TTL`（:59）。

### 被谁 import（精确到 file:line）

- `wechat_direct/__init__.py:1` — `from .wechat_connector import WeChatConnector, get_connector, get_wechat_state`（包级出口）。
- `wechat_direct/connector_registry.py:55` — `from wechat_direct.wechat_connector import WeChatConnector`；:185 — `from wechat_direct import wechat_connector as wc`。
- `main.py:160` — `from wechat_direct import WeChatConnector, channel_paths`（控制台模式装配）。
- `api/deps.py:67` — `from wechat_direct import get_connector`。
- 符号级 import（均不触达 W4 方法）：`api/routers/chat_routes.py:348/:366/:386`、`api/routers/misc_routes.py:99/:525`（`get_wechat_state`）；`api/routers/wechat_channel_routes.py:108/:139`（`load_session_qrcode`）、:222（`token_window_state`）；`proactive/scheduler.py:1464`（`token_window_state`）；`speaker/speaker.py:68`（`split_reply_for_wechat`）；`utils/humanize_delivery.py:61-64`（`_speaker_reply_hard_limit, split_reply_for_wechat`）；`utils/proactive_voice_delivery.py:203`（`voice_send_blocked`）、:215（`send_voice_clip_to`）。

### 四类隐形引用排查结论

| 类别 | 证据 | 结论 |
|------|------|------|
| `__all__` re-export | `wechat_direct/__init__.py:3` 仅列 `WeChatConnector / get_connector / get_wechat_state`；W4 全部方法不进包级 `__all__`，也无模块级 `__all__` 方法白名单 | 无经包名再导出的隐形引用 |
| `getattr(obj, "名")` / `hasattr` 字符串 | 全仓扫描命中本分片相关者仅三处：`utils/humanize_delivery.py:30` `humanize_scope`、:54 `send_reply_segments`、:65 `_peer_lock`（:66 `_session_key` 属邻片）；`connector_registry.py:243/:257` 取 `_terminal_state/_stop/slot`（非本分片）；本文件内省 :1425 `allow_interactive_login`、:1461 `_outbox_thread_started`。其余 W4 私有名（`_poll_loop/_drain_outbox/_outbox_thread/_humanize_for/_split_cap_for/_character_id_for/_load/_save/_cleanup_context_tokens/_inbound_quota_allow/send_reply_segments_result`）在 getattr/hasattr 字符串中 0 命中 | 三处跨模块事实契约（见 §⑤），其余无内省回访 |
| 字符串动态 import（`importlib` / `__import__`） | 仓内 `importlib` 仅见于可选依赖探测；`__import__` 仅 asyncio 工具站；无一处以字符串加载 `wechat_connector` 或其方法；模块内全部为函数内 `from … import` 普通延迟导入 | 无动态导入 |
| `try/except ImportError` 兜底 | 本分片导入站点无 ImportError 兜底；`api/run_api.py:352` 兜底的是 `scripts.migrate_legacy_wechat_channel`（已归档迁移脚本），与 W4 无关 | 无降级兜底掩盖 |

补充排查：`setattr(` 全仓无一处写 W4 方法名；`connector.名(`/`self.名(` 点号调用已并入 §② 引用点；`getattr(self` 仅 :1425/:1461 两处旗标，非方法名。

## ④ 可删候选

> 裁决：本分片 17 个符号全部落在生产登录 / 轮询 / 出站 / 回复 / 配额链上，**无高置信零引用可删符号**。下表为"低引用观察项"——内部链活，不可独立删除；仅在配套重构时一并评估。token 缓存三件套与 humanize 三函数的接线状态已逐项核实（见下注），结论为保留。

| # | 符号 | 行号区间 | 行数 | 零引用 / 存活证据 | 置信度 |
|---|------|----------|------|-------------------|--------|
| 1 | `send_reply_segments_result` | 1771–1830 | 60 | 外部 0 点号、0 getattr；仅类内 :1832（包装器）与 :2106（`publish` 闭包读 `accepted/accepted_text/segments`）。getattr 面只取公有包装 `send_reply_segments`（humanize_delivery.py:54），未取 `_result` 形态。非死代码：主链完整度判定与 `agent_msg` 记账同源读本次结果，删它则 :2106 回执失源。 | 低（重构观察项：若 :2106 改走包装器并独立拆出回执读取，可收敛结果类形态；不可独立删） |
| 2 | `_character_id_for` | 1750–1758 | 9 | 唯一 caller `humanize_scope` :1760；外部 0、getattr 0、动态 import 0。非死代码：角色 id 供拟人度快照（`read_humanize`）按用户×角色读取；解析失败回落 `"default"`。 | 低（可在 resolver 直出 session→character 时内联；不可独立删） |
| 3 | `_humanize_for` | 1761–1764 | 4 | caller :1767、:1785；外部 0。与 `utils/humanize_delivery.py:_scoped_split_cap`（:42–52）、`proactive_split_enabled`（:39–41）存在同一 peer 重复读 `read_humanize` 的双轨，但两条路径当前都在跑，非死代码。 | 低（去重观察项：可把快照读取上提为一次解析两处消费；不可删） |
| 4 | `_split_cap_for` | 1765–1770 | 6 | caller :1791、:2110；外部 0、getattr 0。非死代码：拆条上限在主链与 outbox 两侧同判据；异常回落 `_SPLIT_MAX_SEGMENTS`。 | 低（随 #3 去重时一并评估） |
| 5 | `_load_context_tokens` | 1592–1614 | 23 | 唯一 caller `__init__` :905；外部 0。属 context_token 落盘缓存链首段，与 `_save_context_tokens`/`_cleanup_context_tokens`/`_get_context_token` 配套，不可单独删。 | 中低（仅在决定废弃 iLink context_token 落盘缓存、先证明出站不再需要回传 token 时，三件套 + 读侧可整体评估） |

### 重点核查结论一：context_token 缓存三件套是否真在跑

**在跑，判保留。** HEAD 证据链完整：
- 载入：`__init__:905` 构造即 `self._load_context_tokens()`；持久化路径 `_context_tokens_path`（:884–888，registry 装配 `channel_paths.context_tokens_path`，见 `connector_registry.py:79`）。
- 清理：`_handle_message:1889` 每条入站消息前调 `_cleanup_context_tokens()`；清到过期条目后 :1634 回写。
- 保存：`_handle_message:1893` 入站消息带 `context_token` 且有 `from_user` 时写盘；`_cleanup_context_tokens:1634` 清后回写。
- 读取：`_get_context_token` 8 处消费（§②），出站文字/语音/图片/分段回复均回传。
- 注：`docs/verification/2026-09-21-全仓审计复核与修复现状.md:33` 曾记 `_cleanup_context_tokens` 零调用，该结论基于旧快照；HEAD :1889 已接线，旧结论作废（以代码实况为准）。

### 重点核查结论二：humanize_scope / _humanize_for / _split_cap_for 是否仍接线

**仍接线，判保留。** 证据：
- `humanize_scope`：类内 5 处（:1763/:1782/:2150/:2186/:2303）+ 跨模块 getattr `utils/humanize_delivery.py:30`，主动拆条作用域解析依赖它返回的 `(user_key, character_id)`。
- `_humanize_for`：类内 :1767（上限兜底读取）、:1785（分段回复前读快照）。
- `_split_cap_for`：类内 :1791、:2110，主链与 publish 闭包同判据。
- `_character_id_for`：经 `humanize_scope:1760` 接入上述链路，角色解析 owner 为 `utils.character_resolver`。

### 低引用但非死代码（不可删，观察项汇总）

| 符号 | 存活证据 |
|------|----------|
| `login` | :1036 自动重认证、:1427 `run` 主链调用；扫码/凭证/token 三路径登录唯一实现 |
| `run` | `main.py:189`、`connector_registry.py:249/:289` 三处生产启动点 |
| `_poll_loop` | :1466 `run` 进入；入站收消息主循环 |
| `_drain_outbox` / `_outbox_thread` | :1749 / :1464；控制面出站队列唯一宿主执行者 |
| `_inbound_quota_allow` | :1853 入站日配额闸门（500/日，per-owner 进程内计数） |

## ⑤ 必须保留（生产调用链证据）

1. **登录 / 重连 / 主循环主链：`login`、`run`、`_poll_loop`**
   - 启动证据：控制台 `main.py:173` 装配 → :189 `connector.run()`；registry `connector_registry.py:84/:86` 实例化 → :249 用户扫码线程 `conn.run()`、:289 开机恢复线程 `target=conn.run`；`api/run_api.py:363` `restore_on_boot` 拉起。
   - 内部链：`run:1427` → `login`；`login:1036`（`_auto_reauth` 内）回探；`run:1466` → `_poll_loop`。无替代实现，除重写整条通道外不可删。

2. **出站队列执行器：`_outbox_thread`、`_drain_outbox`**
   - 装配：`run:1461-1465` 幂等旗标 `_outbox_thread_started` 起守护线程 `wx-outbox`，`_outbox_thread:1748` 按 `_OUTBOX_TICK=5.0` 周期调 `_drain_outbox`。
   - 投递面：`_drain_outbox` 经控制面 `claim_next_send` 认领，覆盖 `proactive_voice`（:1680-1720，peer 锁内合成 + `send_voice_clip_to`）、`proactive/important_date/manual/reminder`（:1722-1732，`direct_send_proactive_result`）、默认 `send_text`（:1734）三类出口；认领/续期/完成/重排队均回写控制面。无第二处队列消费实现。

3. **⚠️ getattr 跨模块事实契约（删了不报错，只会静默退化）**
   - `_peer_lock`（:1636）— `utils/humanize_delivery.py:65` `getattr(connector, "_peer_lock", None)`，与 :66 `_session_key` 配对：`callable(lock) and callable(session_key)` 成立才 `with lock(session_key(peer))` 串行化主动分段投递；缺失则走 :70-71 无锁直发分支。**判必须保留**；改签名/改名必须同步 `humanize_delivery.py`。
   - `humanize_scope`（:1759）— `utils/humanize_delivery.py:30` `getattr(connector, "humanize_scope", None)`；缺失则 `_scope_from` 返回 `(None, None)`，主动拆条退回全局/默认配置。**必须保留**。
   - `send_reply_segments`（:1831）— `utils/humanize_delivery.py:54` `getattr(connector, "send_reply_segments", None)`；`segment_sender` 返回 None 时 `send_proactive_segmented_result` 整体返回 None，主动拆条链不启用。**必须保留**。

4. **context_token 缓存链：`_get_context_token` + 三件套**
   - 入站写（:1889/:1893）、构造载入（:905）、出站 8 处回传；属 iLink 协议上下文延续能力，非装饰性状态。保留。

5. **分段回复回执同源：`send_reply_segments_result`**
   - 入站 `publish:2106` 读 `result.accepted`（完整度）与 `result.accepted_text`（受理前缀），与 `agent_msg` 事件记账同源；包装器 `send_reply_segments` 只取文本。保留。

6. **入站配额闸门：`_inbound_quota_allow`**
   - `_handle_message:1853` 在消息类型过滤后、幂等认领与 peer 锁之前快速失败；per-owner 日界进程内计数，无主通道（`owner_user_id is None`）不干预。保留。

## ⑥ 行为契约草案（可直接翻译 pytest）

1. **`login`**：先用现有 `self.token` 探测（`_get_updates` timeout=5），`ret/errcode` 非 -14 即置 `AUTH_STATE_CONNECTED` 返回 True；无效则清空 token，回落保存凭证探测（timeout=3）；`interactive=False` 且无可用 token/凭证时返回 False，不生成二维码；扫码 `confirmed` 后落 credentials、`sync_login_binding` 回填绑定、置 CONNECTED；二维码过期按 `QR_MAX_REFRESHES` 刷新，超时置 IDLE / `reason=qr_login_timeout` 返回 False。
2. **`run`**：`owner_user_id is None` 时挂到全局 `_connector`；`interactive` 取 `allow_interactive_login`（getattr 兜底 False）；login 失败按终态 / DISABLED / 非交互 needs_reauth / 降级四分支处理，owner 通道降级时回收 registry；成功后幂等启动一次 `_outbox_thread`，再进入 `_poll_loop`；终态退出保留 needs_reauth 状态。
3. **`_poll_loop`**：循环至 `_stop`；控制面 `desired=="disabled"` 时 release presence + disconnect 并自停；-14 会话错误按 `MAX_AUTH_FAILURES` 累计，未达阈按退避倍数重试，达阈走 `_auto_reauth`，再失败进 needs_reauth 并 break；连续失败达 `MAX_CONSECUTIVE_FAILURES` 走 `BACKOFF_DELAY`，否则 `RETRY_DELAY`；每条消息提交 `_msg_executor` 并挂 `_log_msg_task_failure` 失败回调。
4. **context_token 缓存**：`_get_context_token` 按 `_CONTEXT_TOKENS_TTL`(86400s) 判活，dict 取 `token`、裸 str 直返，过期返回 `""`；`_load_context_tokens` 构造期只载入存活条目，跳过过期/无效；`_save_context_tokens` 持 `_state_lock` 快照后 `_atomic_write_json`，异常只记 warning 不抛；`_cleanup_context_tokens` 持锁删过期条目，仅在有删除时回写。
5. **`_peer_lock`**：以 `session_key` 为键，`_state_lock` 内 `setdefault` 返回/创建 `threading.RLock`；同一 peer 的出站发送与入站处理经此锁串行化。
6. **`_drain_outbox`**：单轮最多认领 8 条；无 text/peer → `complete_send(ok=False, reason="no_target")`；无 token → `requeue_send(channel_offline)`；`proactive_voice` 在 `_peer_lock` 内合成并 `send_voice_clip_to`；`proactive/important_date/manual/reminder` 走 `direct_send_proactive_result`（reminder 按 accepted_any 判，其余按 complete 判）；其余 `send_text`；终态 `complete_send` 回写 `accepted_text`，异常分支只记 debug/warning 不炸线程。
7. **humanize 作用域与上限**：`humanize_scope` 返回 `(session_key, character_id)`，角色 id 经 `resolve_character_id` 解析，异常回落 `"default"`；`_humanize_for` 经 `read_humanize(user_key, character_id)` 读快照；`_split_cap_for` 取 `cfg.max_segments`，异常回落 `_SPLIT_MAX_SEGMENTS`；允许传入已读 `humanize` 以免重复读配置。
8. **分段回复与入站配额**：`send_reply_segments_result` 先过 `_auth_send_blocked("回复")` 闸门（needs_reauth / token 窗口死亡两类 reason）；`Speaker().express` 按 session_key/character_id/`max_segments` 拆条，空段返回 `accepted=False, reason="empty_text"`；逐段 `_send_text`，段间按 `_segment_delay` 延时；任一段失败即返回已受理前缀 + 错误 reason，全成才 `accepted=True`；`send_reply_segments` 仅回 `accepted_text`。`_inbound_quota_allow` 按本地日期滚动重置计数，达 `_inbound_daily_limit`(500) 返回 False，计数与日界读写在 `_state_lock` 内。

## ⑦ 阻塞 / 风险

- **R1（同名混淆风险）**：仓内 `_character_id_for`（本类方法，:1750）与 `_character_id_for_session`（`api/run_api.py:88`、`shisi/vital_signs/vital_engine.py:35`）是各自模块内的独立函数，前缀相似但无调用关系；审计、改名、写测试必须按模块路径区分，勿把后者引用记到本方法头上。
- **R2（联动评估）**：`_peer_lock` / `humanize_scope` / `send_reply_segments` 三条 getattr 契约的调用方集中在 `utils/humanize_delivery.py:30/:54/:65`；今后裁剪、改名或挪走任一方法前，必须连同该文件一并评估，否则主动拆条与逐 peer 串行化静默退化（不报错）。
- **R3（历史文档行号失效）**：`aoci.code.txt`、`docs/verification/2026-09-21-*`、旧 `LOG.md` 中引用的行号与"零调用"结论已被 HEAD 推翻（典型：`_cleanup_context_tokens` 旧快照零调用，HEAD :1889 已接线）；本卡一切裁决以 HEAD `e128297` 代码实况为准。
- **R4（outbox 依赖邻片）**：`_drain_outbox` 的语音分支依赖 `utils.proactive_voice_delivery` 与控制面 `runtime_plane` 的认领/续期/完成原语；若后续裁剪控制面队列，需连同本方法的三类出口一并评估，不可单独删 outbox 线程。
- 阻塞项：无。
