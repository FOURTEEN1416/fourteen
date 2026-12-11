# 反向依赖图（wechat_direct / shisi.memory.legacy）— 单写者维护

> 采集时间：2026-12-11 | worktree `D:\Desktop\ai-girlfriend-refactor` @ e128297 | 采集者：Organizer（唯一写者）
> 口径：`Get-ChildItem -Recurse -Include *.py`，共 299 个 py 文件；排除 `data/archive/`、`大创赛报名以及后期发展/`、`node_modules/`、`frontend/node_modules/`、`.git/`、`backups/`。
> 用途：给各分片契约卡提供"外部引用事实基线"。**卡上结论若与本文件冲突，以卡上的 file:line 证据为准，但必须回写本文件。**

## 1. 包级出口（re-export）

| 包 | 出口 | 位置 |
|----|------|------|
| `wechat_direct` | `WeChatConnector`, `get_connector`, `get_wechat_state`（`__all__` 三件套） | `wechat_direct/__init__.py:1,3` |
| `shisi.memory.legacy` | `DiarySummarizer, WorkingMemory, ConflictDetector, FactExtractor, ForgettingManager, …, SemanticMemory` 等逐个 re-export | `shisi/memory/legacy/__init__.py:1-7` |

## 2. wechat_direct 包外引用点

### 2.1 走包级 `from wechat_direct import …`
| 引用方 | 行 | 取的符号 |
|--------|----|----------|
| `main.py` | 160 | `WeChatConnector`, `channel_paths` |
| `api/deps.py` | 67 | `get_connector` |
| `api/lifecycle.py` | 624, 634 | `channel_paths` |
| `api/run_api.py` | 348 | `channel_paths` |
| `api/routers/chat_routes.py` | 436 | `channel_paths` |
| `api/routers/wechat_channel_routes.py` | 14 | `channel_paths` |
| `wechat_direct/connector_registry.py` | 8, 157, 185 | `channel_paths`, `wechat_connector as wc` |

### 2.2 走 `from wechat_direct.wechat_connector import …`（符号级，关键）
| 引用方 | 行 | 符号 |
|--------|----|------|
| `api/routers/chat_routes.py` | 348, 366, 386 | `get_wechat_state` |
| `api/routers/misc_routes.py` | 99, 525 | `get_wechat_state` |
| `api/routers/wechat_channel_routes.py` | 108, 139 | `load_session_qrcode` |
| `api/routers/wechat_channel_routes.py` | 222 | `token_window_state` |
| `proactive/scheduler.py` | 1464 | `token_window_state` |
| `speaker/speaker.py` | 68 | `split_reply_for_wechat` |
| `utils/humanize_delivery.py` | 61-64 | `_speaker_reply_hard_limit`, `split_reply_for_wechat` |
| `utils/proactive_voice_delivery.py` | 203 / 215 | `voice_send_blocked` / `send_voice_clip_to` |
| `wechat_direct/connector_registry.py` | 55 | `WeChatConnector` |

### 2.3 ⚠️ getattr 隐形引用（最容易误删的一类，判删前必须查）
`utils/humanize_delivery.py:65-66`
```python
lock = getattr(connector, "_peer_lock", None)
session_key = getattr(connector, "_session_key", None)
if callable(lock) and callable(session_key):
    with lock(session_key(peer)):
```
→ `WeChatConnector._peer_lock`、`WeChatConnector._session_key` 是**跨模块事实契约**。删掉它们不会报错，只会静默退化到 `else` 分支（丢失逐 peer 串行化）。这两条在 wechat 分片里**一律判"必须保留"**，除非同时改 `utils/humanize_delivery.py`。

### 2.4 包内互引
- `wechat_direct/wechat_connector.py` → `channel_paths`（183, 208, 225, 243, 321 共 5 处）
- `wechat_direct/connector_registry.py` → `wechat_connector`(55, 185)、`channel_paths`(8, 157)

## 3. shisi.memory.legacy 包外引用点

| 模块 | 引用方（file:line） |
|------|--------------------|
| `structured_memory` | `api/lifecycle.py:95,360,370,379,1040,1044`；`api/routers/training_routes.py:292`；`orchestrator/optimized_orchestrator.py:1601`；`proactive/target_eligibility.py:127`；`shisi/agent_plane/curator.py:45,68`；`shisi/application/memory_service.py:18,272,317,343`；`tools/builtin/profile_agent_tools.py:215,340,396` |
| `vector_memory` | `api/routers/character_routes.py:551`；`api/lifecycle.py:257,427,438`；`shisi/application/memory_service.py:15` |
| `memory_pipeline` | `shisi/application/memory_service.py:10` |
| `user_profile` | `proactive/ase_engine.py:781`；`shisi/agent_plane/runtime.py:11`；`shisi/application/persona_service.py:152`；`tools/builtin/profile_agent_tools.py:12` |
| `conversation_summarizer` | `tests/rules/test_summary_refresh_contract.py:6` |
| 其余 `_legacy_*` / 小模块 | 仅包内被 `__init__.py`、`memory_pipeline.py:17-26`、`conflict_detector.py:6` 引用（包外 0 命中，待各卡复核） |

## 4. 已确认的制度张力（裁决记录，勿再重复讨论）

- `AGENTS.md §2` 把 `WorkingMemory / EpisodicMemory / MemoryPipeline` 写成"生产路径"，同时目录名是 `legacy`、文件名还带 `_legacy_` 前缀。二者不矛盾的解释只有一个：**"生产路径"指的是被 `MemoryPipeline` 在运行时实例化并调用**。是否成立必须靠 `self.xxx` 调用证据判定，不能靠命名判定。
- 本轮的删除口径因此固定为：**删"零调用点"的符号/死分支；不删整个 legacy 包，也不因目录名叫 legacy 就判死。**

## 5. 验证基线

```
cd D:\Desktop\ai-girlfriend-refactor
$env:PYTHONPATH="D:\Desktop\ai-girlfriend-refactor"
py -3.12 -m pytest tests/rules -q     # 12 passed（2026-12-11 实测，改动前基线）
```
删除分片落地后，同一命令必须仍为 12 passed，另加 import 冒烟（`main.py` / `api.run_api` 可导入）。
