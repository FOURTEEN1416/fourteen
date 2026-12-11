# W6 契约卡片 — connector_registry.py / channel_paths.py（注册表装配 · 磁盘路径真源）

> 审计基线：worktree `D:\Desktop\ai-girlfriend-refactor`，分支 `wt/refactor-legacy-wechat`，HEAD `e128297`。
> 审计方式：只读源码；唯一写操作即本卡。grep 排除 `data/archive/`、`大创赛报名以及后期发展/`、`node_modules/`、`frontend/node_modules/`、`.git/`、`backups/`。
> 裁决口径：注册表 / 路径工具属多用户隔离基座（AGENTS §3），除证明零调用外一律保留；"可删"必须带 grep 证据，并覆盖 `__all__`、getattr/hasattr 字符串、字符串动态 import、try/except ImportError 四类隐形引用，另查 `setattr(`、`getattr(registry`、`getattr(cp`。
> 旁证：`tests/rules/` 现役用例 0 处引用本两文件（已 grep）；全量旧测试已归档至 tag `archive-tests-scripts-20261211`，归档用例不计为存活调用点。

## ① 文件元信息

| 项 | 内容 |
|----|------|
| 文件路径 A | `wechat_direct/connector_registry.py`（实测 325 行） |
| 文件路径 B | `wechat_direct/channel_paths.py`（实测 73 行） |
| 在生产导入链中的位置 | 两文件均**不**在包级出口 `wechat_direct/__init__.py:1,:3`（`__all__` 仅 `WeChatConnector / get_connector / get_wechat_state`）。`connector_registry` 经函数内延迟 import 被 13 个文件、17 处站点装配（§③）；`channel_paths` 经包级 `from wechat_direct import channel_paths` 或符号级 import 被 8 个文件装配。运行时：`api/run_api.py:363` `restore_on_boot` 开机恢复 → registry 装配 `WeChatConnector` 实例；API 面 `wechat_channel_routes.py` / `chat_routes.py` / `misc_routes.py` / `lifecycle.py` / `character_routes.py` / `proactive/scheduler.py` / `api/deps.py` 经注册表或路径函数触达。控制台模式 `main.py:160` 直接引 `channel_paths` 装配本地连接器。 |
| 职责一句话（A） | 以 `(user_id, slot)` 为键管理连接器实例的进程内注册表：装配 / 选槽 / 配额 / 登录线程 / 终态回收 / 断连 / 状态读面 / 开机恢复 / 跨进程 poll.lock 去重。 |
| 职责一句话（B） | 微信通道磁盘路径唯一真源：会话目录、凭证 / 状态 / 二维码 / 上下文 token / 锁文件路径，槽位枚举、扫码人反查、整目录清理与会话计数。 |

## ② 符号表

> 引用数 = 全仓 distinct `file:line` 引用点；外部 = 本文件之外；内部 = 本文件内调用 / 自调。审计基准 HEAD `e128297`。

### A. `connector_registry.py`

