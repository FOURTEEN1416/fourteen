# W1 契约卡 — wechat_direct.wechat_connector 解析/状态/拆条/节奏域（第 1–518 行）

> 审计基线：worktree `D:\Desktop\ai-girlfriend-refactor`，分支 `wt/refactor-legacy-wechat`，HEAD `e128297`。
> 审计方式：只读源码；grep 排除 `data/archive/`、`大创赛报名以及后期发展/`、`node_modules/`、`frontend/node_modules/`、`.git/`、`backups/`、`docs/`、`frontend/`。
> 交叉基线：`docs/refactor-2026-12/DEPGRAPH.md` §2；同文件 519–849（凭证/二维码/iLink HTTP 调用层）归 W2 卡（`W2-wechat-api-layer.md`），本卡不重复裁决。
> 跨分片归属：顶层 def/class（含类内 def 取起始行）落在本分片区间者归本分片；519 行及以后的符号仅在 §③ 记依赖关系。

---

## ① 文件元信息

| 项 | 值 |
|----|----|
| 文件路径 | `wechat_direct/wechat_connector.py` |
| 文件总行数 | 登记 **2397** 行（任务基线口径；`ReadAllLines` 实测 2401，差 4 行未定位，W2 卡同记，落地切割前复核行号漂移） |
| 本分片覆盖行 | 模块头与常量 1–62；解析/解密域 63–166；ASR 配置 167–181；session state 读写 182–252；legacy 文件状态 253–281；入口取连接器/状态 282–299；token 窗口探针 300–352；语音发送闸 353–387；拆条域 388–468；拟人化节奏 469–518 |
| 在生产导入链中的位置 | 包出口 `wechat_direct/__init__.py:1,3` 仅 re-export `WeChatConnector / get_connector / get_wechat_state`；本分片其余模块级私有/函数**不进入包出口**，经符号级 `from wechat_direct.wechat_connector import …` 被 API 层、speaker、proactive 语音投递、registry 引用（逐点见 §②§⑤） |
| 本分片职责（一句话） | 负责 iLink 入站报文解析（文本/图片/语音/AES 解密）、多用户 session 状态与 legacy 全局文件状态读写、token 存活窗口探针与语音发送前置闸、出站回复拆条与分段拟人化间隔节奏，是入站解析与出站拆条的规则核心 |

## ② 本分片符号表

> 「外部引用点」= 仓内非 `wechat_connector.py` 的 distinct `file:line`；「内部引用点」= 本文件实际调用行（定义行除外）。
> 引用数口径：外部命中数；内部活口另注。

