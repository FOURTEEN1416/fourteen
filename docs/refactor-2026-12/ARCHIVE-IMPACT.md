# 归档测试影响评估 — 候选删除符号 × tag `archive-tests-scripts-20261211`

> 基线：worktree `D:\Desktop\ai-girlfriend-refactor`，分支 `wt/refactor-legacy-wechat`，HEAD `e128297`。
> 方法：逐个 `git grep -n -w "<符号>" archive-tests-scripts-20261211 -- tests scripts`（只读，未 checkout、未改工作树、未 commit）。
> 范围：仅统计归档 tag 内 `tests/` 与 `scripts/`；tag 内其他路径（归档源码快照 `.py`、`docs/`、`LOG.md`、`aoci*.txt`）单列为非可执行引用，不计入代价档位。
> 口径：表中「命中数」为原始 grep 命中行数（含测试替身定义、同名方法、断言字符串、报文字典键）；「真实调用」在档位说明里单独折算。本文件只交证据，不下删/不删裁决。

## ① 总表

| # | 符号 | 所属文件 | tests 命中 | scripts 命中 | 命中位置（file:line，≤3） | 代价档位 |
|---|------|----------|-----------|-------------|----------------------------|---------|
| 1 | `find_semantic_duplicate_candidates` | structured_memory.py | 1 | 0 | tests/test_address_and_lifecycle_20261121.py:861 | ③ |
| 2 | `fact_semantic_similarity` | structured_memory.py | 0 | 0 | — | ① |
| 3 | `add_facts_batch` | structured_memory.py | 0 | 0 | — | ① |
| 4 | `get_chats_by_session` | structured_memory.py | 14 | 0 | tests/test_attribution_closure_batch_c.py:199；tests/test_attribution_context_contract.py:152；tests/test_main_stream.py:144 | ③ |
| 5 | `search_reflections` | structured_memory.py | 0 | 0 | — | ① |
| 6 | `get_recent_chats` | structured_memory.py | 9 | 0 | tests/test_abc_memory_stability.py:200；tests/test_local_time.py:263；tests/test_memory_pipeline.py:162 | ③ |
| 7 | `get_chats_today` | structured_memory.py | 4 | 0 | tests/test_local_time.py:383；tests/test_memory_pipeline.py:189；tests/test_memory_upgrade_overhaul.py:286 | ③ |
| 8 | `bare_peer_from_session` | structured_memory.py | 3 | 0 | tests/test_memory_upgrade_overhaul.py:110；tests/test_session_key_owner.py:74；tests/test_user_isolation_chain.py:51 | ③ |
| 9 | `mark_reminder_triggered` | structured_memory.py | 0 | 0 | — | ① |
| 10 | `restore_fact_from_recycle` | structured_memory.py | 2 | 0 | tests/test_address_and_lifecycle_20261121.py:807；tests/test_memory_upgrade_overhaul.py:148 | ③ |
| 11 | `_degraded` | structured_memory.py | 0 | 0 | — | ① |
| 12 | `apply_user_utterance` | user_profile.py | 14 | 0 | tests/test_profile_agent_tools.py:31；tests/test_user_profile_slot.py:14；tests/test_profile_agent_tools.py:168 | ③ |
| 13 | `_BIRTHDAY_PATTERNS` | user_profile.py | 0 | 0 | — | ① |
| 14 | `_BIRTHDAY_DENY` | user_profile.py | 0 | 0 | — | ① |
| 15 | `add_batch` | vector_memory.py | 0 | 0 | — | ① |
| 16 | `add_batch_sync` | vector_memory.py | 0 | 0 | — | ① |
| 17 | `get_recent_emotions` | vector_memory.py | 0 | 0 | — | ① |
| 18 | `get_recent_emotions_sync` | vector_memory.py | 0 | 0 | — | ① |
| 19 | `get_all_facts` | vector_memory.py | 0 | 0 | — | ① |
| 20 | `get_all_facts_sync` | vector_memory.py | 0 | 0 | — | ① |
| 21 | `search_chats` | vector_memory.py | 1 | 0 | tests/test_vector_scope_guard_20261110.py:125 | ③ |
| 22 | `search_chats_sync` | vector_memory.py | 1 | 0 | tests/test_memory_pipeline.py:44（仅测试替身定义，无生产调用） | ① |
| 23 | `search_facts` | vector_memory.py | 23 | 0 | tests/test_vector_scope_guard_20261110.py:122；tests/test_identity_shared_facts.py:105；tests/test_memory_recall_env_facts.py:109 | ③ |
| 24 | `search_facts_sync` | vector_memory.py | 0 | 0 | — | ① |
| 25 | `store_fact_sync` | vector_memory.py | 3 | 0 | tests/test_p1_batch4a_memory.py:82；tests/test_w9_account_lifecycle.py:231；tests/test_w9_account_lifecycle.py:234 | ③ |
| 26 | `extract_facts_from_message` | semantic_memory.py | 5 | 0 | tests/test_memory.py:386；tests/test_memory.py:394；tests/test_memory_pipeline.py:563 | ③ |
| 27 | `update_confidence` | semantic_memory.py | 0 | 0 | — | ① |
| 28 | `delete_fact` | semantic_memory.py | 14 | 3 | tests/test_address_and_lifecycle_20261121.py:801；scripts/migrate_time_columns_to_utc.py:13；scripts/migrate_time_columns_to_utc.py:122 | ② |
| 29 | `clear_cache` | conversation_summarizer.py | 13 | 0 | tests/test_memory.py:365；tests/test_memory.py:375；tests/test_summary_shared_cache_20261211.py:83 | ③ |
| 30 | `health_check` | reflection_engine.py | 67 | 0 | tests/test_cache.py:177；tests/test_memory.py:45；tests/test_voice_manager.py:24（均为无关类同名方法） | ① |
| 31 | `extract_from_chat` | fact_extractor.py | 0 | 0 | — | ① |
| 32 | `summarize_week` | _legacy_diary_summarizer.py | 1 | 0 | tests/test_memory_pipeline.py:618 | ③ |
| 33 | `get_summary` | _legacy_diary_summarizer.py | 0 | 0 | — | ① |
| 34 | `get_recent` | _legacy_working_memory.py | 8 | 0 | tests/test_memory.py:117；tests/test_memory.py:128；tests/test_attribution_context_contract.py:241 | ③ |
| 35 | `clear` | _legacy_working_memory.py | 64 | 0 | tests/test_memory.py:146；tests/test_memory_pipeline.py:517 | ③ |
| 36 | `effective_importance` | forgetting_manager.py | 1 | 0 | tests/test_memory_upgrade_overhaul.py:165 | ③ |
| 37 | `send_image` | wechat_connector.py | 6 | 0 | tests/test_wechat_connector.py:29；tests/test_wechat_connector.py:50；tests/test_wechat_delivery_chain.py:135 | ③ |
| 38 | `_send_image_message` | wechat_connector.py | 6 | 0 | tests/test_wechat_connector.py:72；tests/test_wechat_connector.py:25；tests/test_wechat_connector.py:71 | ③ |
| 39 | `send_emoji` | wechat_connector.py | 7 | 0 | tests/test_wechat_connector.py:39；tests/test_p1_batch5_wechat.py:243；tests/test_p1_batch5_wechat.py:263 | ③ |
| 40 | `_send_emoji_message` | wechat_connector.py | 7 | 0 | tests/test_wechat_connector.py:84；tests/test_wechat_connector.py:35；tests/test_wechat_connector.py:83 | ③ |
| 41 | `image_item` | media_upload.py | 16 | 0 | tests/test_media_upload_cdn.py:153；tests/test_ilink_media_parsing.py:43；tests/test_media_step_ledger.py:50 | ③ |