| 符号名 | 所属文件 | 类型 | 起始行 | 行数 | 全仓引用点（file:line） | 引用数 |
|--------|----------|------|--------|------|--------------------------|--------|
| `logger` | A | 模块变量 | 10 | 1 | 外部 0；内部 :88,:97,:105,:116,:122,:155,:236,:251,:273,:276,:279,:294,:296,:298,:312 | 外部 0 |
| `_registry` | A | 模块全局 | 11 | 1 | 内部 :321,:322,:325；外部 0 | 外部 0 |
| `_registry_lock` | A | 模块全局 | 12 | 1 | 内部 :323；外部 0 | 外部 0 |
| `ChannelQuotaError` | A | 异常类 | 13–14 | 2 | 外部：`api/routers/wechat_channel_routes.py:16`(import)、:128(except)；内部：:68 raise、:293 except | 外部 2 |
| `ChannelSlotError` | A | 异常类 | 15–16 | 2 | 外部：`wechat_channel_routes.py:17`(import)、:128(except)；内部：:43,:51,:239 raise | 外部 2 |
| `ConnectorRegistry` | A | 类 | 17–319 | 303 | 外部 0（类名仅内部 :325 实例化；全仓无 isinstance / 类型注解 / 直接类引用） | 外部 0 |
| └ `__init__` | A | 实例方法 | 18–21 | 4 | 内部 :325 | 内部 1 |
| └ `_key` | A | 实例方法 | 22–23 | 2 | 内部 :26,:63,:91,:99,:107,:113,:120,:133,:137,:139 | 内部 10 |
| └ `get` | A | 实例方法 | 24–26 | 3 | 外部：`wechat_direct/wechat_connector.py:286`；内部：:328（包装器） | 外部 1 |
| └ `list_for_user` | A | 实例方法 | 27–30 | 4 | 外部：`api/lifecycle.py:637`；内部：:59,:160 | 外部 1 |
| └ `all` | A | 实例方法 | 31–33 | 3 | 外部：`api/run_api.py:277,:284,:312`；`proactive/scheduler.py:1106`；`api/routers/wechat_channel_routes.py:210`；内部：:126 | 外部 5 |
| └ `online_count` | A | 实例方法 | 34–36 | 3 | 外部：`api/routers/misc_routes.py:101`；`wechat_channel_routes.py:259`；`api/run_api.py:235`；内部：:67 | 外部 3 |
| └ `_pick_slot` | A | 实例方法 | 37–53 | 17 | 内部：:62,:231；外部 0 | 内部 2 |
| └ `ensure` | A | 实例方法 | 54–89 | 36 | 内部：:242,:245,:284；外部 0 | 内部 3 |
| └ `disconnect` | A | 实例方法 | 90–109 | 20 | 外部：`api/routers/chat_routes.py:337,:442`；`wechat_connector.py:1494`；`wechat_channel_routes.py:171,:190,:271`；内部：:129 | 外部 6 |
| └ `retire` | A | 实例方法 | 110–123 | 14 | 外部：`wechat_connector.py:1078,:1443`；内部：:226,:244 | 外部 2 |
| └ `purge_user` | A | 实例方法 | 124–135 | 12 | 外部：`api/lifecycle.py:628`；内部 0 | 外部 1 |
| └ `remove` | A | 实例方法 | 136–139 | 4 | 外部 0；内部 0（§④ 候选 #2） | 0 |
| └ `_release_poll_lock` | A | 实例方法 | 140–155 | 16 | 内部：:108,:121,:139；外部 0 | 内部 3 |
| └ `status_for_user` | A | 实例方法 | 156–168 | 13 | 外部：`wechat_channel_routes.py:81,:140`；内部：:170 | 外部 2 |
| └ `primary_status` | A | 实例方法 | 169–183 | 15 | 外部：`wechat_connector.py:291`；`wechat_channel_routes.py:80,:246` | 外部 3 |
| └ `_state_for` | A | 实例方法 | 184–215 | 32 | 内部：:166；外部 0 | 内部 1 |
| └ `_retire_terminal_connectors` | A | 实例方法 | 216–227 | 12 | 内部：:230；外部 0 | 内部 1 |
| └ `start_login` | A | 实例方法 | 228–259 | 32 | 外部：`api/routers/chat_routes.py:325`；`wechat_channel_routes.py:123` | 外部 2 |
| └ `restore_on_boot` | A | 实例方法 | 260–299 | 40 | 外部：`api/run_api.py:363`；内部 0 | 外部 1 |
| └ `_try_acquire_poll_lock` | A | 实例方法 | 300–319 | 20 | 内部：:237,:277；外部 0 | 内部 2 |
| `get_registry` | A | 模块函数 | 320–326 | 7 | 外部 import 站点：`wechat_connector.py:285,:290,:1077,:1442,:1493`；`api/run_api.py:231,:238,:309,:349`；`api/lifecycle.py:625,:635`；`proactive/scheduler.py:1101`；`api/routers/chat_routes.py:322,:335,:437`；`api/routers/misc_routes.py:98`；`api/routers/wechat_channel_routes.py:15`（块 :15–19）。调用站点：见 §⑤ | 外部 17（import） |
| `get_connector_for_user` | A | 模块函数 | 327–328 | 2 | 外部 0；内部 :328 自调（§④ 候选 #1） | 0 |

### B. `channel_paths.py`