| 符号名 | 类型 | 起始行 | 行数 | 内部引用点（file:line） | 外部引用点（file:line） | 外部引用数 |
|--------|------|--------|------|--------------------------|--------------------------|------------|
| `logger` | 模块常量 | 29 | 1 | 本文件全片 logger 调用 | 无 | 0 |
| `DEFAULT_BASE_URL` | 模块常量 | 30 | 1 | :570,575（W2 域调用） | 无 | 0 |
| `MEDIA_DOWNLOAD_TIMEOUT_S` | 模块常量 | 31 | 1 | :2249（下载默认超时） | 无 | 0 |
| `QR_LOGIN_TIMEOUT_S` | 模块常量 | 32 | 1 | :1351 | 无 | 0 |
| `QR_MAX_REFRESHES` | 模块常量 | 33 | 1 | :1368,1371 | 无 | 0 |
| `QR_POLL_INTERVAL` | 模块常量 | 34 | 1 | :1416 | 无 | 0 |
| `AUTH_STATE_IDLE` | 模块常量 | 35 | 1 | :895,1419,1474 | 无 | 0 |
| `AUTH_STATE_CONNECTING` | 模块常量 | 36 | 1 | :1426 | 无 | 0 |
| `AUTH_STATE_CONNECTED` | 模块常量 | 37 | 1 | :945,1039,1297,1332,1410,1454,1559,1561 | 无 | 0 |
| `AUTH_STATE_DEGRADED` | 模块常量 | 38 | 1 | :1021,1438,1522,2382 | 无 | 0 |
| `AUTH_STATE_NEEDS_REAUTH` | 模块常量 | 39 | 1 | :314,353,957,1053,1060,1061,1069,1084,1778,2382 | 无 | 0 |
| `AUTH_STATE_DISABLED` | 模块常量 | 40 | 1 | :353,1432,1433,1474,1545,2382,2396,2400 | 无 | 0 |
| `AUTH_STATES` | 模块常量 | 41 | 10 | :939（`_set_auth_state` 合法性校验） | 无 | 0 |
| `MAX_AUTH_FAILURES` | 模块常量 | 51 | 1 | :1528,1531 | 无 | 0 |
| `MAX_REAUTH_ROUNDS` | 模块常量 | 52 | 1 | :1022,1034,1043 | 无 | 0 |
| `REAUTH_BACKOFF_S` | 模块常量 | 53 | 1 | :1025 | 无 | 0 |
| `LONG_POLL_TIMEOUT` | 模块常量 | 54 | 1 | :622（W2 域 `_get_updates` 默认超时） | 无 | 0 |
| `MAX_CONSECUTIVE_FAILURES` | 模块常量 | 55 | 1 | :1511,1513,1553,1577 | 无 | 0 |
| `RETRY_DELAY` | 模块常量 | 56 | 1 | :1516,1532,1534,1556,1580 | 无 | 0 |
| `BACKOFF_DELAY` | 模块常量 | 57 | 1 | :1514,1554,1578 | 无 | 0 |
| `_RECEIVED_MSGS_MAX` | 模块常量 | 58 | 1 | :1887（去重 deque 上限） | 无 | 0 |
| `_CONTEXT_TOKENS_TTL` | 模块常量 | 59 | 1 | :309,344,1588,1606,1628 | 无 | 0 |
| `_INBOUND_DAILY_LIMIT` | 模块常量 | 60 | 1 | :917,1841 | 无 | 0 |
| `_STATE_FILE` | 模块常量 | 61 | 1 | :255,256,273,879 | 无 | 0 |
| `_FILE_STATE_LOCK` | 模块常量 | 62 | 1 | :214,219,272,277 | 无 | 0 |
| `_atomic_write_json` | 模块函数 | 63 | 7 | :215,273,1620 | 无 | 0 |
| `_plane` | 模块函数 | 70 | 7 | :1480,1640,1862（控制面兜底桥接） | 无 | 0 |
| `MediaRef` | dataclass | 77 | 5 | :137,150,2249,2276 | 无 | 0 |
| `ParsedMedia` | dataclass | 82 | 9 | :123,124 | 无 | 0 |
| `_parse_aes_key` | 模块函数 | 91 | 20 | :140,153 | 无 | 0 |
| `_aes_ecb_decrypt` | 模块函数 | 111 | 12 | :2263 | 无 | 0 |
| `parse_ilink_items` | 模块函数 | 123 | 44 | :1925（入站消息主链） | 无 | 0 |
| `_read_voice_asr_config` | 模块函数 | 167 | 15 | :2274,2363 | 无 | 0 |
| `load_session_state` | 模块函数 | 182 | 25 | :220,312,367 | `wechat_direct/connector_registry.py:186` | 1 |
| `save_session_state` | 模块函数 | 207 | 11 | :222（经 `update_session_state` 内部闭环） | 无 | 0 |
| `update_session_state` | 模块函数 | 218 | 6 | :930（`_merge_session_state` 内） | 无 | 0 |
| `save_session_qrcode` | 模块函数 | 224 | 18 | :934（`_save_local_qr` 内） | 无 | 0 |
| `load_session_qrcode` | 模块函数 | 242 | 11 | 无内部调用 | `api/routers/wechat_channel_routes.py:108,110,139,146` | 4 |
| `_load_state` | 模块函数 | 253 | 17 | :278,298,299 | 无（`proactive/ase_engine.py:693,1349`、`proactive/scheduler.py:528,593,2725,2726` 命中的是各自类自有 `_load_state/_save_state`，非本模块函数） | 0 |
| `_save_state` | 模块函数 | 270 | 6 | :280 | 无（同上，proactive 同名自有方法） | 0 |
| `_merge_state` | 模块函数 | 276 | 6 | :931（`_merge_session_state` 内） | 无 | 0 |
| `_connector` | 模块全局变量 | 282 | 1 | :287,292（:1424 赋值，见 §④ 候选 1） | 无 | 0 |
| `get_connector` | 模块函数 | 283 | 5 | 无内部调用 | `api/deps.py:67,68`；`wechat_direct/__init__.py:1,3` | 4 |
| `get_wechat_state` | 模块函数 | 288 | 12 | 无内部调用 | `api/routers/chat_routes.py:348,351,366,370,386,395`；`api/routers/misc_routes.py:99,100,525,526`；`wechat_direct/__init__.py:1,3` | 12 |
| `CREDENTIALS_PATH` | 模块常量 | 300 | 1 | :520,529,875（兜底分支，归 W2 凭证域） | 无 | 0 |
| `CONTEXT_TOKENS_PATH` | 模块常量 | 301 | 3 | :887（`__init__` 兜底路径） | 无 | 0 |
| `_TOKEN_DYING_AGE_HOURS` | 模块常量 | 304 | 1 | :346 | 无 | 0 |
| `token_window_state` | 模块函数 | 305 | 48 | :378,966 | `api/routers/wechat_channel_routes.py:222,223`；`proactive/scheduler.py:1464,1466`；`wechat_direct/connector_registry.py:204` | 5 |
| `_VOICE_DEAD_SESSION_STATES` | 模块常量 | 353 | 1 | :365,371 | 无 | 0 |
| `_VOICE_DEAD_WINDOW_STATES` | 模块常量 | 354 | 1 | :381 | 无 | 0 |
| `voice_send_blocked` | 模块函数 | 355 | 33 | :748,1688 | `utils/proactive_voice_delivery.py:203,204` | 2 |
| `_SPLIT_MAX_CHARS` | 模块常量 | 388 | 1 | :439 | 无 | 0 |
| `_OUTBOX_TICK` | 模块常量 | 389 | 1 | :1748（出箱轮询间隔） | 无 | 0 |
| `_split_overlong_line` | 模块函数 | 390 | 40 | :454（`split_reply_for_wechat` 内） | 无 | 0 |
| `_speaker_reply_hard_limit` | 模块函数 | 430 | 6 | 无内部调用 | `utils/humanize_delivery.py:62,75` | 2 |
| `split_reply_for_wechat` | 模块函数 | 436 | 33 | 无内部调用 | `speaker/speaker.py:68,69`；`utils/humanize_delivery.py:63,72` | 4 |
| `_TIER_PRESET_PER_CHAR_MS` | 模块常量 | 469 | 1 | :514 | 无 | 0 |
| `_TIER_ALIASES` | 模块常量 | 470 | 1 | :475 | 无 | 0 |
| `_DYNAMIC_TIERS` | 模块常量 | 471 | 1 | :472 | 无 | 0 |
| `_KNOWN_TIERS` | 模块常量 | 472 | 1 | :476 | 无 | 0 |
| `_resolve_delay_tier` | 模块函数 | 473 | 4 | :506（`_segment_delay` 内） | 无 | 0 |
| `_is_bracket_segment` | 模块函数 | 477 | 3 | :516（`_segment_delay` 内） | 无 | 0 |
| `is_pure_instruction` | 模块函数 | 480 | 12 | :495（`_segment_delay` 内） | 无 | 0 |
| `_segment_delay` | 模块函数 | 492 | 27 | :1799（`send_reply_segments_result` 分段间隔） | 无 | 0 |

