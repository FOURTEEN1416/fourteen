# 2026-12 真业务重构 · 契约裁决台账（Ledger）

> 生成：2026-12-11 | worktree `D:\Desktop\ai-girlfriend-refactor`（分支 `wt/refactor-legacy-wechat`） | 起点 HEAD `e128297`
> 方法：20 个独立分片并行审计（每分片一张六节契约卡，见 `contracts/`）→ 单写者汇总裁决 → 单写者串行删除 → 门禁复跑。
> 判定口径（写死，避免下次重新吵）：**删除 = 零调用点 + 非数据/合规出口 + 非 getattr 隐式契约**；只按代码事实，不按文件名。

## 0. 一句话结论

`shisi/memory/legacy`（5,257 行）与 `wechat_direct`（3,253 行）**没有想象中"整块已死"**：两个包都在生产导入链上，`legacy` 只是历史目录名。
真正死掉的是**散在里面的零调用符号**——本批删除 **459 行 / 12 个文件**，全部有 grep 证据与门禁复跑背书。

## 1. 制度张力的一次性裁决（写进台账，后续不再讨论）

| 张力 | 证据 | 裁决 |
|------|------|------|
| 目录叫 `legacy`，但 `AGENTS.md §2` 说 `WorkingMemory / EpisodicMemory / MemoryPipeline` 是"生产路径" | `memory_pipeline.py:202-215` 逐一实例化六个 `_legacy_*` 类，且 `after_chat` / `retrieve_context` / `daily_maintenance` 在主链真被调用（orchestrator:1537、:996、scheduler:2522） | 二者不矛盾：**"生产路径"指运行时被实例化并调用**。目录名与 `_legacy_` 前缀是历史命名残留，**不是退役标记**，不得据此判死 |
| `wechat_direct` 是否随 D16 已废 | `main.py:160`、`api/deps.py:67`、8 个路由、`proactive/scheduler.py:1464`、`utils/humanize_delivery.py` 全在引用 | **活的生产通道**，只有局部支路（图片/表情出站）未接线 |
| 归档测试算不算否决项 | tag `archive-tests-scripts-20261211` 内有 21 个候选符号被真实调用，恢复全量测试约 51 个测试函数会直接失败 | **不算否决，但必须记账**：恢复归档测试时要同步改测试（见 `ARCHIVE-IMPACT.md`）；这也正是"先有契约测试再删"必须成立的理由 |

## 2. 本批删除（459 行，已落地）

