# W5 契约卡片 — wechat_connector.py 入站消息 / 媒体预处理 / 语音 ASR / 识图 / 状态与收尾分片（1801–2401）

> 审计基线：worktree `D:\Desktop\ai-girlfriend-refactor`，分支 `wt/refactor-legacy-wechat`，HEAD `e128297`。
> 审计方式：只读源码；grep 排除 `data/archive/`、`大创赛报名以及后期发展/`、`node_modules/`、`frontend/node_modules/`、`.git/`、`backups/`。
> 裁决口径：本分片是线上消息接收主链，正常路径必然被调用的方法（即便只有一个调用点）一律保留并写明调用点；"可删"必须带 grep 证据（模式 + 命中数 + 结论），显式覆盖 `__all__`、getattr/hasattr 字符串、字符串动态 import、try/except ImportError 四类隐形引用，另查 `setattr(`、`self.名(`、`getattr(self`、测试目录。
> 邻卡：W1（解析/状态/拆条域 1–518）、W2（API 层模块函数 519–849）、W3（类实例状态与出站发送 850–1282）、W4（登录/轮询/出箱/拟人/分段/配额 1281–1835）。

## ① 文件元信息

| 项 | 内容 |
|----|------|
| 文件路径 | `wechat_direct/wechat_connector.py` |
| 文件总行数 | 实测 2401 行（`Get-Content` 口径；邻卡登记 2397，差 4 行疑为空行/换行计数差异，切割前复核行号漂移） |
| 分片边界说明 | 任务书分片 1801–2401；其中 1801–1834 为 W4 尾段（`send_reply_segments_result` 尾部 / `send_reply_segments`），1835–1844 为 W4 `_inbound_quota_allow`；W5 符号实体自 :1845 `_handle_message` 起至 :2401 `stop` 止。 |
| 在生产导入链中的位置 | 包级出口 `wechat_direct/__init__.py:1` 导入 `WeChatConnector / get_connector / get_wechat_state` 并列 `__all__`（:3）；`main.py:160` 控制台模式 import；`wechat_direct/connector_registry.py:55` import `WeChatConnector`、:185 `from wechat_direct import wechat_connector as wc`；`api/deps.py:67` 取 `get_connector()`。W5 方法本身不被按名 import，全部经 `WeChatConnector` 实例触达。 |
| 本分片职责一句话 | 入站消息接收主链（类型过滤 / 配额 / 去重 / 平面认领 / peer 锁串行化）、入站媒体预处理（图片下载 / 附件构建 / 视觉描述、语音下载 / ASR 转录 / 不支持类型兜底话术）、agent_core 事件影子写、编排回调（reply / typing sender）、回复与语音投递、通道状态查询与生命周期收尾。 |

## ② 本分片符号表

> 引用数 = 全仓 distinct `file:line` 引用点；分列：**类内自调**（`self.名` / 提交执行器）、**类外实例调用**、**getattr/hasattr 隐形引用**。审计基准 HEAD `e128297`。