| 符号名 | 所属文件 | 类型 | 起始行 | 行数 | 全仓引用点（file:line） | 引用数 |
|--------|----------|------|--------|------|--------------------------|--------|
| `DEFAULT_MAX_CHANNELS` | B | 模块常量 | 8 | 1 | 内部 :29,:33；外部 0 | 外部 0 |
| `MAX_CHANNELS_PER_USER` | B | 模块常量 | 9 | 1 | 外部：`wechat_channel_routes.py:30,:101,:187`；A 内部 :42,:45,:48,:52 | 外部 3 |
| `sessions_root` | B | 函数 | 10–11 | 2 | 外部：`api/lifecycle.py:640`；`wechat_channel_routes.py:236`；`connector_registry.py:261`；内部 :35,:62,:68 | 外部 3 |
| `session_dir` | B | 函数 | 12–13 | 2 | 外部：`main.py:177`；`connector_registry.py:75`；内部 :15,:17,:19,:21,:23,:25 | 外部 2 |
| `credentials_path` | B | 函数 | 14–15 | 2 | 外部：`main.py:178`；`connector_registry.py:76,:198`；`api/routers/chat_routes.py:439`；内部 :53 | 外部 4 |
| `state_path` | B | 函数 | 16–17 | 2 | 外部：`main.py:179`；`connector_registry.py:77`；`wechat_connector.py:195,:209` | 外部 4 |
| `qrcode_path` | B | 函数 | 18–19 | 2 | 外部：`main.py:180`；`connector_registry.py:78`；`wechat_connector.py:226,:244` | 外部 4 |
| `context_tokens_path` | B | 函数 | 20–21 | 2 | 外部：`main.py:181`；`connector_registry.py:79`；`wechat_connector.py:322` | 外部 3 |
| `lock_path` | B | 函数 | 22–23 | 2 | 外部：`connector_registry.py:307`；内部 0 | 外部 1 |
| `ensure_session_dir` | B | 函数 | 24–27 | 4 | 外部：`main.py:172`；`connector_registry.py:71` | 外部 2 |
| `max_channels` | B | 函数 | 28–33 | 6 | 外部：`connector_registry.py:67,:69`；`wechat_channel_routes.py:102,:260` | 外部 4 |
| `list_user_slots_with_credentials` | B | 函数 | 34–47 | 14 | 外部：`connector_registry.py:161,:269`；`wechat_channel_routes.py:243`；内部 :51,:75 | 外部 3 |
| `scanner_ids_for_user` | B | 函数 | 48–59 | 12 | 外部：`api/routers/character_routes.py:645`(import),:646(调用) | 外部 1 |
| `remove_user_sessions` | B | 函数 | 60–66 | 7 | 外部：`api/lifecycle.py:631` | 外部 1 |
| `count_sessions_with_credentials` | B | 函数 | 67–76 | 10 | 外部：`api/run_api.py:359` | 外部 1 |

## ③ 内部依赖

### A. `connector_registry.py` import 了谁

**模块顶部（:1–8）**
- 标准库：`contextlib`（:3）、`logging`（:4）、`threading`（:5）、`typing.Any`（:6）。
- `wechat_direct.channel_paths`（:8，模块别名直引；:157 另有 `from wechat_direct import channel_paths as cp`）。

**方法内延迟导入（精确到行）**
- `wechat_direct.wechat_connector.WeChatConnector`（:55，`ensure` 装配实例）。
- `proactive.runtime_plane`（:93 `disconnect`；:233 `start_login`；:271 `restore_on_boot`；`set_desired / presence_release / get_desired`）。
- `wechat_direct.wechat_connector as wc`（:185，`_state_for` 内 `load_session_state / token_window_state`）。
- `os`（:151）、`fcntl`（:146，`_release_poll_lock`）；`_try_acquire_poll_lock` 内 :302 `os`、:304 `fcntl`（可选 stdlib，Windows 下 `ImportError` 回落 :306）。

### B. `channel_paths.py` import 了谁

- 标准库：`os`（:3）、`pathlib.Path`（:4）。
- `utils.project_paths.PROJECT_ROOT`（:6；`utils/project_paths.py:5`，仓库根 `Path(__file__).resolve().parent.parent`）。

### 被谁 import（精确到 file:line）

**A 被谁 import**（全部函数内 `from wechat_direct.connector_registry import get_registry`，异常类在 channel_routes 块内）：
- `wechat_direct/wechat_connector.py:285,:290,:1077,:1442,:1493`
- `api/run_api.py:231,:238,:309,:349`
- `api/lifecycle.py:625,:635`
- `proactive/scheduler.py:1101`
- `api/routers/chat_routes.py:322,:335,:437`
- `api/routers/misc_routes.py:98`
- `api/routers/wechat_channel_routes.py:15`（块 :15–19：`ChannelQuotaError / ChannelSlotError / get_registry`）