## ③ 内部依赖

### 3.1 本分片 import 了谁

**顶部 import（1–25）**

| 来源 | 符号 | 用途 |
|------|------|------|
| 标准库 | `asyncio`、`base64`、`binascii`、`concurrent.futures`、`json`、`logging`、`os`、`random`、`re`、`threading`、`time`、`uuid`、`OrderedDict`、`suppress`、`dataclass/field`、`Path`、`TYPE_CHECKING/Any`、`quote` | 并发/编解码/状态结构/结构化辅助 |
| 第三方 | `requests` | W2 域 HTTP 底座（顶部导入，本分片解析域不直接发请求） |
| 仓内 | `utils.humanize_config.DELAY_MODES`、`MAX_SEGMENTS as _SPLIT_MAX_SEGMENTS` | 节奏档位集合、拆条段数上限 |
| 仓内 | `utils.local_time.now_local` | 状态时间戳 |
| 仓内 | `wechat_direct.media_upload.DEFAULT_CDN_BASE_URL` | CDN 基址（W2 下载链消费） |

**函数内惰性导入（本分片符号直接依赖）**

| 位置 | 导入 | 用途 |
|------|------|------|
| `_plane` :72 | `proactive.runtime_plane` | 控制面句柄；失败/缺失返回 `None` 降级进程内行为 |
| `_read_voice_asr_config` :169 | `yaml` | 读 `config/system.yaml` 的 `voice.asr` 段 |
| `load_session_state` :183、`save_session_state` :208、`save_session_qrcode` :225、`load_session_qrcode` :243、`token_window_state` :321 | `wechat_direct.channel_paths` | 按 user/slot 解析状态/二维码/token 文件路径 |
| `get_connector` :285、`get_wechat_state` :290 | `wechat_direct.connector_registry.get_registry` | 多用户通道注册表 |
| `_speaker_reply_hard_limit` :432 | `utils.speaker_switches.speaker_reply_enabled` | 硬切开关读取 |
| `is_pure_instruction` :485 | `utils.prompt_sanitize._strip_system_markers` | 剥离系统标记后判空，识别纯指令段 |
| `_segment_delay` :501 | `utils.humanize_config` | 人化配置读取（`read_humanize`） |