| 符号名 | 类型 | 起始行 | 行数 | 全仓引用点（file:line） | 引用数 |
|--------|------|--------|------|--------------------------|--------|
| `_handle_message` | 实例方法 | 1845 | 66（1845–1910） | 类内自调：`wechat_connector.py:1570`（`_poll_loop` 内 `self._msg_executor.submit(self._handle_message, raw_msg)`）、:1900（锁内委托 `self._handle_message_serial(...)`）；类外 0；getattr 0；动态 import 0；tests 0 | 2（全类内） |
| `_handle_message_serial` | 实例方法 | 1911 | 338（1911–2248） | 类内自调：:1900；类外 0；getattr 0；动态 import 0；tests 0 | 1（全类内） |
| `_download_media` | 实例方法 | 2249 | 24（2249–2272） | 类内自调：:1954（图片分支下载）、:2283（语音分支下载）；类外 0；getattr 0；tests 0 | 2（全类内） |
| `_voice_asr_available` | 实例方法 | 2273 | 3（2273–2275） | 类内自调：:2277（`_voice_media_to_text` 前置闸）；类外 0；getattr 0；tests 0 | 1（全类内） |
| `_voice_media_to_text` | 实例方法 | 2276 | 21（2276–2296） | 类内自调：:1941（voice_media 分支）；类外 0；getattr 0；tests 0 | 1（全类内） |
| `_send_media_unsupported_notice` | 实例方法 | 2297 | 15（2297–2311） | 类内自调：:1943（语音不支持）、:1976（图片不可用）、:2021（图片无附件且无文本）；类外 0；getattr 0；tests 0 | 3（全类内） |
| `_record_media_step` | 实例方法 | 2312 | 11（2312–2322） | 类内自调 10 处：:1938、:1951、:1961、:1969、:1974、:1995、:2019、:2280、:2287、:2294；类外 0；getattr 0；tests 0 | 10（全类内） |
| `_image_mode` | 实例方法 | 2323 | 20（2323–2342） | 类内自调：:1947（图片下载前判 mode）、:1983（附件/描述分支判 mode）；类外 0；getattr 0；tests 0 | 2（全类内） |
| `_describe_image` | 实例方法 | 2343 | 16（2343–2358） | 类内自调：:1999（auto/describe 描述分支）；类外 0；getattr 0；tests 0 | 1（全类内） |
| `_transcribe_voice` | 实例方法 | 2359 | 14（2359–2372） | 类内自调：:2009（legacy `voice_data` 转录）、:2290（下载 silk 转录）；类外 0；getattr 0；tests 0 | 2（全类内） |
| `get_status` | 实例方法（公有） | 2373 | 21（2373–2393） | 类内自调：:295（`get_wechat_state` 内 `conn.get_status()`）；类外实例调用：`wechat_direct/connector_registry.py:190`（`_state_for` 聚合 `conn.get_status()`）、`api/routers/wechat_channel_routes.py:216`（通道列表 `conn.get_status().get("connected", True)`）；getattr 0 | 3（类内 1 + 类外 2） |
| `stop` | 实例方法（公有） | 2394 | 8（2394–2401） | 类外实例调用：`main.py:192`（`KeyboardInterrupt` 后 `connector.stop()`）、`wechat_direct/connector_registry.py:103`（`disconnect` 内 `conn.stop()`）、`api/routers/chat_routes.py:341`（管理员断开 `conn.stop()`）；类内 0；getattr 0 | 3（全类外） |

## ③ 内部依赖

### 本分片 import 了谁

**模块顶部静态依赖（:1–25，与 W1/W4 共用，本分片直接消费）**
- 标准库：`asyncio`、`base64`、`binascii`、`concurrent.futures`、`json`、`logging`、`os`、`random`、`re`、`threading`、`time`、`uuid`、`OrderedDict`、`suppress`、`dataclass/field`、`Path`、`TYPE_CHECKING/Any`、`quote`；第三方 `requests`。
- 仓内：`utils.humanize_config`（`DELAY_MODES` :22、`MAX_SEGMENTS as _SPLIT_MAX_SEGMENTS` :23）、`utils.local_time.now_local` :24、`wechat_direct.media_upload.DEFAULT_CDN_BASE_URL` :25；`TYPE_CHECKING` 下 `speaker.types.DeliveryResult` :28。

**方法内延迟导入 / 局部调用（精确到行）**