### 非可执行引用（tag 内 tests/scripts 之外）

- 归档源码快照 `.py`：候选符号在 tag 对应源码里的定义行与文件内自引用（快照自指，非现役调用方）。
- 文档/快照：`docs/`、`LOG.md`、`aoci*.txt`、`CODE_GRAPH.md` 等中的文字提及。
- 各符号在 tests/scripts 之外的原始命中数见同目录审计卡片；本评估不据此调整档位。

## ② 按代价档位分组小结

### 档位 ① — 归档 0 命中（删除零代价；测试侧无直接引用）

共 **19** 个符号：

- `fact_semantic_similarity`（structured_memory.py）
- `add_facts_batch`（structured_memory.py）
- `search_reflections`（structured_memory.py）
- `mark_reminder_triggered`（structured_memory.py）
- `_degraded`（structured_memory.py）
- `_BIRTHDAY_PATTERNS`（user_profile.py）
- `_BIRTHDAY_DENY`（user_profile.py）
- `add_batch`（vector_memory.py）
- `add_batch_sync`（vector_memory.py）
- `get_recent_emotions`（vector_memory.py）
- `get_recent_emotions_sync`（vector_memory.py）
- `get_all_facts`（vector_memory.py）
- `get_all_facts_sync`（vector_memory.py）
- `search_chats_sync`（vector_memory.py）
- `search_facts_sync`（vector_memory.py）
- `update_confidence`（semantic_memory.py）
- `health_check`（reflection_engine.py）
- `extract_from_chat`（fact_extractor.py）
- `get_summary`（_legacy_diary_summarizer.py）