### 3.2 被谁 import（仓内反向依赖，精确到 file:line）

| 引用方 | 行 | 取的符号 | 与本分片关系 |
|--------|----|----------|----------------|
| `wechat_direct/__init__.py` | 1, 3 | `WeChatConnector, get_connector, get_wechat_state`（`__all__` 三件套） | 包出口；本分片私有函数均不进出口 |
| `api/deps.py` | 67, 68 | `get_connector` | API 依赖注入取连接器 |
| `api/routers/chat_routes.py` | 348, 366, 386 | `get_wechat_state` | 通道状态查询/状态流订阅 |
| `api/routers/misc_routes.py` | 99, 525 | `get_wechat_state` | 全局状态卡 / 通道清单 |
| `api/routers/wechat_channel_routes.py` | 108, 139 | `load_session_qrcode` | 扫码二维码时效/内容读取 |
| `api/routers/wechat_channel_routes.py` | 222 | `token_window_state` | 通道列表 token 存活探针 |
| `proactive/scheduler.py` | 1464 | `token_window_state` | 主动投递前判活 |
| `wechat_direct/connector_registry.py` | 186 | `load_session_state`（`wc.` 前缀） | 状态聚合 `_state_for` |
| `wechat_direct/connector_registry.py` | 204 | `token_window_state`（`wc.` 前缀） | 状态聚合附带窗口态 |
| `speaker/speaker.py` | 68 | `split_reply_for_wechat` | 回复拆条 |
| `utils/humanize_delivery.py` | 61–64 | `_speaker_reply_hard_limit`、`split_reply_for_wechat` | 主动消息分段受理与预期段数核对 |
| `utils/proactive_voice_delivery.py` | 203 | `voice_send_blocked` | 主动语音前置闸 |
| `wechat_direct/connector_registry.py` | 55 | `WeChatConnector` | 通道注册表实例化（类本体，定义在 :850，属类分片） |

### 3.3 四类隐形引用排查结论（验收要求逐项覆盖）

| 类别 | 扫描模式 | 命中 | 结论 |
|------|----------|------|------|
| `__all__` re-export | `wechat_direct/__init__.py` 全文 | 仅 `WeChatConnector/get_connector/get_wechat_state` | 本分片 0 个模块级函数经包名再导出 |
| `getattr(` / `hasattr(` 字符串 | 全仓 444 处 `getattr(`、191 处 `hasattr(` 逐一比对本分片全部符号名 | 0 处以字符串形式取本分片模块函数/常量；唯一已知隐形契约是 `utils/humanize_delivery.py:65-66` 的 `_peer_lock`、`_session_key`（属类方法域，非本分片，见 §⑦ R2） | 无隐形方法回访 |
| 字符串动态 import（`importlib` / `__import__`） | 全仓 5 个文件 6 处语句（`cache/redis_client.py`、`persona_extractor/web_enricher.py`、`shisi/character/validator.py`、`tools/builtin/profile_agent_tools.py`） | 目标均为 `time/crawl4ai/asyncio`，无 `wechat_connector` | 无动态加载本分片 |
| `try/except ImportError` 兜底 | 全仓 58 处 | 无一处包裹 `wechat_direct.wechat_connector` 导入；`wechat_direct/connector_registry.py:305` 为 `fcntl` 可选 Linux 依赖，与本分片符号无关 | 无半更新部署兜底掩盖的引用 |
| 测试引用 | `tests/` 全量 grep 本分片全部符号 | 0 命中（`tests/rules/test_session_key_contract.py` 仅测 `utils.session_key`） | 现役规则测试不约束本分片行为 |