| 位置 | 导入 / 调用 | 用途 |
|------|-------------|------|
| :1925 | `parse_ilink_items`（模块级函数，W1） | 解析 `item_list` → `ParsedMedia` |
| :1938 / :1951 / :1961 / :1969 / :1974 / :1995 / :2019 / :2280 / :2287 / :2294 | `self._record_media_step` | 媒体步骤记账 |
| :1941 | `self._voice_media_to_text` | 下载语音 + ASR 文本 |
| :1947 / :1983 | `self._image_mode` | 图片策略配置解析 |
| :1954 / :2283 | `self._download_media` | 媒体二进制下载 |
| :1985 | `from multimodal.image_attachment import build_attachments` | 图片附件构建 |
| :1999 | `self._describe_image` | 视觉描述注入 |
| :2009 / :2290 | `self._transcribe_voice` | ASR 转录 |
| :2026 | `from utils.local_time import now_local` | 消息计数日界 |
| :2034 | `self._merge_session_state` | `messages_today` 落盘 |
| :2043 | `import hashlib as _hashlib` | 文本指纹 |
| :2045 / :2046 / :2079 / :2113 | `from agent_core import events as _ac_events` | 入站/回复影子事件记账 |
| :2046 | `from agent_core import threads as _ac_threads` | 会话线程打开 |
| :2077 | `from agent_core import commitment_gate as _ac_gate_mod` | 承诺关闭判定 |
| :2078 | `from agent_core import commitments as _ac_commitments` | 承诺关闭入账 |
| :2080 | `from utils.speaker_switches import speaker_proactive_enabled as _ac_speaker_on` | 主动开关闸门 |
| :2106 | `self.send_reply_segments_result` | 回执受理结果（W4） |
| :2110 | `self._split_cap_for` | 拆条上限（W4） |
| :2135 | `self.send_typing` | typing 状态提示（W3） |
| :2137 | `_call_user_manager`（模块级函数，W2） | 编排回调桥接 |
| :2148 / :2183 / :2301 | `from utils.fallback_lines import get_fallback_line` | 兜底话术 |
| :2149 / :2184 / :2302 | `from utils.reply_mode import read_reply_mode` | 回复模式配置 |
| :2150 / :2186 / :2303 | `self.humanize_scope` | 拟人作用域解析（W4） |
| :2160 | `_send_text`（模块级函数，W2） | 异常兜底通知 |
| :2162 | `self._get_context_token` | 出站回传 context_token（W4） |
| :2210 | `from voice.audio_result import coerce_voice_payload` | 语音结果归一 |
| :2213 | `self.send_voice_clip` | 语音投递（W3） |
| :2274 / :2363 | `_read_voice_asr_config`（模块级函数，W1） | ASR 配置读取 |
| :2309 | `self.send_reply_segments` | 兜底话术分段发送（W4） |
| :2314 | `from shisi.agent_plane.event_ledger import default_ledger` | 媒体步骤账本 |
| :2328 | `import yaml` | 图片配置解析 |
| :2345 | `from multimodal.multimodal_processor import VisionHandler` | 视觉理解 |
| :2361 | `from multimodal.multimodal_processor import ASRHandler` | 语音识别 |

**邻片被调面（非本分片定义，仅登记契约）**：`_plane`（:70）、`_session_key`（:920）、`_peer_lock`（:1636）、`_state_lock`（:902）、`_received_msgs`（:903）、`_context_tokens`（:904）、`_last_user_id`（:907）、`scanner_wxid`（:908）、`_msg_executor`（:909）、`_messages_today`（:913）、`_last_day`（:914）、`_last_activity`（:915）、`_reconnect_attempts`（:916）、`_inbound_daily_limit/_date/_count`（:917–919）、`_auth_send_blocked`（:956）、`_set_auth_state`（:937）、`_terminal_state`（:900）、`auth_state/auth_failures/reauth_attempts/reauth_required_at/last_error/token/bot_id/started_at/owner_user_id/slot`（构造态，W3）。

### 被谁 import（精确到 file:line）

- `wechat_direct/__init__.py:1` — `from .wechat_connector import WeChatConnector, get_connector, get_wechat_state`（包级出口）。
- `wechat_direct/connector_registry.py:55` — `from wechat_direct.wechat_connector import WeChatConnector`；:185 — `from wechat_direct import wechat_connector as wc`。
- `main.py:160` — `from wechat_direct import WeChatConnector, channel_paths`（控制台模式装配）。
- `api/deps.py:67` — `from wechat_direct import get_connector`。
- 符号级 import（均不触达 W5 方法）：`api/routers/chat_routes.py:348/:366/:386`、`api/routers/misc_routes.py:99/:525`（`get_wechat_state`）；`api/routers/wechat_channel_routes.py:108/:139`（`load_session_qrcode`）、:222（`token_window_state`）；`proactive/scheduler.py:1464`（`token_window_state`）；`speaker/speaker.py:68`（`split_reply_for_wechat`）；`utils/humanize_delivery.py:61-64`（`_speaker_reply_hard_limit, split_reply_for_wechat`）；`utils/proactive_voice_delivery.py:203/:215`（`voice_send_blocked, send_voice_clip_to`）。