**B 被谁 import**：
- `main.py:160`（`from wechat_direct import WeChatConnector, channel_paths`）。
- `api/lifecycle.py:624,:634`；`api/run_api.py:348`；`api/routers/chat_routes.py:436`；`api/routers/wechat_channel_routes.py:14`。
- `api/routers/character_routes.py:645`（符号级 `from wechat_direct.channel_paths import scanner_ids_for_user`）。
- `wechat_direct/wechat_connector.py:183,:208,:225,:243,:321`（函数内 `from wechat_direct import channel_paths`）。
- `wechat_direct/connector_registry.py:8,:157`。

### 四类隐形引用排查结论

| 类别 | 证据 | 结论 |
|------|------|------|
| `__all__` re-export | `wechat_direct/__init__.py:3` 仅列 `WeChatConnector / get_connector / get_wechat_state`；A、B 两模块内均无 `__all__`；registry 异常类 / 路径函数均未走包名再导出 | 无经包名再导出的隐形引用 |
| `getattr` / `hasattr` 字符串 | 全仓按 A/B 两文件 32 个符号名做字符串扫描，命中 0 处对本两对象取属性。`orchestrator/optimized_orchestrator.py:82,:85,:88,:130` 的 `getattr(registry, …)` 对象是工具注册表（:82 `getattr(tools, "registry", None)`），非 `ConnectorRegistry`；`proactive/scheduler.py:741,:1531` 取 ASE hub 的 `get`，非本注册表；`connector_registry.py:36,:160,:187,:223,:243,:257,:285` 与 `wechat_channel_routes.py:218,:232` 的 getattr 目标均为连接器实例（`token / slot / _terminal_state / _stop / bot_id`），非本两文件符号 | 无内省回访本两文件符号 |
| 字符串动态 import（`importlib` / `__import__`） | 仓内 `importlib` 仅 `persona_extractor/web_enricher.py:322` `find_spec("crawl4ai")`；`__import__` 仅 `tools/builtin/profile_agent_tools.py:555`（asyncio）；无一处按字符串加载 `connector_registry` / `channel_paths`；全部导入为顶部或函数内普通 `from … import` | 无动态导入 |
| `try/except ImportError` 兜底 | A 内 :305 是可选 stdlib `fcntl` 探测（Linux 锁），非模块导入兜底；导入侧无 ImportError 包裹。`api/run_api.py:232` 用 `except Exception: return None` 软导入 registry（sender factory 降级）；:352/:385 兜底的是已归档迁移脚本 `scripts.migrate_legacy_wechat_channel`，与本两文件无关 | 无降级兜底掩盖本两文件 |

补充排查：`setattr(` 全仓 12 处（tone_mimic / liwc_analyzer / hexaco / ase_engine / models / mental_health / persona_profile / tests / `wechat_channel_routes.py:45`），无一处写 registry / paths 符号；`getattr(registry` / `getattr(cp` / `getattr(paths` 对本对象 0 命中。

## ④ 可删候选

> 裁决：两文件是多用户隔离基座（AGENTS §3），注册表实例链与路径真源整体保留。下表候选均为"零引用 / 休眠分支"，置信度按证据强度分级；#1–#2 为可独立删除项，#3–#5 为配套重构观察项，不可在未同步调用方的前提下独立删。