## ④ 可删候选

> 裁决原则：微信是线上通道，宁可归"观察项"不误杀；"疑似废弃的发送/登录/轮询辅助"必须找到被谁取代的替代实现才可判删，否则列观察项。下列每条附 grep 证据（模式 + 命中 + 结论）。
> 总览：**本分片无高置信零调用符号**；下列 1–3 为 legacy 全局通道残留簇，4–5 为内部活、外部零引用的薄内联候选。

### 候选 1（置信度：中低，观察项）— legacy 全局通道文件状态簇 + 全局连接器回退分支

| 项 | 内容 |
|----|------|
| 符号 / 行号区间 | `_load_state` 253–269、`_save_state` 270–275、`_merge_state` 276–281、`_STATE_FILE` 61、`save_session_state` 207–217、`update_session_state` 218–223、`save_session_qrcode` 224–241、`_merge_session_state`/`_save_local_qr` 的 None-owner 分支（:929–936，类分片记录）、`_connector` 282、`get_connector` 284–287 全局分支、`get_wechat_state` 292–299 全局分支 |
| 零引用证据 | ① `__init__` :863–867 对 `owner_user_id is None` 直接 `raise ValueError`（"遗留全局通道形态已废除"）；② `run()` :1423–1424 的 `if self.owner_user_id is None: _connector = self` 因此不可达；③ `_merge_session_state` :929–931、`_save_local_qr` :933–936 的 `else` 分支（走 legacy 文件/全局 QR）同理不可达；④ `get_connector()` 无参仅读 `_connector`（:287），`get_wechat_state()` 无参仅读 `_connector`/`_load_state()`（:292–299）；⑤ 外部活口仍在：`api/deps.py:68` 无参 `get_connector()`、`api/routers/misc_routes.py:100` 无参 `get_wechat_state()`。四类隐形引用 0（§3.3） |
| 裁决 | 不能独立判删：读取侧两处无参调用仍在触达 legacy 文件兜底；需先改 `deps.py:68` 与 `misc_routes.py:100` 走 registry，再整体清簇。`save_session_state`/`update_session_state`/`save_session_qrcode` 同时承担多用户 per-slot 落盘活口（`connector_registry` 装配链），不可整函数删除。 |

### 候选 2（置信度：低，观察项）— 模块级 `CREDENTIALS_PATH` 旧全局凭证文件兜底

| 项 | 内容 |
|----|------|
| 符号 / 行号区间 | `CREDENTIALS_PATH` :300（`~/.weixin_cow_credentials.json`）；读/写函数 `_load_credentials` :519–527、`_save_credentials` :528–536 归 W2 卡，此处仅记常量兜底链 |
| 零引用证据 | ① `connector_registry.py:76` 装配必传 per-user `credentials_path`；② `__init__` :874–875 仅在 `session_dir` 为空时回落到模块级 `CREDENTIALS_PATH`，而 registry :75 必传 `session_dir`；③ 模块级常量直接命中仅 :520、:529、:875（均为兜底分支）；外部 0 引用 |
| 裁决 | 低置信观察项；per-user 凭证链（`self._credentials_path`）仍是活口，删除仅限旧全局文件兜底分支，需随 W2 凭证域一并评估。 |

### 候选 3（置信度：中，内部活 / 外部零引用）— `_segment_delay` 拟人化节奏链

| 项 | 内容 |
|----|------|
| 符号 / 行号区间 | `_segment_delay` 492–518；`_resolve_delay_tier` 473–476；`_is_bracket_segment` 477–479；`is_pure_instruction` 480–491 |
| 零引用证据 | ① 外部 grep 四符号全仓 0 命中（除定义与内部调用）；② 内部链：`_segment_delay` :1799 调用；`_resolve_delay_tier` ← :506；`_is_bracket_segment` ← :516；`is_pure_instruction` ← :495；③ 四类隐形引用 0（§3.3）；④ `is_pure_instruction` 依赖 `utils.prompt_sanitize._strip_system_markers`（:485，存在且 :567 定义） |
| 裁决 | **非死代码**：分段间隔 sleep 在生产 `send_reply_segments_result`（:1771）链上。若未来把分段间隔改为 speaker 侧统一调度，此链可整体迁出；当前不可删。 |