### 四类隐形引用排查结论

| 类别 | 证据 | 结论 |
|------|------|------|
| `__all__` re-export | `wechat_direct/__init__.py:3` 仅列 `WeChatConnector / get_connector / get_wechat_state`；W5 全部方法不进包级 `__all__`，无模块级方法白名单 | 无经包名再导出的隐形引用 |
| `getattr(obj, "名")` / `hasattr` 字符串 | 全仓 `getattr(`/`hasattr(` 扫描：作用于本类实例的跨模块字符串仅 `utils/humanize_delivery.py:30`（`humanize_scope`）、:54（`send_reply_segments`）、:65（`_peer_lock`）、:66（`_session_key`），均属 W3/W4 契约；本文件内省 :2324（`_image_cfg`）、:2346（`_vision_handler`）、:2362（`_asr_handler`）读取的是懒加载缓存属性，不是方法名；**无一处字符串取 W5 方法名** | 无内省回访 |
| 字符串动态 import（`importlib` / `__import__`） | 仓内 `__import__` 仅 `tools/builtin/profile_agent_tools.py:555`（asyncio）；`importlib.util` 仅 `persona_extractor/web_enricher.py:322`（crawl4ai 探测）；无一处以字符串加载 `wechat_connector` 或其方法；模块内全部为函数内 `from … import` 普通延迟导入 | 无动态导入 |
| `try/except ImportError` 兜底 | 本分片导入站点无 ImportError 兜底；`api/run_api.py:352/:385` 兜底的是 `scripts.migrate_legacy_wechat_channel`（已归档迁移脚本），其余 `except ImportError` 站点均为第三方库降级；无一处包裹 `wechat_connector` 导入 | 无降级兜底掩盖 |
| 补充：`setattr(` / `self.名(` / `getattr(self` | `setattr(` 全仓无一处写 W5 方法名（命中均为画像/实体属性）；`self.名(` 点号调用已并入 §② 引用点；`getattr(self` 仅 :1425/:1461/:2324/:2346/:2362 五处旗标/缓存属性，非方法名 | 无动态属性回填 |
| 测试引用 | `tests/`（现役 `tests/rules/`）全量 grep W5 符号名：0 命中 | 现役规则测试不约束本分片行为 |

## ④ 可删候选

> 裁决：本分片 12 个符号全部落在生产入站主链 / 状态面 / 生命周期收尾链上，**无高置信零引用可删符号**。下表为"低引用观察项"——内部链活，不可独立删除；仅在配套重构时一并评估。三条重点核查结论见 §④-A/④-B/④-C。

| # | 符号 | 行号区间 | 行数 | 零引用 / 存活证据 | 置信度 |
|---|------|----------|------|-------------------|--------|
| 1 | `_voice_asr_available` | 2273–2275 | 3 | 外部 0、getattr 0、动态 import 0、tests 0；唯一 caller :2277（`_voice_media_to_text` 下载前前置闸）。非死代码：它在下载媒体前判 ASR 可用性，避免不可用时空跑下载；ASRHandler 内部另有同名 `_enabled/_api_base` 重复判定，属双轨检查，非死码。 | 低（重构观察项：可把闸判定内联进 `_voice_media_to_text`，不可独立删） |
| 2 | `_describe_image` | 2343–2358 | 16 | 外部 0；唯一 caller :1999（`mode in ("auto","describe")` 描述注入分支）。非死代码：auto 未配 vision_model 或 direct 失败时的兜底视觉路径；`VisionHandler` 经 orchestrator `components.llm` 取网关，缺 llm 时返回占位空描述。 | 低（随图片策略重构评估；不可独立删） |
| 3 | `_voice_media_to_text` | 2276–2296 | 21 | 外部 0；唯一 caller :1941（`parsed.voice_media is not None` 分支）。非死代码：下载 silk → base64 → ASR 的完整语音入站分支，三失败分支均记 media_step 并回兜底话术。 | 低（不可独立删） |
| 4 | `_image_mode` | 2323–2342 | 20 | 外部 0；caller :1947、:1983。非死代码：图片模式 / vision_model / max_bytes 三处下游判据（直传/描述/超限/占位）都来自它；配置缓存 `_image_cfg` 复用。 | 低（不可独立删） |
| 5 | `_send_media_unsupported_notice` | 2297–2311 | 15 | 外部 0；caller :1943、:1976、:2021 三个活触发点（见 §④-B）。非死代码：不支持类型时向用户回兜底话术，属入站主链的用户可感知回执。 | 低（不可独立删） |