| # | 符号 / 区间 | 行号区间 | 行数 | 零引用 / 存活证据 | 置信度 |
|---|-------------|----------|------|-------------------|--------|
| 1 | `get_connector_for_user`（A 模块函数） | 327–328 | 2 | grep `get_connector_for_user` 全仓命中 2 条：定义行 :327 与内部自调 :328；外部 0。四类隐形引用排查：不在 `__all__`；getattr/hasattr 字符串 0；无动态 import；无 setattr 写入；`tests/rules` 0 命中。存活链另有 `get_registry().get(...)`（`wechat_connector.py:286`）与 `get_registry().primary_status(...)`（:291）两条等价接缝，本包装器不被任何站点使用。 | **高**（薄包装、零调用；删除不影响现有链） |
| 2 | `ConnectorRegistry.remove`（实例方法） | 136–139 | 4 | grep `registry\.remove` / `\.remove(` 全仓：无一处对注册表实例调用 `remove`；内部 `self.remove` 0 命中。同类移除语义由 `disconnect`（:90，停 conn + 释放锁）、`retire`（:110，终态回收）、`purge_user`（:124，整用户清槽）承接；`remove` 只弹条目 + 释放 poll.lock，无停连动作，亦无调用方。隐形引用：无 `__all__`、无 getattr 字符串、无动态 import、无 setattr。 | **中高**（零调用；属公共方法面，删除前建议再扫一次前端 / 脚本面字符串引用） |
| 3 | `ensure(..., base_url: str \| None = None)` 休眠形参（A） | :54 形参；:81–82 注入分支 | 约 3 | `ensure` 三个内部调用点 :242,:245,:284 均未传 `base_url`；全仓 grep 无第四处装配站点传该参。`:81 if base_url: kwargs["base_url"] = base_url` 分支当前不可达。`WeChatConnector` 构造形参是否仍保留 `base_url` 属 `wechat_connector` 分片契约（W4 邻片），需一并评估。 | 中（休眠参数；删参须同步 `ensure` 签名与 kwargs 构造，不可先删连接器侧） |
| 4 | `purge_user` 兜底槽位 `(0, 1)`（A） | :132 | 1 行分支 | `slots` 取自 `self.all()` 按 owner 过滤；为空时兜底弹出 `(uid, 0)` 与 `(uid, 1)`。D16 后 `MAX_CHANNELS_PER_USER = 1`（B :9），slot 1 不可能合法占用；`(0, 1)` 是旧"一人两条"时代残留防御。正常路径 `slots` 非空时不触达。 | 低（防御性残留；可随槽位模型收敛一并清理，不建议独立删） |
| 5 | `DEFAULT_MAX_CHANNELS`（B 模块常量） | 8 | 1 | 外部 0；仅文件内 :29 读取 `str(DEFAULT_MAX_CHANNELS)`、:33 回落 `DEFAULT_MAX_CHANNELS`。它与 `max_channels()` 兜底绑定，不是游离常量；不可独立删，只在改造 `max_channels()` 缺省口径时一并动。 | 低（内部常量，非死代码） |

### 重点核查结论一：slot 槽位参数是否已是单值死参数

**不是死参数，判保留。** 证据：
- API 面仍接收可选 slot：`wechat_channel_routes.py:121`（`req.slot`）、:170、:186；`chat_routes.py:325` 显式 `slot=0`。
- registry 全链按 `(user_id, slot)` 键控：`_key`（:22）、`get`（:24）、`_pick_slot`（:37）、`ensure`（:54）、`disconnect`（:90）、`retire`（:110）、`status_for_user`（:156，合并内存槽与磁盘槽）均接受 slot；`list_user_slots_with_credentials`（B :34）按磁盘 `slot*` 目录枚举。
- 多槽位校验分支（`_pick_slot` :41–47 越界拦截、:48–50 空位扫描）仍被 `start_login:231` 触达；`wechat_channel_routes.py:187` 遍历 `range(MAX_CHANNELS_PER_USER)`。
- 现状约束：`MAX_CHANNELS_PER_USER = 1`，生产实际恒 slot 0；多槽代码属防御性预留，未达"零可达"判据。

### 重点核查结论二：遗留全局单例回退路径是否仍在使用

**仍在使用，且与注册表并存（属邻片 `wechat_connector`，本卡仅登记接缝）。**
- `wechat_connector.py:282` 模块全局 `_connector`；`get_connector(user_id=None)`（:283）无参时回退 `_connector`（:287），有 `user_id` 才走 `get_registry().get(user_id, slot)`（:285–286）。
- `api/deps.py:67–68` `get_wechat_connector()` → `get_connector()` 无参回退；`main.py:261` 读全局连接器 `token`；`wechat_connector.py:1422–1424` 构造期把自身挂到全局 `_connector`。
- 注册表侧（本两文件）不保留任何全局单例回退；`get_registry()` 是进程内唯一注册表实例（双重检查锁定 :322–325）。全局 `_connector` 回退的退役属 `wechat_connector` 分片裁决范围。

### 重点核查结论三：注册表字段是否存在只写不读