| # | 文件 | 删除符号 | 行数 | 置信度 | 零调用证据 |
|---|------|----------|------|--------|------------|
| 1 | structured_memory.py | `_degraded`（只写不读属性） | 1 | 高 | 全仓零读 |
| 2 | structured_memory.py | `bare_peer_from_session` | 4 | 中 | 全仓仅定义 1 命中 |
| 3 | structured_memory.py | `fact_semantic_similarity` + 重复 `@staticmethod` | 14 | 高 | 唯一 caller 是 #4，成对死 |
| 4 | structured_memory.py | `find_semantic_duplicate_candidates` | 32 | 高 | 仅定义 1 命中（语义去重能力由 `dedupe_exact_facts` 承担，后者活） |
| 5 | structured_memory.py | `add_facts_batch` | 14 | 高 | 仅定义 1 命中 |
| 6 | structured_memory.py | `search_reflections` | 7 | 高 | 活口是 `get_reflections`（reflection_engine:187） |
| 7 | structured_memory.py | `get_recent_chats` | 6 | 高 | 活口是 `get_session_rows` / `get_chats_for_day` |
| 8 | structured_memory.py | `get_chats_by_session` | 6 | 高 | 活口是 `get_chats_by_session_limit`（4 处外部调用） |
| 9 | structured_memory.py | `get_chats_today` | 2 | 高 | 薄别名，零调用（活口 `get_chats_for_day`） |
| 10 | structured_memory.py | `mark_reminder_triggered` | 2 | 高 | 仅定义 1 命中（活口 `mark_reminder_result`） |
| 11 | user_profile.py | `apply_user_utterance`（自带 DeprecationWarning） | 76 | 高 | 全仓零调用，方法体自己写着"已废弃" |
| 12 | user_profile.py | `_BIRTHDAY_PATTERNS` / `_BIRTHDAY_DENY` | 6 | 高 | 仅被 #11 引用，随删 |
| 13 | vector_memory.py | `add_batch` / `add_batch_sync` | 17 | 高 | 全仓 0 外部调用 |
| 14 | vector_memory.py | `search_chats` / `search_chats_sync` | 4 | 高 | 全仓 0 外部调用 |
| 15 | vector_memory.py | `get_all_facts` / `get_all_facts_sync` | 12 | 高 | 等价能力走 `StructuredMemory.get_facts`（17 处调用） |
| 16 | vector_memory.py | `get_recent_emotions` / `get_recent_emotions_sync` | 17 | 高 | 全仓 0 外部调用 |
| 17 | vector_memory.py | `search_facts` / `search_facts_sync`（vm 侧） | 4 | 高 | 同名 6 处命中的接收方全是 `self._sm`，无一走 vm |
| 18 | vector_memory.py | `store_fact_sync` | 3 | 高 | 异步孪生 `store_fact` 走反射存活，sync 版零调用 |
| 19 | semantic_memory.py | `extract_facts_from_message` | 19 | 高 | 生产抽取由 `FactExtractor.extract_facts` 承担 |
| 20 | semantic_memory.py | `update_confidence` / `delete_fact`（门面薄包装） | 7 | 高 | 调用方全部直连 `sm.update_fact_confidence` / `sm.delete_fact` |
| 21 | reflection_engine.py | `health_check` | 7 | 高 | 零调用，pipeline 健康字典未纳入 |
| 22 | fact_extractor.py | `extract_from_chat` | 6 | 高 | 仅定义 1 命中 |
| 23 | _legacy_diary_summarizer.py | `summarize_week` / `get_summary` | 28 | 高 | 零调用（活口 `summarize_day`） |
| 24 | _legacy_working_memory.py | `get_recent` / `clear` | 7 | 高 | 零调用（活口 `add` / `start_session` / `count`） |
| 25 | memory_pipeline.py | `_is_system_error_reply` | 9 | 高 | 零调用；哨兵判定由 `_is_raw_machine_sentinel` 承担（该常量仍被其兜底分支使用，故常量保留） |
| 26 | memory_pipeline.py | `get_formatted_context` | 29 | 高 | 零调用（活口 `get_memory_context` / `get_chat_context`） |
| 27 | memory_service.py | `ShisiMemoryService.get_formatted_context`（同帧摘除的死代理） | 4 | 高 | 随 #26 同帧清 |
| 28 | memory_pipeline.py | `reset_session` | 3 | 中高 | 零外部调用；控制台 `/reset` 走的是 `structured_memory.clear_session` |
| 29 | memory_service.py | `ShisiMemoryService.reset_session`（死代理） | 2 | 中高 | 随 #28 同帧清 |
| 30 | wechat_connector.py | `_send_image_message` + `send_image` | 49 | 高 | 出站图片链全仓零接线（入站图片链独立且存活，未动） |
| 31 | wechat_connector.py | `_send_emoji_message` + `send_emoji` | 45 | 高 | 出站表情链全仓零接线 |
| 32 | media_upload.py | `image_item` + 5 个图片/视频枚举常量 | 17 | 高 | 随出站图片链同帧清（语音/文件 CDN 链存活，未动） |

## 3. 守留（看着像死，实际判"不能删"，逐条留证据）

| 符号 | 为什么不能删 |
|------|--------------|
| `WeChatConnector._peer_lock` / `_session_key` / `humanize_scope` / `send_reply_segments` | **getattr 隐式契约**：`utils/humanize_delivery.py:30/54/65/66` 用 `getattr(connector, "...", None)` 反射取用。删掉不报错，只静默退化掉逐 peer 串行化与作用域解析（多用户隔离红线）。已用 `tests/rules/test_wechat_contract.py` 钉死 |
| `restore_fact_from_recycle`（42 行，零调用） | 数据安全出口：删了回收站存量行只能 SQL 手工回灌。属"零调用但承担兜底职责"，留 |
| `StructuredMemory.link_identities` / `unlink_identity` / `_key_fingerprint`（87 行，零调用） | 身份组合并/解绑是 D15 隔离机制的运维出口，且归档 tag 内 16+ 处测试覆盖。归"第二批（需同步改归档测试）" |
| `link_identities` 的隐私指纹 `_key_fingerprint` | 日志只落 `len:*尾4位` 指纹、完整 wxid 不入日志（隐私红线） |
| `purge_owner_data` / `export_owner_chats_page` / `count_owner_rows` / `verify_owner_purged` | 注销与合规删除链（§3 硬约束），无等价替代 |
| `claim_extraction` / `finish_extraction` / `extraction_backlog` / `extraction_pending_turns` | 抽取并发闸四件套，同表同键同钟；拆任一即静默退化 |
| `_heal_facts_fts` / `__del__` / `_register_structured_memory` | schema 自愈与关闭机制，内部闭环 |
| `daily_maintenance` 下的 `purge_expired_recycle_bin` / `prune_deletion_watermarks` / `dedupe_exact_facts` | 被 `getattr` 字符串派发（`memory_pipeline.py:687-700`），"零点号调用"不等于零调用 |
| 入站图片/语音链（`_download_media` / `_describe_image` / `_voice_media_to_text` / `_image_mode` / `_send_media_unsupported_notice`） | 全部有活触发点（:1941/:1947/:1983/:1999/:2021）。**出站图片链死 ≠ 入站图片链死**，这是本批最容易误杀的一刀 |
| `set_`/`_auto_reauth`/`_enter_needs_reauth`/`_delete_invalid_credentials` 认证状态机 | 掉线恢复链，无替代实现 |
| `_session_key` 之外的 session/QR/token 三件套 | `_load_context_tokens` / `_save_context_tokens` / `_cleanup_context_tokens` 实测在跑（旧审计文档说 cleanup 零调用，已随 HEAD 失效） |