### ④-A 识图支路触发条件：是否只在图片消息进来时才走

**是。** 证据（HEAD `e128297`）：
- `_image_mode` 两处调用点：:1947 位于 `if parsed.image_payload is not None:`（:1946）块内；:1983 位于 `if image_data:`（:1982）块内。
- `_describe_image` 唯一调用点 :1999，位于 `elif mode in ("auto", "describe"):`（:1998）分支，前置条件 `image_data` 非空且未走直传附件分支。
- 文本消息（`text` 有值、无图片/语音媒体）在 :1978/:2008 前后即分流，不进入识图支路。
- 结论：识图支路仅由入站图片报文（`image_payload` / `legacy_image_data`）触发，文本/语音路径不触达；无"图片消息未到也走识图"的旁路。

### ④-B `_send_media_unsupported_notice` 是否仍有触发点

**有，三个活触发点均在入站主链条件分支上：**
- :1943 — `voice_media` 下载/ASR 后文本为空（`voice_unsupported`），回语音不支持话术并 return。
- :1976 — 图片报文下载后无可用图片（`no_usable_image`），回图片不支持话术并 return。
- :2021 — 图片无附件且无文本（`no_usable_image`），回兜底话术并 return。
- 方法内部：`get_fallback_line` 失败 → 静默跳过；`send_reply_segments` 异常 → 记 warning 不抛。触发点非死码。

### ④-C `_record_media_step` 是否真在记录

**真在记录，非空壳方法。** 证据：
- 10 个调用点（§②）覆盖语音 inline 文本、图片 mode_off/超限/下载失败/不可用、图片直传、语音不可用（三分支）、图片不可用。
- 写入目标：`shisi/agent_plane/event_ledger.py:135` `EventLedger.append(*, session_key, event_type, character_id="", turn_id="", reply_id="", actor="system", payload=…)`；:2315–2319 传 `event_type="media_step"`、`actor="wechat_connector"`、`payload={"step": step, **meta}`，签名匹配；`default_ledger()` :341。
- 异常仅记 debug（:2321），不影响主链。

### ④-D 图片整链可否整链删除

**不可整链删。** 分层结论：
- **入站图片接收链（本分片）**：`parsed.image_payload` 下载（:1954）→ 附件构建（:1985–1990）→ 直传 LLM（:1989）或描述注入（:1999），是入站多模态主链的一部分；图片报文（msg_type 3 / item_type 2）经 :1847 类型过滤放行后必然可能走到。按"消息主链宁可保守"口径保留。
- **出站图片死链（邻卡已裁决）**：W3 `send_image`（1228–1256）+ W2 模块级 `_send_image_message`（781–800）已判高置信零调用；该链与入站图片接收链相互独立，删除出站死链时勿误伤入站下载/附件构建。
- 无"整链可删"的 W5 符号簇；W5 侧可删总行数：**0**（观察项 5 条共 75 行均不可独立删）。

### 低引用但非死代码（观察项汇总，不可删）

| 符号 | 存活证据 |
|------|----------|
| `_handle_message` | :1570 执行器提交，入站消息唯一入口；类型过滤/配额/去重/平面认领/peer 锁串行化 |
| `_handle_message_serial` | :1900 锁内委托；媒体预处理 + 编排回调 + 回复/语音投递主体 |
| `_download_media` | :1954 图片、:2283 语音；媒体二进制唯一下载器 |
| `_transcribe_voice` | :2009 legacy voice_data、:2290 下载 silk；两条语音转录路径 |
| `_record_media_step` | 10 处记账，落 event_ledger 表 |