**无只写不读字段。** 逐项核对：
- `_connectors`（:20）：写 :87,:107,:120,:133,:138；读 :26,:30,:33,:36,:40,:64,:126,:133,:137。
- `_poll_lock_fds`（:21）：写 :241,:282；读 :142（`_release_poll_lock` pop）。
- `_lock`（:19）：RLock，全方法持锁。
- 无"只写字段"。

## ⑤ 必须保留（生产调用链证据）

1. **注册表单例工厂 `get_registry`（A :320–326）——17 处 import、28 处调用站点**
   - 装配 / 发送链：`api/run_api.py:234`（`online_count` 闸）、:239/:312（`all()` 遍历投递）、:310（reminder 投递）、:363（`restore_on_boot`）；`proactive/scheduler.py:1102,:1106`（`all()` 遍历在线通道）。
   - 控制面：`api/lifecycle.py:628`（`purge_user`）、:637（`list_for_user`）；`api/routers/wechat_channel_routes.py:79,:80,:81,:123,:140,:171,:188,:190,:210,:246,:259,:271`（`primary_status / status_for_user / start_login / disconnect / all / online_count`）；`api/routers/chat_routes.py:325`（`start_login`）、:337/:442（`disconnect`）；`api/routers/misc_routes.py:101`（`online_count`）。
   - 连接器邻片：`wechat_connector.py:286`（`get`）、:291（`primary_status`）、:1078/:1443（`retire`）、:1494（`disconnect`）。
   - 异常类 `ChannelQuotaError / ChannelSlotError`：`wechat_channel_routes.py:16–17` import、:128 `except (...)` 转 429。

2. **注册表主链方法（均有外部生产调用，不可删）**
   - `ensure`（:54–89）：内部装配唯一工厂，被 `start_login`（:242,:245）与 `restore_on_boot`（:284）调用；`WeChatConnector` 实例化点 :84/:86。
   - `disconnect`（:90–109）：6 处外部调用（§②），写 desired=disabled + presence_release + 停连 + 弹条目 + 释放锁。
   - `retire`（:110–123）：连接器终态自回收（`wechat_connector.py:1078,:1443`）。
   - `purge_user`（:124–135）：账号注销 / 生命周期 purge 链（`api/lifecycle.py:628`）。
   - `status_for_user`（:156–168）/ `primary_status`（:169–183）：通道状态读面，`wechat_channel_routes.py:80,:81,:140,:246` 与 `wechat_connector.py:291`。
   - `start_login`（:228–259）：扫码登录入口（`chat_routes.py:325`、`wechat_channel_routes.py:123`）。
   - `restore_on_boot`（:260–299）：开机凭证恢复（`api/run_api.py:363`）。
   - `all` / `online_count` / `list_for_user` / `get`：主动调度、admin 面板、状态读面的遍历与计数原语。

3. **路径真源 `channel_paths`（B）——8 个站点全链引用**
   - 控制台装配：`main.py:172`（`ensure_session_dir`）、:177（`session_dir`）、:178（`credentials_path`）、:179（`state_path`）、:180（`qrcode_path`）、:181（`context_tokens_path`）。
   - 生命周期：`api/lifecycle.py:631`（`remove_user_sessions`）、:640（`sessions_root`）；`api/run_api.py:359`（`count_sessions_with_credentials`）。
   - API 路由：`api/routers/chat_routes.py:439`（`credentials_path`）；`wechat_channel_routes.py:30,:101,:102,:187,:236,:243,:260`（`MAX_CHANNELS_PER_USER / max_channels / sessions_root / list_user_slots_with_credentials`）；`api/routers/character_routes.py:646`（`scanner_ids_for_user`，D16 扫码人绑定反查）。
   - 连接器邻片：`wechat_connector.py:195,:209`（`state_path`）、:226,:244（`qrcode_path`）、:322（`context_tokens_path`）。
   - 注册表：`connector_registry.py:71,:75–79,:161,:198,:261,:269,:307`（`ensure_session_dir / session_dir / credentials_path / state_path / qrcode_path / context_tokens_path / list_user_slots_with_credentials / sessions_root / lock_path`）。

4. **隔离基座属性**：两文件是 D16「谁扫码谁聊」一人一通道的路径与实例隔离层；注册表键含 owner_user_id，路径按 `(uid, slot)` 分目录（B :13）。按 AGENTS §3 多用户隔离硬约束，除 §④ 已证零调用的 #1/#2 外，其余一律保留。