### 候选 4（置信度：中，内部活 / 外部零引用）— `_split_overlong_line` 薄内联候选

| 项 | 内容 |
|----|------|
| 符号 / 行号区间 | `_split_overlong_line` 390–429 |
| 零引用证据 | 外部 0；唯一内部调用 :454（`split_reply_for_wechat`）；隐形通道 0 |
| 裁决 | 非死代码；断句/硬切/合并回填逻辑已被 `split_reply_for_wechat` 复用，仅在拆条逻辑内联化时可一并精简。 |

### 候选 5（排除项：不可删，记录防误判）— `_plane` 控制面兜底桥接

| 符号 / 行号区间 | 复核结论 |
|----|------|
| `_plane` 70–76 | 内部三处活口 :1480（轮询读期望态）、:1640（出箱前置）、:1862（入站消息平面接入）；返回 `None` 时降级进程内行为，删除会断控制面期望态/出箱/消息平面接入。**保留**。 |

## ⑤ 必须保留（生产调用链证据）

**裁决：本分片在入站解析、状态读取、出站拆条、语音闸四条链上均被生产代码实际调用，无"仅 import 未调用"符号。**

1. **`split_reply_for_wechat`（436–468）是出站回复拆条的规则出口**
   - 证据 A：`speaker/speaker.py:68` import → `:69` 调用 `split_reply_for_wechat(raw, max_segments=limit, hard_limit=speaker_reply_enabled())`，位于 `Speaker.express`（:59–76）。
   - 证据 B：`utils/humanize_delivery.py:63` import → `:72` 调用 `split_reply_for_wechat(msg, max_segments=..., hard_limit=_speaker_reply_hard_limit())`，位于 `send_proactive_segmented_result`（:55–77）。
   - 上游链：`main.py:315` / `api/run_api.py:289` → `direct_send_proactive` → `humanize_delivery.py:88`；连接器侧 `send_reply_segments`（:1831）委托 `send_reply_segments_result`（:1771），:2309 调用 `send_reply_segments`；拆条规则改动直接影响所有微信出站分段。

2. **`token_window_state`（305–352）是 token 存活探针，被状态面与主动投递双侧消费**
   - `api/routers/wechat_channel_routes.py:222` import → `:223` 调用，通道列表按窗口态置 `connected=False`；
   - `proactive/scheduler.py:1464` import → `:1466` 调用，主动投递前判 `dead` 拦截；
   - `wechat_direct/connector_registry.py:204` `_state_for` 内调用，聚合 `token_window_state`/`token_window_age_hours` 进状态面。
   - 内部闭环：`voice_send_blocked` :378 经 `token_window_state` 判窗口死态；`_auth_send_blocked` :966 同探针。

3. **`voice_send_blocked`（355–387）是主动语音/语音投递的前置闸**
   - 外部证据：`utils/proactive_voice_delivery.py:203` import → `:204` 调用，命中即返回 `auth_blocked` 不走 TTS；
   - 内部证据：:748（模块级 `send_voice_clip_to` 闸，W2 域）、:1688（主动语音出箱循环闸，带 `session_state=self.auth_state` 入参）；
   - 判据双源：session 状态 ∈ `{needs_reauth, disabled}` 或窗口态 ∈ `{dead, empty, missing}`；探针异常按未知放行。

4. **配套保留的状态/连接器入口（非候选删除）**
   - `get_connector`：`api/deps.py:67,68` 注入链；`get_wechat_state`：`chat_routes.py` 三处 + `misc_routes.py` 两处状态读取；`load_session_qrcode`：`wechat_channel_routes.py:108,139` 二维码时效判定；`load_session_state`：`connector_registry.py:186` 状态聚合底仓。
   - 解析链：`parse_ilink_items` :1925 入站主链；`_parse_aes_key`/`_aes_ecb_decrypt` :2263 媒体解密；`MediaRef`/`ParsedMedia` 全字段在 :1927–2050 下游消费。

## ⑥ 行为契约草案（可直接翻译为 pytest）