## ⑤ 必须保留（生产调用链证据）

1. **入站消息主链：`_handle_message` → `_handle_message_serial`**
   - 入口证据：`_poll_loop` :1570 `self._msg_executor.submit(self._handle_message, raw_msg)`，失败回调 `_log_msg_task_failure`（:1571）；`_handle_message` :1900 在 `_peer_lock(_session_key(from_user))` 内委托 `_handle_message_serial`。
   - 链内职责：消息类型过滤（:1847）→ owner 配额（:1853）→ 控制面 `inbound_claim` 去重（:1867）/ 进程内 `_received_msgs` 去重（:1884）→ context_token 清理落盘（:1889–1893）→ peer 锁串行化 → `inbound_release`/`inbound_done`（:1904/:1908）。
   - `_handle_message_serial` 内编排链：:2137 `_call_user_manager(..., reply_sender=publish, typing_sender=typing_hook)`，`publish` 闭包 :2106 经 `send_reply_segments_result` 回执；语音结果 :2213 `send_voice_clip` 投递。仓内无第二套入站消息接收/编排实现。

2. **`get_status`：通道状态面查询点（3 个，含上游链路）**
   - 类内：:295 `get_wechat_state` → `conn.get_status()`。
   - 类外：`connector_registry.py:190` `_state_for` 聚合 `conn.get_status()`；`api/routers/wechat_channel_routes.py:216` 通道列表按 `connected` 判定。
   - 上游消费：`registry.primary_status`（:169）→ `status_for_user` → `_state_for`；`chat_routes.py:351/:370/:395`、`misc_routes.py:100/:526` 经 `get_wechat_state` 读状态。返回字典字段（connected/auth_state/messages_today/uptime_seconds 等）被状态面直接消费，删改字段会静默缺键。

3. **`stop`：生命周期收尾（3 个调用点，三类场景）**
   - `main.py:192` — 控制台 `KeyboardInterrupt` 中断后 `connector.stop()`。
   - `connector_registry.py:103` — `disconnect(user_id, slot)` 内 `conn.stop()`（控制面断开/用户解绑）。
   - `api/routers/chat_routes.py:341` — 管理员断开通道 `conn.stop()`。
   - 方法体：置 `_stop=True`、`_stop_reason` 缺省 DISABLED、`_msg_executor.shutdown(wait=False)`、非终态置 DISABLED。registry :223/:243 另经 getattr 读 `_stop`/`_terminal_state` 做终态回收判定。

4. **媒体 / ASR 预处理链（正常路径可达，整体保留）**
   - `_download_media`：图片/语音二进制唯一下载器，含 AES 解密（:2263）。
   - `_voice_media_to_text` / `_voice_asr_available` / `_transcribe_voice`：语音入站下载 + ASR 转录双路径。
   - `_image_mode` / `_describe_image`：图片策略解析与视觉描述兜底。
   - `_send_media_unsupported_notice`：不支持类型用户回执；`_record_media_step`：媒体步骤账本。
   - 上述符号虽类外零引用，但均为入站主链条件分支上的活节点；无替代实现，不可独立删。

## ⑥ 行为契约草案（可直接翻译成 pytest）