## ⑥ 行为契约草案（可直接翻译 pytest）

1. **键控隔离**：注册表以 `(int(user_id), int(slot))` 为键；`get` 只返回同 owner 同槽位实例；`list_for_user` 结果不含其他 owner 条目；`_key` 对入参做 `int()` 规整后再入字典。
2. **槽位与配额**：`_pick_slot` 显式 `prefer` 越界（`< 0` 或 `>= MAX_CHANNELS_PER_USER`）抛 `ChannelSlotError`；无空位抛 `ChannelSlotError`；`ensure` 时 `online_count() >= max_channels()` 抛 `ChannelQuotaError`；`max_channels()` 读 `WECHAT_MAX_CHANNELS`，非整数回落 `DEFAULT_MAX_CHANNELS`(100)，下限 1。
3. **登录装配**：`start_login` 先 `_retire_terminal_connectors` 回收终态实例 → `_pick_slot` 选槽 → 写 `desired=connected` → 抢 poll.lock（`None` 即抛 `ChannelSlotError` 占用冲突）→ `ensure` 装配 → 终态则 retire 后重装配；后台守护线程跑 `conn.run()`；返回 `{status: "connecting", owner_user_id, slot, message}`。
4. **断连与回收**：`disconnect` 先写 `desired=disabled` + `presence_release`，停 conn，弹条目，释放 poll.lock fd，异常只告警不抛；`retire` 仅当注册表当前对象与传入对象身份一致才回收；`purge_user` 逐槽 `disconnect` 后清空条目，返回移除条数。
5. **状态读面**：`status_for_user` 合并内存实例槽与磁盘凭证槽（无槽位时落默认槽 0）；`_state_for` 合并 `load_session_state` 与 `conn.get_status()`；token 窗口 `dead` 时 `connected=False`；无凭证时置 `idle`；`primary_status` 取首个 connected 条目，空表返回 idle 骨架（`connected=False, slot=0, uptime_seconds=0, …`）。
6. **开机恢复**：`restore_on_boot` 遍历 `sessions_root()` 下数字目录；`desired=disabled` 跳过；抢不到 poll.lock 跳过；已有 token 的不重起线程；非交互无 token 通道起恢复线程；`ChannelQuotaError` 跳过；返回恢复实例数。
7. **路径隔离与枚举**：B 全部路径根为 `PROJECT_ROOT/data/wechat_sessions/<uid>/slot<N>/`；`list_user_slots_with_credentials` 只列含 `credentials.json` 的槽位；`scanner_ids_for_user` 去重枚举各槽凭证内 `user_id`；`remove_user_sessions` 整目录 `rmtree`（不存在返回 False）；`count_sessions_with_credentials` 统计全仓凭证槽位数。
8. **单例与锁**：`get_registry()` 双重检查锁定返回进程内唯一 `ConnectorRegistry`；`_try_acquire_poll_lock` 无 `fcntl`（Windows）返回 0，锁文件打开失败返回 0，加锁失败关闭 fd 返回 `None`；`_release_poll_lock` 解锁并关闭 fd，两步异常静默。

## ⑦ 阻塞 / 风险

- **R1（邻片联动）**：候选 #3（`ensure.base_url` 休眠参）与 `WeChatConnector` 构造形参 `base_url` 是否保留属 `wechat_connector` 分片契约（W4 邻片）；删参前须连同连接器侧一起评估，不可先删注册表侧。
- **R2（公共方法面残留）**：`ConnectorRegistry.remove`（候选 #2）虽全仓零调用，但属类公共方法；删除前建议再扫一次脚本 / 前端字符串面与归档测试（tag `archive-tests-scripts-20261211`），确认无经反射 / 字符串调度触达。
- **R3（全局单例回退不在本卡范围）**：`wechat_connector.py:282` 模块全局 `_connector` 与 `get_connector()` 无参回退仍在跑（`api/deps.py:68`、`main.py:261`）；其退役须在 `wechat_connector` 分片单独裁决，本两文件不保留该回退。
- **R4（文档行号以代码实况为准）**：`aoci.code.txt` / 旧 `LOG.md` / `CODE_GRAPH.md` 中引用本两文件的行号与"一人两条"口径已被 D16（`MAX_CHANNELS_PER_USER=1`）更新；本卡一切裁决以 HEAD `e128297` 代码实况为准。
- 阻塞项：无。