1. `parse_ilink_items`：入参非 list/tuple → 返回空 `ParsedMedia`；非 dict 条目跳过；`type=1` 取 `text_item.text`；`type=2` 构造图片 `MediaRef`（key 依次取 `aeskey`、`media.aes_key`）；`type=3` 优先旧协议 `voice_data`，否则取 `text` + 语音 `MediaRef`，无 voice_item 时回落旧图 `image_data`；`type=34` 取旧语音 `voice_data`；其余类型 `unknown_types.append`；全程不抛异常。
2. `_parse_aes_key`：合法输入为 32 位十六进制串、16 字节 base64 串、32 字节 hex-ascii base64；其余（含空/非字符串）返回 `None`。
3. `load_session_state`：状态文件缺失或 JSON 解析失败 → 返回默认骨架（`connected/started_at/bot_id/last_activity/messages_today/reconnect_attempts/status/owner_user_id/slot`）；返回前强制覆写 `owner_user_id`、`slot`；`save_session_state`/`update_session_state` 落盘前同样强制覆写这两字段。
4. `token_window_state`：返回态枚举 `error/dead/missing/empty/dying/fresh`；session 状态为 `needs_reauth` → `dead`（`reason=needs_reauth`）；token 文件缺失 → `missing`；文件存在但空 dict → `empty`；按条目最新 `ts` 算 `age_hours`（保留 2 位小数）；超 `_CONTEXT_TOKENS_TTL` → `dead`，≥ `_TOKEN_DYING_AGE_HOURS`（20h）→ `dying`，否则 `fresh`；任何异常不抛出，兜底 `error`。
5. `voice_send_blocked`：`owner_user_id is None` → `False` 放行；`session_state` 或会话文件状态 ∈ `{needs_reauth, disabled}` → `True` 并记 `voice_gate_blocked` warning；窗口态 ∈ `{dead, empty, missing}` → `True`；探针/文件读取异常 → `False` 放行。
6. `split_reply_for_wechat`：空串/纯空白 → `[]`；单行且未超 `max_chars` → `[text]`；段数超 `max_segments` 时尾部合并为一段；`hard_limit=True` 时超限段按字符硬切；`_split_overlong_line` 先按 `。！？!?…` 断句，回填合并后丢弃空段，全空兜底 `[text]`。
7. `_segment_delay`：纯指令段（`_strip_system_markers` 后为空）→ `0.0`；档位 `off` → `0.0`；`fixed` 按 `fixed_ms`、`random` 按 `[random_min_ms, random_max_ms]` 随机、动态档按字符 × 档位每字毫秒；括号包裹段（`[（(` 起 `]）)` 止）以 `bracket_delay_ms` 覆盖；结果夹在 `delay_floor_ms`/`delay_ceil_ms` 之间；人化配置不可读时兜底 `0.4–1.6s` 按字符长度。
8. `get_connector` / `get_wechat_state`：`user_id` 非空走 `connector_registry`（`get(user_id, slot)` / `primary_status(user_id)`）；为空走 legacy 全局 `_connector`/`_load_state()`；`get_wechat_state` 在 `conn.token` 存在时返回 `conn.get_status()` 并附 `owner_user_id`，无 token 时回落 `_load_state()` 且 `connected=False`。

## ⑦ 阻塞 / 风险

- **R1（legacy 全局簇张力，非阻塞）**：候选 1 簇与 D16「一人一 bot 一条通道」裁决存在残留张力——`__init__` 已拒绝 None owner，但读取侧 `deps.py:68`、`misc_routes.py:100` 仍保留无参回退。清簇前必须先改读取侧，且 `save_session_state`/`update_session_state`/`save_session_qrcode` 承担多用户 per-slot 活口，禁止整函数误删。
- **R2（隐形契约跨片红线）**：`utils/humanize_delivery.py:65-66` 用 `getattr(connector, "_peer_lock", None)` / `getattr(connector, "_session_key", None)` 做逐 peer 串行化；这两个类私有方法属类方法域（非本分片），静默退化不报错。后续类分片裁剪私有方法前必须连同该调用方复核。
- **R3（行数口径）**：登记 2397 行，`ReadAllLines` 实测 2401（W2 卡同记，差 4 行未定位）；切割/引用行号前复核漂移。
- **R4（跨分片归属）**：519 行起的凭证读写、二维码落盘、iLink HTTP 底座（`_load_credentials`/`_save_credentials`/`_save_qr_to_file`/`_build_headers`/`_ensure_trailing_slash`/`_fetch_qr_code`/`_poll_qr_status`/`_api_ok`/`_post_api` 等）归 W2 卡，本卡不重复裁决。
- **阻塞项**：无。