补充：`search_chats_sync`、`health_check` 虽有 grep 命中，但前者是测试内替身类的 `def` 定义、后者全部落在无关类同名方法上，均不构成本候选符号的真实调用，故归 ①。

### 档位 ② — 归档有命中，但仅断言字符串 / 文档 / 脚本注释引用（低代价）

共 **1** 个符号：

- `delete_fact`（semantic_memory.py，门面薄包装）：归档 tests 内 14 处命中全部挂在 `StructuredMemory.delete_fact`（`sm.delete_fact`，现役存活方法）上，**未发现**对 `SemanticMemory.delete_fact` 门面的调用；scripts 内 3 处命中为 `migrate_time_columns_to_utc.py` 文档字符串/注释提及。删除门面包装不会直接打断归档用例；若后续改测试需同步区分 sm 与 semantic 两条链路。

### 档位 ③ — 归档有真实调用（恢复测试会直接报错，需同步改测试）

共 **21** 个符号，按归属分组：

**structured_memory.py**
- `find_semantic_duplicate_candidates`（1 处真实调用：test_address_and_lifecycle_20261121.py:861）
- `get_chats_by_session`（12 处真实调用，分布 6 个测试文件；另 2 处为测试替身定义）
- `get_recent_chats`（3 处真实调用；另 4 处为源码断言字符串、2 处为替身定义）
- `get_chats_today`（1 处真实调用；另 1 处 docstring、2 处替身定义）
- `bare_peer_from_session`（3 处真实调用）
- `restore_fact_from_recycle`（2 处真实调用）

**user_profile.py**
- `apply_user_utterance`（8 处真实实例调用 + 1 处 `inspect.getsource` 直引；另 5 处为源码断言字符串）

**vector_memory.py**
- `search_chats`（1 处真实调用：vm2.search_chats）
- `search_facts`（1 处真实调用：vm.search_facts；其余 22 处为无关类 `sm.search_facts` 或替身定义）
- `store_fact_sync`（2 处实例调用 + 1 处类属性引用）

**semantic_memory.py**
- `extract_facts_from_message`（5 处真实调用）

**conversation_summarizer.py**
- `clear_cache`（3 处真实调用 + 1 处 `hasattr` 存在性断言；其余 9 处为 `character_resolver`、`target_eligibility` 等无关类同名方法）

**_legacy_diary_summarizer.py**
- `summarize_week`（1 处真实调用）

**_legacy_working_memory.py**
- `get_recent`（5 处真实调用；其余 3 处为无关类/字典 lambda/注释）
- `clear`（2 处真实调用；其余 62 处为各类缓存/集合的 `.clear()`，与本候选无关）

**forgetting_manager.py**
- `effective_importance`（1 处真实调用）

**wechat_connector.py**
- `send_image`（5 处真实实例调用；1 处注释）
- `_send_image_message`（1 处直调 + 5 处 `@patch`/`setattr`/import 引用）
- `send_emoji`（6 处真实实例调用；1 处注释）
- `_send_emoji_message`（1 处直调 + 6 处 `@patch`/`setattr`/import 引用）

**media_upload.py**
- `image_item`（1 处真实函数调用 + 1 处返回字典断言；其余 14 处为入站报文字典键 `"image_item"`，与本函数无关）

## ③ 结论（估算与依据）

**若按本批候选整体删除并恢复全量归档测试，估算会直接导致约 51 个测试函数失败（按 file::func 去重后的并集）；其中档位 ③ 的 21 个符号是直接爆点，档位 ② 的 `delete_fact` 门面包装不直接致败，档位 ① 的 19 个符号测试侧零引用。**

依据与口径：

- 计数方式：对每个 ③ 符号的真实调用点向上回溯到所在测试函数（`def`/方法），按 `文件::函数名` 去重取并集；同一函数同时引用多个被删符号只计 1 次。
- 估算边界：① 只统计**直接引用**被删符号的函数；`@patch` 解析、fixture/构造期失败、级联断言未单列；② 归档测试内同名方法/替身定义/报文字典键已剔除，未计入真实调用；③ 数字基于 tag `archive-tests-scripts-20261211` 快照与 HEAD `e128297` 工作树，若落地删除前源码再变动需重新 grep 复核。
- 未决：`mark_reminder_triggered`、`restore_fact_from_recycle` 在候选清单中标记待定；归档侧已见 `restore_fact_from_recycle` 2 处真实调用，`mark_reminder_triggered` 归档 0 命中。