1. **`_handle_message`**：仅放行 `message_type ∈ {1,3,34}`；owner 非空先过 `_inbound_quota_allow`；控制面可用时 `inbound_claim` 去重（重复/未认领即 return，claim 异常按已认领放行），否则进程内 `_received_msgs` 去重并按 `_RECEIVED_MSGS_MAX` 淘汰；清理并落盘 context_token；`from_user` 为空直接 return；`_peer_lock` 内交 `_handle_message_serial`；异常时 `inbound_release`，正常完成后 `inbound_done`，异常不吞（向上抛）。
2. **`_handle_message_serial`**：owner 非空且 `scanner_wxid` 非空时，非扫码人拒绝（缺 scanner id 记 error 并 fail-open 放行）；文本/语音/图片三路解析；语音 inline text 优先，否则 voice_media 下载 ASR，legacy voice_data 转录；图片按 mode 直传附件或描述注入；无文本/语音/图片静默返回；`messages_today` 按本地日界重置；`_call_user_manager` 注入 `reply_sender=publish`（重复回执只取已受理文本）与 `typing_sender=typing_hook`；编排异常回退兜底话术并按 provider/API Key 关键词追加配置提示；空回复回落兜底；语音结果经 `send_voice_clip` 投递，voice_only 失败回落文本 publish。
3. **`_download_media`**：ref 为空或无 `full_url`/`encrypt_query_param` → None；优先 `full_url`，否则 CDN 基址拼 `encrypted_query_param`（`quote(safe="")`）；`aes_key` 存在则 `_aes_ecb_decrypt`；请求/解密异常 → None，不抛。
4. **`_voice_asr_available` / `_voice_media_to_text`**：`_voice_asr_available` 返回 `enabled and api_base` 双真；`_voice_media_to_text` 在 ASR 不可用 / 下载失败 / ASR 空文本三分支记 `voice_unavailable` media_step 并返回 ""，成功返回 ASR 文本。
5. **`_send_media_unsupported_notice`**：兜底话术获取失败 → 静默跳过；`send_reply_segments` 发送异常记 warning，不抛。
6. **`_record_media_step`**：向 `default_ledger().append(session_key=…, event_type="media_step", actor="wechat_connector", payload={"step": step, **meta})` 写账本；任何异常只记 debug，不抛。
7. **`_image_mode` / `_describe_image` / `_transcribe_voice`**：`_image_mode` 缓存 `_image_cfg`，解析 `config/system.yaml` 的 `multimodal.image` 段，回落 `("auto", "", 5242880)`，返回 `(mode, vision_model, max_bytes)`；`_describe_image` 异常返回 ""，描述以 `[收到一张图片` 开头 → ""；`_transcribe_voice` 异常返回 ""，转录以 `[语音消息` 开头 → ""。
8. **`get_status` / `stop`**：`get_status` 跨日重置 `messages_today`，`connected = bool(token) and auth_state ∉ {DEGRADED, NEEDS_REAUTH, DISABLED}`，返回 `auth_state/auth_failures/reauth_attempts/reauth_required_at/last_error/uptime_seconds/bot_id/last_activity/messages_today/reconnect_attempts`；`stop`：置 `_stop=True`，`_stop_reason` 缺省 DISABLED，`_msg_executor.shutdown(wait=False)`，非终态置 DISABLED。

## ⑦ 阻塞 / 风险

- **R1（单方法职责混合，拆分风险）**：`_handle_message_serial` 338 行，混合媒体预处理、agent_core 影子写、承诺关闭、编排回调、回复/语音投递多条职责；后续拆分必须保留 `publish` 闭包回执与语音投递两条路径，勿把首条回复的 `send_reply_segments_result` 回执与语音-only 回落逻辑割裂。
- **R2（后端配置依赖，链路在但运行时可用性受控）**：`voice.asr.enabled` 默认 `false`（`config/system.yaml:138`），语音消息默认走 unsupported 兜底；`VisionHandler` 依赖 orchestrator `components.llm`，缺 llm 时描述为空。删改前须区分"代码链路存在"与"后端配置可用"，不可据配置关闭反推代码死码。
- **R3（入站/出站图片链勿误删）**：W3/W2 已判出站图片（`send_image` / `_send_image_message`）零调用；入站图片下载/附件/描述链是独立活链，清理出站死链时连带评估，禁止按"图片出站未接线"一并删入站分支。
- **R4（账本联动）**：`_record_media_step` 落 `event_ledger` 表；若后续裁剪 agent_plane 账本，需连带评估本方法的记账调用点。
- **R5（测试覆盖缺口）**：现役 `tests/rules/` 0 引用 W5 符号（基线 12 passed 不覆盖本分片）；入站去重、peer 串行化、不支持类型回执、状态字段缺键等行为目前无契约测试守护。
- **R6（行号漂移）**：文件实测 2401 行，邻卡登记 2397；切割/引用行号前复核 HEAD 实况。
- 阻塞项：无。