## 4. 第二批 backlog（证据已齐，只差裁决/联动，不在本批落地）

| 候选 | 行数 | 卡点 |
|------|------|------|
| `binding_sync` 批量规划链（`plan_bindings` / `BindingPlan` / `read_existing_bindings` / `read_active_characters` / `apply_plan`） | 125 | 零调用，但同属"扫码绑定"基座；D16 一人一通道后批量回填已无场景，需产品确认后整链摘除 |
| `MemoryConfig` 8 个死字段 | 13 | 属签名变更，须随 `__init__` 重构一并落地 |
| `conversation_summarizer.clear_cache` | 21 | 零调用；缓存清理运维出口，确认无运维诉求后再删 |
| `StructuredMemory.link_identities` / `unlink_identity` / `_key_fingerprint` | 87 | 见 §3，需同步改归档测试 |
| `connector_registry.get_connector_for_user` / `ConnectorRegistry.remove` / `ensure(base_url=)` | 9 | 零调用公共面，需扫前端字符串与归档测试后收口 |
| `facts_near_duplicate(threshold=0.72)` 的 `threshold` 形参 | 1 | 形参从未被使用，实为"归一化后精确相等"；语义陷阱，建议改名或删参（本轮契约测试已按实况锁死行为） |
| `utils/fallback_lines.is_system_fallback_line` | — | 原唯一 caller `_is_system_error_reply` 已删，现成零调用，下一批一并清 |

## 5. 验证（新鲜实跑，不是引用）

```
cd D:\Desktop\ai-girlfriend-refactor
$env:PYTHONPATH="D:\Desktop\ai-girlfriend-refactor"; py -3.12 -m pytest tests/rules -q
→ 31 passed   （原 12 + 记忆契约 9 + wechat 契约 10；删除前后同为 31，零回归）

import 冒烟（AI_GF_ENV=dev）：
→ shisi.memory.legacy 全包 + shisi.application.memory_service + wechat_direct 全包 + api.run_api（204 条路由）+ main 全部导入成功
→ 关键面探针：get_chats_by_session_limit / add_fact_receipt / retrieve_context / after_chat 均在位
→ 编排器构建→关闭无异常日志
```

## 6. 新增契约测试（本批的"防复活"资产）

| 文件 | 例数 | 锁什么 |
|------|------|--------|
| `tests/rules/test_memory_facts_contract.py` | 9 | 事实层：空文本 -1、inserted/reinforced 回执、confidence 取 max、active+身份组过滤、FTS→LIKE 回落、跨身份组删除拒绝、回收站写入、清理方法返回键 |
| `tests/rules/test_wechat_contract.py` | 10 | 包出口 `__all__` 三件套、四个 getattr 鸭子类型成员（附"删了会静默退化什么"的失败信息）、`split_reply_for_wechat` 单段字数上限、`token_window_state` / `voice_send_blocked` 烟测 |

## 7. 产物索引

| 文件 | 内容 |
|------|------|
| `DEPGRAPH.md` | 反向依赖图 + getattr 陷阱清单（单写者维护） |
| `contracts/S1…S10-*.md` | structured_memory / user_profile / vector_memory / semantic_memory / 反射 / 抽取 / 小模块群 |
| `contracts/P1-P2-*.md` | memory_pipeline 写入链与读取维护链 |
| `contracts/W1…W7-*.md` | wechat_connector 五段 + 注册表/路径 + 绑定同步/媒体 |
| `ARCHIVE-IMPACT.md` | 41 个候选符号在归档 tag 内的命中与"恢复测试的爆点"估算 |
