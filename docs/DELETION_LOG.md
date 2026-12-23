# Code Deletion Log

## [2026-12-23] 2.2.0 收尾：物理删除 2.1.0 旧 APK、临时诊断探针与中间态截图

### 依据

按用户物理删除（`Remove-Item -Force`，不入回收站）规则、`release/` 仅保留最新可安装包约定与 AGENTS L8（完成后清理一次性脚本与临时产物）执行。删除项均无代码/测试引用，本地实机截图只留有效证据且不入 git、不上服务器。

### 物理删除清单（共 12 个文件 + 移出打包资产 1 项）

| 路径 | 大小（字节） | 说明 |
|---|---:|---|
| `D:\Desktop\ai-girlfriend\release\唯一的你-2.1.0.apk` | 302,055,282 | 旧 2.1.0 安装包；已由 `release/唯一的你-2.2.0.apk`（82,708,949 B，SHA256 `D3C4E4631EB6E58789F443F51F0E9B97F9F300FD8C26DFC87B92CB5581BB7FBA`）取代并在 MuMu `install -r` 验收通过 |
| `app/src/lib/renderProbe.ts`（含 7 处 `probeRender` 调用） | 临时文件 | 定位「她的生活」OOM 时加的临时 logcat 探针；确认根因后全部移除并物理删除，`npx tsc --noEmit` 0 错后重出干净包 |
| `docs/app/2026-12-23-2.2.0实机验收截图/35_call_phone_hangup.png` | 303,140 | 带系统麦克风权限弹窗遮挡图，已由干净通话页 `35b_call_screen_clean.png` 取代 |
| `.../01_tray_open.png`、`01b_tray_slowpull.png`、`01c_tray_refresh_pull.png` | 544,774 / 544,668 / 213,001 | 托盘手势前两版失败/测试过程图，最终有效图为 `42_tray_exact_final.png`（保留 `18_anr_state` 等明确证据图） |
| `.../07_me_page.png`、`07b_after_back.png`、`07c_after_cancel.png` | 429,634 / 334,373 / 476,201 | 卡在 arXiv 卸载确认弹窗的中间态截图，已由干净 `38_me_clean_v220.png` 取代 |
| `.../17_chat_room.png`、`17b_messages_list.png` | 764,304 / 763,832 | 导航未切走仍停在生活页的中间截图（仅本地留存过程图，已清理避免混淆） |
| `.../40_login_restored.png`、`40b_server_addr_typed.png` | 631,188 / 631,104 | 服务器地址误配 `127.0.0.1` 后的登录中间过程图（改回 `http://139.199.199.174` 后已登录恢复） |

### 移出打包而非销毁

- `C:\agfb\app\android\app\src\main\assets\dsh-runtime\rootfs-x86_64.tar.xz`（约 209 MB，未验证 x86_64 DSH rootfs）由 `build_220.ps1` 在构建前移出打包 assets；**原文件保留在 `C:\agfb\dsh-runtime-stash\rootfs-x86_64.tar.xz` 未销毁**，恢复端侧验证时可放回。

## [2026-12-22] 2.0.0 收尾：旧 APK / 构建临时物 / 生产测试账号 70 数据物理清理

### 依据
- 2.0.0 最终 APK 已复制到 `release/唯一的你-2.0.0.apk` 并完成 MuMu 实机验证；清理使用 `Remove-Item -LiteralPath -Force -Recurse` 与生产 SQLite `DELETE`，未进回收站。

### 删除对象
- `release/唯一的你-1.9.1.apk`（旧包，70+ MB）。
- `C:\agfb` 临时物：`build200*.log`、`appv1_wave7.log`、`bundle.hbc`、`ui.xml`、`shots200/` 全部实机截图、`live2d_check/`、`adv191/`；构建中间物 `app\android\app\build`、`app\android\build`、`app\android\.gradle`、`app\android\.kotlin`。保留 `C:\agfb\app` 构建源码+node_modules 供后续打包。
- 生产测试账号 70（`实机验收`）关联数据：`users.db` 的 `users`/`user_sessions`/`consent_records`/`character_achievements`/`user_active_characters`；`sqlite.db` 的 `chat_history`/`user_facts`/`reminders`/`affinity_records`/`affinity_audit`/`emotion_stage_state`/`vital_signs_state`/`memory_recycle_bin`/`daily_summaries`/`user_profile`/`fact_deletion_watermarks`/`memory_extraction_progress`/`topic_state`/`topic_meta`/`user_character_settings`/`thread_plan`/`conversation_summary_cache`；`agent_plane.db` 的 `event_ledger`；`runtime_plane.db` 的 `outbound_commands`。

### 保留 / 未删
- `release/唯一的你-2.0.0.apk`；`C:\agfb\app` 构建源码+node_modules；`.venv-verify`/`.venv-cpu`/`data`/`.env`；外部报告 `docs/app/2026-12-22-2.0.0-交付报告.md`；生产 `/opt/ai-girlfriend`（含 `rust/bin/agf-scorer`）。

## [2026-12-22] 1.9.1 收尾：旧 APK / 一次性脚本 / 构建临时物 / 探针账号与临时文件物理清理

### 依据
- 1.9.1 最终交付收尾（build191c 最终 APK 已复制并验收）；全部 `Remove-Item -LiteralPath ... -Force -Recurse`（Windows）与远程 `rm -f` / SQLite `DELETE`（生产），未进回收站，删后逐项复核。

### 删除对象（均在 git 跟踪范围之外，不可回滚但可再生）
- 仓库未跟踪一次性脚本：`scripts/_aggregate_v191.py`（1,041 B）、`scripts/_profile_v191.py`（5,045 B）、`scripts/_stage_timer_v191.py`（8,938 B）。
- 旧交付包：`release/唯一的你-1.9.0.apk`（70,193,790 B）；`release/` 仅保留 `唯一的你-1.9.1.apk`（79,034,492 B，sha256 `045AD2824AE9F66A6E6C0304A900EA4B6D8BB8AE415F308BD6AFDCB4E3E8C260`）。
- `C:\agfb` 临时物：`build191.log`（33,209 B）、`build191b.log`（33,590 B）、`build191c.log`（33,591 B）、`pytest191.log`（1,748 B）、`kotlin_check.log`（37,984 B）、`upd_matrix.py`（2,509 B）、`delacct.py`（568 B）、`live191/` 探针工作区（71,540 B，含注册回包 token/样本/输出，已整目录删除）；构建中间物 `app\android\app\build`（1,273,094,355 B）、`app\android\build`（144,865 B）、`app\android\.gradle`（11,828,692 B）、`app\android\.kotlin`。
- 生产临时探针账号 71（`v191probe_004413@example.com`）：经 `DELETE /api/app/v1/account` 注销（lifecycle 作业 `acct-71` completed，清 sqlite 聊天 28 / 事实 20 / 反思 3 / 画像 1 等 + 角色实例/知识引用）；补清注销作业未覆盖的残留行：`world_event` 4、`world_state` 2、`app_idempotency` 15、`app_group_meta` 2、`app_thread` 1、`app_message_meta` 28、`app_media` 4、`app_v18_account_event` 1（合计 57 行，仅 `user_id=71`）；删除生产 `/tmp/agent_prompt_71_app_d9e5db6d.txt`、`/tmp/v191_tools.json`。
- 本地临时：`C:\agfb\final_pytest.log`（收尾实跑日志，已把数字抄入交付报告/LOG 后删）。

### 保留 / 未删
- `C:\agfb\app` 构建源码 + `node_modules`、`.venv-verify`/`.venv-cpu`/`data`/`.env`、`release/唯一的你-1.9.1.apk`；外部工作区 `v191/shots/` 全部实机截图；生产 `/opt/ai-girlfriend`（`.venv-cpu`/`data`/日志）。
- 报告：`docs/app/2026-12-22-1.9.1-角色聊天工具化与桌宠交付.md`、`docs/app/2026-12-21-桌宠与Rust调研及9标准自检.md`、`docs/app/2026-12-22-内置智能体对标与设计.md`。

## [2026-12-21] 1.9.0 收尾：旧 APK / 构建临时物 / MuMu 临时文件物理清理

### 依据
- 1.9.0 交付收尾（重建 APK 后清理一次性产物）；全部 `Remove-Item -LiteralPath ... -Force -Recurse`（Windows）及 `adb shell rm -f`（MuMu），未进回收站，删后复核。

### 删除对象（均在 git 跟踪范围之外，不可回滚但可再生）
- `release/唯一的你-1.8.2.apk`（70,144,130 B）；`release/` 仅保留 `唯一的你-1.9.0.apk`（70,193,790 B，sha256 `2595D7063EEB94755C5E7391EB7BED3E7035EA207C78F405864AB67EB0B816AA`）。
- `C:\agfb` 临时构建物：`app\android\app\build`、`app\android\build`、`app\android\.gradle`、`app\android\.kotlin`、`app\android\app\.cxx`、一次性 `build190*.ps1/log`、`gates190.ps1`、`*190*.log`、`recheck190.log`、`jest190_final*.log`、`agf_prefs.db*`、`agf_pet*.db`、`chat_ui*.xml`、`w.xml`、`now.png`、`v190_*.png` 中间截图、`_u` 等。
- 仓库缓存：`.pytest_cache`、`.ruff_cache`（可再生）。
- MuMu 测试设备：`/sdcard/_s.png`、`/sdcard/ui.xml`。

### 保留 / 未删
- `C:\agfb\app` 构建源码 + `node_modules` + android 工程文件、`.venv-verify`/`.venv-cpu`/`data`/`.env`、`release/唯一的你-1.9.0.apk`；外部工作区 `v190/` 报告（B_perf_report.md、C_impl_report.md、D_world_pet_report.md、A1/A2 等）与 `shots/` 全部实机截图；代理 `.pylibs/.sessions/.skills/.user_skills` 等；生产 `/opt/ai-girlfriend`。
- 报告：`docs/app/2026-12-21-1.9.0-视觉性能Agent世界增强交付.md`。

## [2026-12-20] 1.8.2 收尾：构建中间产物 / gitignored 缓存 / 一次性脚本与非 git 文件物理清理

### 依据
- 用户指令：「整理一下开发环境，清除一下一次性产物，删除直接物理删除不要移入回收站」。全部用 `Remove-Item -LiteralPath ... -Force -Recurse`（Windows）及 `rm -f`（MuMu/生产），未调用回收站 API，删后逐项 `Test-Path` / `ls` 复核。

### 删除对象（均在 git 跟踪范围之外，不可回滚但可再生）
- `C:\agfb`：顶层 `_trash/`（`probe_fix.py`）、`apkcheck/`（3.12 MB）、`adbdev.txt`、`adbsh.err/txt`、`mmadb.err/txt`、`mmsh.err/txt`、`build182.log`、`build182_r2.log`、`appv1_182.log`、`appv1_182_rest.log`、`run_remaining_tests.ps1`；构建中间物 `app\android\.gradle`、`app\android\.kotlin`、`app\android\build`、`app\android\app\.cxx`、`app\android\app\build`（含 `app-release.apk` 中间副本，已先复制到 `release\`）——`C:\agfb` 2,528,249,961 B → 1,190,964,175 B，删 **1,337,285,786 B（1,275.34 MB）**。
- 仓库缓存：`.pytest_cache`、`.ruff_cache`、`app\android\.gradle`、`app\android\.kotlin`（**1,346,385 B / 1.28 MB**）；检查 `__pycache__`/`*.pyc`/`app/.expo`/`frontend/dist`/`tsconfig.tsbuildinfo`/`app/android/app/build` 均不存在。
- Agent workspace（真实路径 `D:\电脑管家迁移文件\Doubao\User Data\Profile 1\.doubao\agent_mode\workspace`）：一次性实机 helper `dev.ps1`（2,104 B）、中间废截图 `shots\v182_offline1_pending2.png`（588,924 B）——合计 591,028 B。上一轮离线前已删 `_mumu_*.ps1` 7 个、`probe_*.py` 4 个、`v181b_*.mp4`、`scan_20261219/`（45,812 B）与 10 张非交付截图（约 3.31 MB）。
- MuMu 测试设备：`/sdcard/Movies/v181b_test.mp4`、`v181b_square.mp4`、`probe_video.mp4`（67,843 B）、`/sdcard/_shot.png`、`/sdcard/ui.xml`。
- `release/` 旧交付包：`唯一的你-1.8.0.apk`（70,071,594 B，上轮离线前删）、`唯一的你-1.8.1.apk`（70,141,530 B，本轮删）；仅保留 `唯一的你-1.8.2.apk`（70,144,130 B）。
- 生产 `/tmp`：上一轮已删 `c1.json`、`pc.json`；本轮复查仅剩锁文件、腾讯云监控日志与同时间创建的空目录 `541ee...`（非本项目，保留），无 pytest/探针残留。
- `%TEMP%`：筛查 `ui.xml`/`s.png`/`v18*`/`agf*`/`mumu*`/`probe*` 等无本项目专属一次性文件；其他任务旧文件未动。

### 保留 / 未删
- `C:\agfb\app` 构建源码 + `node_modules` + `android` 工程文件（清理后 1,135.79 MB；重建命令见报告 §6.4）、`release\唯一的你-1.8.2.apk`、`shots` 全部交付截图（含 `v181b_*`、`v182_*`）、`node_modules`/`.venv-verify`/`.venv-cpu`/`data/`/`.env`/tracked/交付文档；生产 `/opt/ai-girlfriend`（含 `.venv-cpu/`、`data/`、`.env`、锁文件、`/var/log/ai-girlfriend.log`）；agent workspace `.pylibs/.sessions/.skills/.user_skills/conversation/experience/shots`。
- 报告 `docs/app/2026-12-20-1.8.1-实机补验与开发环境清理.md` §6。

## [2026-12-20] 1.8.1 默认最优收口：过期原型 / 并行草稿 tracked 文件 `git rm`（25 个）

### 依据
- 用户指令「先把无需研讨的默认最优解做到最好」＋ `docs/app/2026-12-19-全面扫描与清理报告.md` / `2026-12-19-APP功能差距复审.md` 的留观项（原 2026-12-19 条记为「留待 owner 裁决」）。

### 删除对象（commit `bc2d2f3`，git 历史可回溯）
- `docs/app/_parallel/board.md`（1）
- `docs/app/prototype/`（3 文件）
- `docs/app/prototype-v2/`（19 文件）
- `docs/app/teardown/_craft/aiyu-triage.err`（1，0 字节）
- 删前全仓 grep：仅历史规范文档文字引用原型文件，非交付证据、无代码/测试引用。

## [2026-12-19] 全面扫描后的临时文件 / 构建产物 / 过期安装包清理（非 git 跟踪物）

### 依据
- 用户指令：「再次进行全面扫描，并且清空一下临时文件和垃圾等」。约束：不删 git 跟踪文件、不动 `data/` `.env` `.venv-verify` `node_modules`、生产现行日志、交付文档与截图、`release/唯一的你-1.8.0.apk`。

### 删除对象（均在 git 跟踪范围之外，不可回滚但可再生）
- `release/`：1.3.0–1.7.0 共 12 个旧 APK（657 MB）。
- `C:\agfb`：47 个旧日志 / 旧 `build-*.ps1`（1.12 MB）；`app\android\app\build`、`app\android\app\.cxx`、`android\build`、`android\.gradle`、`android\.kotlin` 中间产物 1281.5 MB（重建验证后再次清 1271.5 MB）。
- 仓库缓存：`.pytest_cache`、`.ruff_cache`、`app/.expo`、`frontend/dist`、`frontend/tsconfig.tsbuildinfo`（0.99 MB）。`.pytest_cache` / `.ruff_cache` 等均在 `.gitignore`。
- `%TEMP%`：29 个探针 / 日志文件（604 KB）+ 6 个目录（79.2 MB：`agf_anime_swap_20261215`、`agf_payment_purge_20261215`、`agf_tree_cleanup_20261215`、`agf-smoke-*`、`mumu_check`）。
- Agent workspace：6 个过期 `_mumu_*.ps1`。
- 生产 `/tmp`：37 个文件 + 2 个目录（`pytest-of-root`、`agf-reasoning-cleanup-20261218-192806` 内含 3 个 DB 备份 32 MB）；`du -sm /tmp` 34M → 1M；只保留 `stargate.lock`、`ai-girlfriend-scheduler.lock`、`systemd-private-*`。

### 保留 / 未删
- 生产 `/var/log/ai-girlfriend.log*`（当前 5.6M + 4 轮转 4.8M）、`/opt/ai-girlfriend` 全量（`.venv-cpu` 2.2G、`data` 383M）、58 个 `__pycache__`。
- 本地 `MumuImageCache`、`ClipboardTemp`、`node_modules`、`data/`、`.env`、`.venv-verify`、`app/src/package*.json`、`shots`、`.sessions`、`.skills`。
- git 跟踪文件一律未删（P2 记录的 0 字节 `docs/app/teardown/_craft/aiyu-triage.err`、`docs/app/_parallel/board.md`、`docs/app/prototype*/`、`scripts/` 7 个脚本等留待 owner 裁决）。

## [2026-12-15] 生产 + 本地测试账号清除（@example.com / @test.local / @e.com）

### 依据
- 用户指令：「连接一下云服务器和本地，把这些测试账号全部清除」，并附生产控制台 ID 33–60 的账号清单（27 个 `@example.com`）。
- 执行前复核生产 `data/users.db`：ID 32/37/61 已于 22:19–22:26 由控制台删除（日志实锤均为 `@example.com`），本批处理剩余 33–60（37 已无）及执行期间新注册的 62。

### 删除口径
- 生产：走产品自带 `DELETE /api/admin/users/{id}` → `api.lifecycle.delete_account_everywhere()` 15 步跨存储清除（冻结/会话、角色卡、记忆库、向量、事件账本、话题、亲和、微信通道、runtime、调度节流、用户表），逐账号核验 `verify_residual=0`。
- 本地：本地服务未运行，直接调用同一 `delete_account_everywhere()`，同口径核验。
- **App BFF 独立库补充清理**：`data/app_v1/app_v1.sqlite3` 不在 lifecycle 15 步内（发现缺口），按已删测试 ID 逐表 `DELETE` 并二次核验 0 残留。

### 删除对象
- 生产 `data/users.db`：28 个测试账号（ID 62 + 33–60 除 37），全部 `@example.com`，角色均 viewer；真实用户 28 个（QQ/163/gmail/sjtu 等）原样保留。
- 生产 `data/app_v1/app_v1.sqlite3`：user_id ∈ [32,62] 的行，共 device 5 / idempotency 68 / settings 3 / group_meta 67 / moments 102 / likes 1 / module_actions 1 / thread 149 / message_meta 58 / profile 17 / comments 4。
- 本地 `data/users.db`：10 个测试账号（`w10-metrics@test.local`、`ci-admin@test.local`、`w11-fresh-…@test.local`、`w10-admin@test.local`、`uxsmoke1122@example.com`、`preview_app@example.com`、`x1/c1/p1/q1@e.com`），清后 users=0。
- 本地 `data/app_v1/app_v1.sqlite3`：user_id ∈ [2,13] 的行，共 device 83 / idempotency 90 / group_meta 2 / call 1 / moments 6 / likes 1 / module_actions 1（实际仅 user 9 有数据）。

### 备份（可回滚）
- 生产：`/root/backups/ai-gf-testacct-purge-20261215T143415Z/`（users/sqlite/agent_plane/runtime_plane/chat_history/memory 六库 + app_v1.sqlite3 + chroma/knowledge/lifecycle_jobs tar + SHA256SUMS）；逐账号回执 `/root/backups/agf_purge_results.json`。
- 本地：`D:\Desktop\ai-girlfriend\backups\testacct-purge-20261215T144036Z\`（users/sqlite/agent_plane/runtime_plane + app_v1.sqlite3 + lifecycle_jobs/）；回执 `backups/local_purge_results.json`。

### 验证（独立复核，不信自报）
- 生产：`/api/health` 200；admin `GET /api/admin/users` total=28、`@example.com`=0；users.db 会话/绑定/偏好/同意/活跃角色对 33–62 全 0；sqlite.db / agent_plane.db / runtime_plane.db 按 `user_id|owner_user_id|uid|session_key` 扫描无残留；app_v1 对 32–62 无残留；`config/characters/` 无测试 ID 卡片；lifecycle_jobs 对 32–62 全部 completed。
- 本地：users=0；三个主库同口径扫描无残留；app_v1 对 2–13 无残留；lifecycle_jobs 全部 completed。

### 发现（待后续批）
- `api.lifecycle` 未包含 App BFF 存储（`data/app_v1/*`），账号删除后该库会留孤儿行；建议补一个 owner step（表：app_device / app_idempotency / app_settings / app_group_meta / app_call / app_moments / app_moment_likes / app_moment_comments / module_actions / app_thread / app_message_meta / app_user_profile / app_style_profile / app_unread / app_prefs_local）。
- 本地清后无 admin；需要时从归档 tag 取回 `scripts/bootstrap_admin.py`（`git show archive-tests-scripts-20261211:scripts/bootstrap_admin.py`）重建。

## [2026-12-11] 真业务重构批（行为契约驱动的零调用符号删除 · shisi/memory/legacy + wechat_direct）

### 依据
- 用户批注：「下一步若继续做"真业务重构"，建议只挑高行数模块逐个立行为契约再删，优先 `shisi/memory/legacy`（约 5k 行）和 `wechat_direct`（约 3k 行），不再做全仓无差别扫描。」
- 上一批（空行/注释/docstring 瘦身）只验证了启动、健康、路由数与日志无错——没有动业务代码。本批反过来：**先立契约、再删符号、再跑门禁**。
- 目标域共 22 个文件 / 8,510 行（legacy 5,257 + wechat 3,253），切成 20 个独立分片并行审计，每片产出六节契约卡；删除由单写者串行执行。

### 删除口径（写死）
零调用点 **且** 非数据/合规出口 **且** 非 getattr 隐式契约。四类隐形引用逐一排查：`__all__` re-export、`getattr(obj,"名")`、字符串动态 import、`try/except ImportError` 兜底；实例方法额外查 `self.名(` / `pipeline.名(` / `getattr(self`。

### 删除对象（459 行 / 12 个文件）
- `shisi/memory/legacy/structured_memory.py`（88 行）：`_degraded`（只写不读）、`bare_peer_from_session`、`fact_semantic_similarity`（含重复堆叠的 `@staticmethod`）、`find_semantic_duplicate_candidates`、`add_facts_batch`、`search_reflections`、`get_recent_chats`、`get_chats_by_session`、`get_chats_today`、`mark_reminder_triggered`。
- `shisi/memory/legacy/user_profile.py`（82 行）：`apply_user_utterance`（方法体自带 `DeprecationWarning`）+ 其专属常量 `_BIRTHDAY_PATTERNS` / `_BIRTHDAY_DENY`。
- `shisi/memory/legacy/vector_memory.py`（57 行）：`add_batch`/`add_batch_sync`、`search_chats`/`search_chats_sync`、`get_all_facts`/`get_all_facts_sync`、`get_recent_emotions`/`get_recent_emotions_sync`、`search_facts`/`search_facts_sync`（vm 侧）、`store_fact_sync`。
- `shisi/memory/legacy/semantic_memory.py`（26 行）：`extract_facts_from_message`、`update_confidence`、`delete_fact`（后两者是门面薄包装，调用方全部直连 `sm.*`）。
- `shisi/memory/legacy/reflection_engine.py`（7 行）：`health_check`。
- `shisi/memory/legacy/fact_extractor.py`（6 行）：`extract_from_chat`。
- `shisi/memory/legacy/_legacy_diary_summarizer.py`（28 行）：`summarize_week`、`get_summary`。
- `shisi/memory/legacy/_legacy_working_memory.py`（7 行）：`get_recent`、`clear`。
- `shisi/memory/legacy/memory_pipeline.py`（41 行）：`_is_system_error_reply`、`get_formatted_context`、`reset_session`；连同 `shisi/application/memory_service.py` 里对应的两个死代理（6 行）同帧摘除。
- `wechat_direct/wechat_connector.py`（94 行）：出站图片链 `_send_image_message` + `send_image`、出站表情链 `_send_emoji_message` + `send_emoji`。
- `wechat_direct/media_upload.py`（17 行）：`image_item` + `MEDIA_TYPE_IMAGE` / `MEDIA_TYPE_VIDEO` / `ITEM_TYPE_TEXT` / `ITEM_TYPE_IMAGE` / `ITEM_TYPE_VIDEO`。

### 未删除（关键守留，避免误杀）
- **getattr 隐式契约**：`WeChatConnector._peer_lock` / `_session_key` / `humanize_scope` / `send_reply_segments`（`utils/humanize_delivery.py:30/54/65/66` 反射取用，删了不报错只静默退化）。
- **数据/合规出口**：`restore_fact_from_recycle`（零调用但回收站唯一恢复口）、`purge_owner_data`、`export_owner_chats_page`、`count_owner_rows`、`verify_owner_purged`。
- **getattr 字符串派发**：`purge_expired_recycle_bin` / `prune_deletion_watermarks` / `dedupe_exact_facts`（`memory_pipeline.py:687-700`），零点号调用但链活。
- **入站图片/语音链**：`_download_media` / `_describe_image` / `_voice_media_to_text` / `_image_mode` / `_send_media_unsupported_notice` 全有活触发点——出站图片链死 ≠ 入站图片链死。
- **整包与包出口**：`shisi/memory/legacy/`（六个 `_legacy_*` 类在 `memory_pipeline.py:202-215` 实例化且在跑）、`wechat_direct/__init__.py` 的 `__all__` 三件套。

### 第二批 backlog（证据已齐，等产品/联动裁决，不在本批落地）
`binding_sync` 批量规划链 125 行；`MemoryConfig` 8 个死字段 13 行；`conversation_summarizer.clear_cache` 21 行；`StructuredMemory.link_identities` / `unlink_identity` / `_key_fingerprint` 87 行（需同步改归档测试）；`connector_registry.get_connector_for_user` / `ConnectorRegistry.remove`；`facts_near_duplicate(threshold=0.72)` 的未使用形参；`utils/fallback_lines.is_system_fallback_line`（原唯一 caller 已删）。

### 恢复方式
全部删除项可用 `git show <本批 commit>:<path>` 或 `git checkout <commit>^ -- <path>` 取回。归档测试 `tag archive-tests-scripts-20261211` 内有 21 个被删符号的真实调用，恢复全量测试前需同步改测试（清单见 `docs/refactor-2026-12/ARCHIVE-IMPACT.md`）。

### 验证
- `py -3.12 -m pytest tests/rules -q` → **31 passed**（原 12 + 新增记忆契约 9 + 新增 wechat 契约 10；删除前后同为 31，零回归）。
- import 冒烟（`AI_GF_ENV=dev`）：`shisi.memory.legacy` 全包 / `shisi.application.memory_service` / `wechat_direct` 全包 / `api.run_api`（204 条路由）/ `main` 全部导入成功，编排器构建→关闭无异常。
- 决策与逐符号证据：`docs/refactor-2026-12/LEDGER.md`、`DEPGRAPH.md`、`contracts/`（20 张卡）。

## [2026-12-11] 业务代码瘦身批（空行/注释/docstring + 零引用架构包）

### 依据
- 用户批注「先删除这个！」指向全仓空行 12,915 / 纯注释 6,652 / docstring 11,813；并明确「功能不变不是不动业务代码，允许重构」。
- 只删除无运行时消费者的 docstring/注释/空行、零引用架构包、不可达块与死参数；不改业务语义。

### 删除对象
- 全仓 304 个 tracked Python 文件：模块/类/函数 docstring、纯注释行、行尾注释、空行；保留 shebang/encoding/工具指令/多行字符串内容。共 **29,192 行**（94,251 → 65,059，含 tests/scripts）。
- 文件：`shisi/core/models/character_id.py`（`CharacterId` 仅包导出，零消费）。
- 包：`shisi/core/ports/`（`CharacterRepository` 零消费）、`shisi/infrastructure/`（`SQLiteCharacterRepository` 零实例化）。
- 类：`shisi/vault/collect_loop.py::CollectLoop`（仅包导出，零外部调用）；保留 `VaultCollector`（3 处生产使用）。
- 块：`proactive/scheduler.py::get_proactive_jitter_seconds` 中 `return 120.0` 后的 9 行不可达配置。
- 参数：`_reap_expired.id_col`、`curate_facts_rule_based.dup_threshold`、`get_contacts.force_refresh`、`WebPersonaEnricher.firecrawl_api_key`、`BaseTool.dispatch.trace_id`（均全仓零传参）。
- 导出：`shisi/core/__init__.py`、`shisi/core/models/__init__.py` 移除 `CharacterId`；`shisi/vault/__init__.py` 移除 `CollectLoop`。

### 未删除
- `shisi/vault/collect_loop.py::VaultCollector`；`shisi/core/conversation_turn.py`；`shisi/core/services/prompt_builder.py`；`api/app_factory.py`/`api/database.py` 的并行支付改动；并行支付未跟踪文件；`data/` 等用户数据。

### 验证
- `compileall` 通过；`ruff check .` 0；`pytest tests -q` 23 passed；`create_api_app()` 210 操作 / 175 路径（含 payment 11）。

## [2026-12-11] 全仓整理清洗批（死模块 / 死配置 / 死分支）

### 依据
- 代码减半后残留的空包、零导入模块与已删子系统的引用；生产启动日志仍因归档脚本打印“同步失败”警告。
- 只删除零生产调用对象；`tests/rules` 12 例与并行支付测试保持通过。

### 删除对象
- `utils/bootstrap.py`：28 行，零导入；`main.py` 自带日志配置。
- `shisi/wechat/`：空包，仅 5 行 docstring，零导入。
- `shisi/infrastructure/migration/`：3 文件；`shisi/application/migration_service.py` 删除后零消费者，生产迁移走 `shisi/migrations.py::run_migrations`。
- `api/websocket_server.py`：`broadcast_shisi_event` / `_parallel_broadcast` / `broadcast_character_switched` / `broadcast_emotion_stage_changed` / `broadcast_affinity_changed`，全仓零调用。
- `wechat_direct/wechat_connector.py`：`result.get("sticker")` 发送分支，sticker 子系统删除后无生产者。
- `api/app_factory.py`：`/api/shisi/status` 中 sticker/voice/analytics/training 四个恒 False 状态位。
- `config/shisi.yaml`：死 `voice` 块（43 行，原消费方 `emotion_tts.py` 已删）。
- `config/system.yaml`：死 `sticker` 块；`shisi/config.py`：死 `AIYU_STICKER_MAX_SIZE_MB` 映射。
- `shisi/migrations.py`：`stickers` / `character_stickers` 两张死表与 `idx_stickers_category` 索引（旧库保留，新库不再建）。
- 空目录：`tests/api`、`tests/core`、`tests/golden`（归档后空壳）。
- 缓存/生成物：全仓 `__pycache__`、`.pytest_cache`、`.ruff_cache`、根 `playwright-report`、`frontend/test-results`（未跟踪，不入库）。

### 未删除
- `data/`、`marketing/`、`backups/`、`.browser_profile`、`.zcode`、用户参赛材料与私有角色卡；并行支付窗口的未跟踪/未提交文件。

## [2026-11-22] e2e/测试命名空间账号清理批（脚本 `scripts/purge_e2e_accounts.py`）

### 依据
- 主动线治理审计：历史 ASE 索引键含 e2e/wbtest 账号，死会话每 5 分钟
  写 vital_signs、烧决策 LLM 与 post-draft judge；测试账号无命名空间约束。
- 本批为**一次性数据清理**，不改变正常账号注销 API 的语义。

### 目标账号
- user_id=9，username=`(显式指定)`
- user_id=14，username=`TEST`

### 删除范围（4 库 + 控制面/通道/ASE/私有角色实例逐表计数）
- **users.db**
  - `announcement_reads`: 0
  - `character_achievements`: 0
  - `consent_records`: 2
  - `operator_prefs`: 0
  - `user_active_characters`: 2
  - `user_sessions`: 2
  - `users`: 2
  - `wechat_bindings`: 1
  - `wechat_channel_sessions`: 2
  - `wechat_peer_preferences`: 0
- **sqlite.db**
  - `affinity_audit`: 36
  - `affinity_records`: 65
  - `affinity_unlocks`: 0
  - `chat_history`: 71
  - `daily_summaries`: 3
  - `emotion_stage_state`: 2
  - `fact_deletion_watermarks`: 24
  - `memory_extraction_progress`: 2
  - `memory_recycle_bin`: 24
  - `pending_intents`: 0
  - `reflections`: 0
  - `reminders`: 0
  - `thread_plan`: 1
  - `topic_meta`: 0
  - `topic_state`: 0
  - `user_character_overrides`: 0
  - `user_character_settings`: 3
  - `user_facts`: 8
  - `user_humanize`: 0
  - `user_identity_map`: 0
  - `user_persona`: 0
  - `user_persona_snapshots`: 0
  - `user_proactive_config`: 0
  - `user_profile`: 1
  - `user_reply_mode`: 0
  - `vital_signs_state`: 2
- **agent_plane.db**
  - `event_ledger`: 580
- **runtime_plane.db**
  - `rows`: 93
- **character_instances**
  - `achievements`: 20
  - `cards`: 2
  - `knowledge`: 1
- **ase_states**
  - `index_rows`: 2
- **wechat_channels**
  - `connectors`: 0
  - `disk_dirs`: 2
- **scheduler_config.json**
  - `throttle_entries`: 6

### 备份（`/opt/ai-girlfriend/data/archive/purge_e2e_20261122_012853`）
- `/opt/ai-girlfriend/data/agent_plane.db` → `/opt/ai-girlfriend/data/archive/purge_e2e_20261122_012853/agent_plane.db`（integrity_check=ok）
- `/opt/ai-girlfriend/data/runtime_plane.db` → `/opt/ai-girlfriend/data/archive/purge_e2e_20261122_012853/runtime_plane.db`（integrity_check=ok）
- `/opt/ai-girlfriend/data/sqlite.db` → `/opt/ai-girlfriend/data/archive/purge_e2e_20261122_012853/sqlite.db`（integrity_check=ok）
- `/opt/ai-girlfriend/data/users.db` → `/opt/ai-girlfriend/data/archive/purge_e2e_20261122_012853/users.db`（integrity_check=ok）
- `scheduler_config.json` → `/opt/ai-girlfriend/data/archive/purge_e2e_20261122_012853/scheduler_config.json`（JSON 配置快照；含将被清除的 throttle 账本段）

### 验证
- 删除后跨表残留扫描：**0**（0 = 零残留；-1 = 读数失败按残留处理）
- 二次执行：目标集合为空（幂等）。
- 不含聊天正文、密钥或 token；仅计数与账号 id。

**Reversible**: 从上述备份恢复 4 库与 `scheduler_config.json` 即可回滚（恢复前先停服务）。


## [2026-11-21] 可观测性批：tool_call_log 零引用表退役（迁移脚本已备，本轮未执行 DROP）

### 结论
- **审计与代码实况一致**：全仓 `grep -rn "tool_call_log" --include="*.py" --include="*.ts" --include="*.tsx" --include="*.sql"` 在移除前仅命中 `shisi/memory/legacy/structured_memory.py` 的建表语句/模块注释与 `docs/CODEMAPS/DATABASE.md`；移除建表语句后仅剩本日志、迁移脚本与文档说明。**零读取、零写入、零 API**。
- **本地实测**：`data/sqlite.db` 表存在且 `SELECT COUNT(*) FROM tool_call_log` = **0 行**（2026-11-21 只读检查）；审计称生产同为 0 行（本机无法核验生产库）。
- **替代能力**：`event_ledger` 的 `tool_call` / `tool_result` 事件已覆盖工具名、`call_id`、成功/失败、错误文本、耗时与回放；本批同时补齐了主链 tool loop 与画像同步直连 dispatch 的 `tool_result` 落账，不再需要独立 `tool_call_log`。
- **本批动作**：仅新增 `scripts/retire_tool_call_log.py`（默认 dry-run，`--apply` 才备份并 DROP），并移除 `structured_memory.py` 的建表语句（防止 DROP 后下次启动复活）；**未执行任何 DROP**，本地/生产表仍在。

### 后续动作（需 owner 裁决）
1. 冷停服务 → 运行 `python scripts/retire_tool_call_log.py --dry-run` 复核行数。
2. 确认 0 行后执行 `python scripts/retire_tool_call_log.py --apply`（自动整库备份到 `data/backups/tool_call_log_retire_<UTC时间戳>/`）。
3. 删除后在 `data/sqlite.db` 复核 `sqlite_master` 无 `tool_call_log`，并将 `docs/CODEMAPS/DATABASE.md` 的表清单从 16 项更新为 15 项。

**Reversible**: 本轮零删除；`--apply` 前自动整库备份，回滚=用备份覆盖 `data/sqlite.db` 后重启。建表语句可从 `git show HEAD~:<file>` 恢复。

## [2026-11-21] 生命周期审计：0 字节库与旧种子卡「只登记不删」（建议条目，未执行删除）

### 结论
- **0 字节库**：审计称 `data/chat_history.db`、`data/memory.db` 为 0 字节且无运行时代码消费。本批按「只登记不删」处理；本机当前 `find . -name "chat_history.db" -o -name "memory.db"` **无输出**（未检出），登记为**待复核删除候选**，不进入任何删除动作。
- **旧种子卡**：审计称生产 `characters` 表仍有 25 行旧种子卡，且仍被 `GET /api/shisi/characters`、`GET /api/shisi/persona`、`GET /api/characters/{id}/persona-card` 读取。**明确保留，不得删除**（删卡会破坏上述读端点）。本机 `data/sqlite.db` 的 `characters` / `characters_v2` 均为 0 行（本地快照与生产不同，不能据本机计数推断生产）。
- **本批无删除**：`git status --porcelain | grep -E '^( D|D |AD|RD)'` 预期无输出；本条仅为后续清理批次提供审计线索。

### 后续动作（需 owner 裁决）
1. 在生产环境复核两个 0 字节库是否仍存在、是否真无消费者；确认后走「冷停 → 备份 → 删除文件 → 验证」流程。
2. 25 行旧种子卡若要清理，必须先迁移/下线三个读端点，并单独登记删除清单；本批不动。

**Reversible**: 本条为登记条目，无删除动作，无需回滚。

## [2026-11-14] 四域清理批：27 个零引用符号文件内删除（无整文件删除；原标 2026-11-13，与本批文档口径及「登记员复核 2026-11-14 实跑」统一）

### 依据与范围
- 本轮四个执行员报告：docs 域 12 个文件仅做文档对齐，**0 删除**；代码注释/死码域 5 个符号；API/工具域 11 个符号；测试域 11 个符号。合计 **27 个文件内符号，`files: []`（无整文件删除）**——`git status --porcelain` 无 `D` 状态行，`git diff --cached --name-only` 为空。
- 删除判据（执行员报告）：每个符号删除前以 `git --no-pager grep -n` + 文件系统级 `grep -rn`（含未跟踪文件）双查，除定义行及历史文档（`docs/DELETION_LOG.md`、`LOG.md`）外零引用；`getattr` 动态引用检查无命中；删除后再次全仓扫描零残留。
- 保留项（明确登记，避免误判漏删）：`api/routers/character_routes.py::MEMORY_FACTS_DIR` 保留（4 个测试夹具 monkeypatch 依赖），仅删 `_facts_path/_load_facts/_save_facts` 三个遗留 JSON helper；`utils/proactive_voice_delivery.py::synthesize_silk` 仍为零调用死码，但本批 action=comment 未要求删除，保留待后续单独清理。

### 删除清单（27 项）
**A. 注释/死码批（5）**
- `proactive/scheduler.py:66` `_accepts_key` —— 回调签名探测 helper（`inspect.signature` 判断是否接受 `user_key/session_key/session_id`），全仓零调用。历史 `docs/DELETION_LOG.md` 的 2026-09-21「备注式删除与逻辑矛盾专项收口」条目曾记录其为零引用但因文件处于并行在制品未触碰，本批清除。
- `utils/proactive_voice_delivery.py:76` `_reset_tts_manager` —— 测试用清空 TTS 缓存 helper（`_TTS_MGR/_TTS_CFG`），零调用方。
- `wechat_direct/wechat_connector.py:1356` `WeChatConnector._load_local_state` —— owner/遗留双分支本地状态读取方法，全仓零调用。
- `utils/fallback_lines.py:299` `_SYSTEM_MARKERS` —— `_SYSTEM_MARKERS_CORE` 的兼容别名（注释写明供旧代码/测试按原名 grep），零引用；真源 `_SYSTEM_MARKERS_CORE` 与 `_system_markers()` 保留。
- `speaker/types.py:17` `UTTERANCE_SOURCES` —— 五条出站线来源集合（纯文档性常量，`UtteranceIntent` 构造期不校验），零引用；`UtteranceIntent.source` 字面量契约保留。

**B. API/工具死符号批（11）**
- `api/achievement_engine.py:65` `_ACH_BY_ID` —— 成就注册表按 id 索引 dict，零引用；`ACHIEVEMENTS` 元组保留为唯一注册表。
- `api/routers/character_routes.py:1414` `_facts_path` —— 遗留 `data/character_memory/*.json` 路径 helper；端点已改读 `user_facts` 唯一真源，零调用。
- `api/routers/character_routes.py:1422` `_load_facts` —— 遗留 JSON 读取 helper，零调用（另一命中为 `tests/test_memory_pipeline.py:733` 测试函数名子串，与本符号无关）。
- `api/routers/character_routes.py:1433` `_save_facts` —— 遗留 JSON 写入 helper，零调用。
- `api/lifecycle.py:162` `_is_wxid_like` —— 裸 peer 形态判断 helper（委托 `utils.session_key.parse`），零调用。
- `api/routers/chat_routes.py:203` `_reset_chat_rate_limits` —— 测试用清空聊天频控两桶（分钟/日配额）helper，零调用。
- `shisi/affinity/mapper.py:23` `_EMOTION_AFFECTION_MAX` —— affection 满级刻度常量（`= affinity_scale.POINTS_MAX`）；映射已统一走 `scale.points_to_shisi` / `scale.shisi_to_points`，零引用。
- `shisi/memory/legacy/user_profile.py:29` `_OCC_PATTERNS` —— 用户职业陈述正则集，零引用。
- `shisi/memory/legacy/vector_memory.py:37` `_SCOPE_META_KEYS` —— 归属元数据键全集；实际守卫只用 `_SCOPE_OWNER_KEYS`，零引用。
- `multimodal/multimodal_processor.py:22` `IMAGE_WITNESS_TAG` —— 图片描述注入标记前缀常量；拼接处直接用字面量 `[你亲眼看到：…]`，常量零引用。
- `orchestrator/context_budget.py:423` `SESSION_TAIL_TOKEN_BUDGET_CHARS` —— 会话尾巴字符预算常量（1200）；`format_session_tail` 走 `ContextBudget` 参数，常量零引用。

**C. 测试死符号批（11）**
- `tests/conftest.py:38` `collect_ignore` —— pytest 收集排除变量（`real_e2e_test.py` / `real_test.py`）；两目标文件均不存在（`ls` 证实），变量零生效。
- `tests/golden/runner.py:353` `_check_guard_changed` —— 黄金集守卫变化检查 helper，零调用（`_check_no_semantic` 走 `_check_expect`）。
- `tests/test_proactive_decision_history_scrub.py:24` `_ASSISTANT_SCRUBBED` —— 净化后期望文本常量，零引用。
- `tests/test_proactive_dice_gate.py:34` `_MON` —— 周一常量（0），零引用（`_at` 用默认日期参数）。
- `tests/test_proactive_window_tone_batch.py:283` `_SchedStub` —— 空调度器 stub 类，零引用（`_make_dedup_sched` 用 `ProactiveScheduler.__new__`）。
- `tests/test_provider_call_latency_log.py:22` `_LOGGER` —— logger 名常量，零引用。
- `tests/test_sweep_upload_voice_limits.py:219` `_alice` —— alice 登录 helper，零引用。
- `tests/test_w7_voice_chain.py:504` `_clone_provider` —— clone provider 构造 helper，零引用。
- `tests/test_agent_core_replay_20261111.py:30` `OWNER_B` —— owner 常量（4），零引用。
- `tests/test_b2_proactive_ledger_20261111.py:36` `OWNER_ID` —— owner 常量（2），零引用。
- `tests/test_w10_ready_probes.py:26` `_PROJECT_ROOT` —— 项目根常量，零引用；连带删除仅供其使用的 `from pathlib import Path`（现文件无 `Path` 命中）。

### 验证（登记员复核，2026-11-14 实跑）
- `git show HEAD:<file> | grep -nw <symbol>`：**27/27 均在 HEAD 定义行命中**（`proactive/scheduler.py:66`、`utils/proactive_voice_delivery.py:76`、`wechat_direct/wechat_connector.py:1356`、`utils/fallback_lines.py:299`、`speaker/types.py:17`、`api/achievement_engine.py:65`、`api/routers/character_routes.py:1414/1422/1433`、`api/lifecycle.py:162`、`api/routers/chat_routes.py:203`、`shisi/affinity/mapper.py:23`、`shisi/memory/legacy/user_profile.py:29`、`shisi/memory/legacy/vector_memory.py:37`、`multimodal/multimodal_processor.py:22`、`orchestrator/context_budget.py:423`、`tests/conftest.py:38`、`tests/golden/runner.py:353`、`tests/test_proactive_decision_history_scrub.py:24`、`tests/test_proactive_dice_gate.py:34`、`tests/test_proactive_window_tone_batch.py:283`、`tests/test_provider_call_latency_log.py:22`、`tests/test_sweep_upload_voice_limits.py:219`、`tests/test_w7_voice_chain.py:504`、`tests/test_agent_core_replay_20261111.py:30`、`tests/test_b2_proactive_ledger_20261111.py:36`、`tests/test_w10_ready_probes.py:26`），证明删除前确实存在。
- 当前工作树 `grep -nw <symbol> <file>`：**27/27 全部 0 命中**；`git diff -U0` 对应文件均出现该符号的删除行。
- 全仓 `grep -rnw --include='*.py' --include='*.ts' --include='*.tsx' --include='*.js'`：16 个代码符号零残留；11 个测试符号零残留。仅历史/文档文本命中：`docs/DELETION_LOG.md`（`_accepts_key` 旧遗留条目）、`LOG.md`（`_SYSTEM_MARKERS` 历史条目）、`aoci.code.txt`（`collect_ignore` 说明）；`OWNER_ID` / `_PROJECT_ROOT` 的同名命中来自其他文件的同名模块常量（`tests/test_agent_core_store_20261111.py`、`api/health_routes.py` 等），非本符号引用。
- `git status --porcelain | grep -E '^( D|D |AD|RD)'` → 无输出（无整文件删除）；`git rev-parse --short HEAD` = `83e8321`；本批删除目前为工作树未提交改动（对应文件状态 `M`，未暂存）。
- **未运行 pytest**（任务明确禁止）；执行员自检的 `ruff` / `ast.parse` / `git diff --check` 结果见其报告，本记录未复跑。

**Reversible**: 全部为文件内删除，`git checkout -- <file>` 可整体恢复（当前工作树未提交）；被删符号原文见 `git show HEAD:<file>`。

## [2026-11-08] D-B 死组件退役批：运维页删除后的无挂载点组件/store/前端函数/专测（owner 裁决「没有用就可以删除」）

### 裁决依据
- 2026-11-08 owner 原话：「没有用就可以删除」（针对 D-B 整机删除 `/settings/proactive` 后失去挂载点的组件与前一条越权追认）。
- 死因：`/settings/proactive` 运维页整机删除后，仅挂该页的 HumanizeSection / TopicStateSection 成为无挂载点组件；其专属 store、前端 API 函数、专测随之失去全部生产消费方（全仓 grep 实证：组件与 store 仅被彼此及测试引用，`client.ts` 不再 re-export 这些函数）。

### 删除清单（10 文件 + 2 处文件内清理）
- 组件：`frontend/src/components/admin/HumanizeSection.tsx`、`frontend/src/components/admin/TopicStateSection.tsx`、`frontend/src/components/admin/TopicStateSection.test.tsx`
- 状态：`frontend/src/store/humanizeStore.ts`、`frontend/src/store/topicStateStore.ts`
- 专测：`frontend/src/tests/store/humanizeStore.test.ts`、`frontend/src/tests/store/topicStateStore.test.ts`、`frontend/src/tests/components/HumanizeSection.test.tsx`、`frontend/src/tests/api/humanize.test.ts`、`frontend/src/tests/api/topicState.test.ts`
- 文件内清理① `frontend/src/api/system.ts`：删除 `humanizeGetConfig` / `updateHumanizeConfig` / `topicStateGetConfig` / `updateTopicStateConfig` / `topicStateSnapshot` 五个函数与两个 store 类型 import（后端 admin 端点 `/api/humanize/config`、`/api/topic-state/*` 按 D-B「只保留既有 API」**保留**，运维走 API/配置）；
- 文件内清理② `frontend/src/tests/components/RoleSettings.test.tsx`：移除 humanizeStore 导入、两个 mock 声明与注册、`beforeEach` 内 15 行防御性复位、`expect(mockHumanizeGetConfig).not.toHaveBeenCalled()` 断言（其意图已由 `queryByText('拟人度')` 覆盖）。

### 功能边界（不误伤）
- 用户侧拟人节奏（角色设置页①说话节奏，my-settings）与话题引擎（⑤话题引擎）**不动**——死的只是管理员视角的两块管理面板；
- `DiceGateConfigWrite` 保留（被 `updateProactiveConfig` 的活接口引用）；
- `agentPlane*` 系列函数保留（RoleSettings 消息 tab 账本回放消费）。

## [2026-11-08] D-A / D-C：个人偏好区收归「用户 × 角色」——per-user 偏好层整体退役

### 裁决依据与替代 Owner
- 用户裁决（逐字）：「D-A 个人偏好区（/settings/account 的回复模式+拟人节奏+保存个人节奏按钮）：功能正确但范围划定错误——整块从账号页删除，能力划归为用户×角色的角色设置；后端 /api/user/reply-mode 与 /api/user/humanize 端点、user_reply_mode 与 user_humanize 读层整体退役；存量行迁移到各用户当前激活角色的 my-settings 快照」；「D-C 回复模式契约：my-settings 快照新增字段 reply_mode，字段组键 reply，取值仅限 immersive 或 novel，缺省/未设置=跟随全局默认；运行时解析链改为：my-settings 快照 reply_mode → 全局默认配置 → immersive 兜底；user_reply_mode 表读层整体移除」。
- 本批任务书第 3 条：`user_proactive_config` per-user 层同样退役（保留 `/api/user/proactive/history` 只读面）。
- **替代 Owner**：
  - 用户侧回复模式 / 拟人节奏 / 主动调度 → `utils/character_settings.py`（`user_character_settings` 表，user_key × character_id 全量快照）+ `GET/PUT/DELETE /api/characters/{id}/my-settings`；
  - 回复模式运行时解析 → `utils/reply_mode.read_reply_mode(user_key, character_id)`（快照 → 全局默认 → immersive）；
  - 全局默认写面保留：`/api/proactive/config`（含 `reply_mode`）、`/api/humanize/config`（全局 GET/POST/PUT）。
- **存量数据**：`scripts/migrate_per_user_prefs_to_my_settings.py`（默认 dry-run，`--apply` 才写；只迁旧行里真出现过的键），旧表默认**保留**（`--purge-legacy` 才删），可回滚。

### 删除清单（代码，删除前全文已读）
- `utils/reply_mode.py`：`_OVERRIDE_DB_PATH`、`OVERRIDE_TABLE`、`_OVERRIDE_SCHEMA`、`_override_conn`、`_read_override`、`_write_override`、`clear_reply_mode_override`；`write_reply_mode` 的 `user_key` 形参（只剩全局默认写面）。
- `utils/humanize_config.py`：`_OVERRIDE_DB_PATH`、`OVERRIDE_TABLE`、`_OVERRIDE_SCHEMA`、`_override_conn`、`_sanitize_override`、`_read_override_raw`、`_read_override`、`_write_override`、`has_user_override`、`clear_humanize_override`、`write_humanize` 的 `user_key` 形参；字段表 `HumanizeField.per_user` 属性与 `user_override_enabled` 字段（含 `HumanizeConfig` 字段 / `as_dict` 投影 / `_effective_global_values` / `validate_payload` 布尔清单）；`read_humanize` 的 per-user 合并分支。
- `utils/proactive_config.py`：`_OVERRIDE_DB_PATH`、`OVERRIDE_TABLE`、`_REVERT_KEY`、`_override_conn`、`_override_txn`、`_read_raw_conn`、`_read_raw`、`_write_override_conn`、`_delete_row_conn`、`_delete_row`、`_sanitize_override`、`validate_partial`、`_type_ok`、`_normalize`、`read_override`、`has_override`、`write_proactive_config`、`clear_override`、`clear_revert_marker`、`purge_override_row`、`GATE_KEYS`；`effective()` 的 per-user 回落链。
- `utils/character_settings.py`：`_legacy_seed_values`、`seed_from_legacy`、`purge_user`、`propagate_user_patch`（三者的唯一消费者都是上述退役层）；物化改为 `seed_from_defaults`（当前出厂默认）。
- `proactive/scheduler.py`：`reconcile_user_engine`；`_apply_user_engine_config` 的墓碑读取/遮蔽/摘除逻辑；`_llm_proactive_one_user` 的「墓碑回滚前置块」。
- `api/routers/training_routes.py`：`ProactiveConfigRequestScoped`（R7 作用域扩展）、`_resolve_admin_target_key`、`UserReplyModeRequest`、`GET/POST /api/user/reply-mode`、`GET/POST/PUT/DELETE /api/user/humanize`、`HumanizeConfigRequest.user_key`、`DELETE /api/humanize/config`（按用户清覆盖）、`GET/PUT /api/humanize/config?user_key` 作用域、`_proactive_config_payload`、`UserProactiveConfigRequest`、`UserProactivePauseRequest`、`GET/POST/DELETE /api/user/proactive-config`、`POST /api/user/proactive/pause`。合计 **11 条路由**（training 子路由 30 → 19）。
- `frontend/src/api/system.ts`：`clearHumanizeUserOverride`；`humanizeGetConfig`/`updateHumanizeConfig` 的 `userKey` 形参；**以及四条用户自助主动消息的 client 函数与回执类型**（`userProactiveGetConfig` / `updateUserProactiveConfig` / `clearUserProactiveConfig` / `userProactivePause` + `UserProactiveEffective` / `UserProactiveConfigWrite` / `UserProactiveConfigResponse`）——它们打的是本批已删的 `/api/user/proactive-config` 与 `/api/user/proactive/pause`，留着就是打 404 的死代码（前次自报「全仓 grep 残留清零」只覆盖了组件内 import，client 层四个函数漏登记，2026-11-08 验收后补删）。
- `frontend/src/api/client.ts`：上述四函数的具名再导出（三处：具名 import、具名 export、`api` 命名空间对象）。
- `frontend/src/hooks/useQueries.ts`：`useUserProactiveConfig` hook 与 `queryKeys.userProactive`（唯一消费者是退役页；留着会继续请求 404 端点）。
- `frontend/src/tests/components/RoleSettings.test.tsx`：上述 hook / 四函数 / 三个回执类型的 mock 与 `USER_*` 夹具（消费方已删，桩变死代码）；「不打旧 user 端点」的断言由新的静态守卫 `frontend/src/tests/api/system.test.ts` 承接。
- `docs/DELETION_LOG.md` 本条目行数更正：`RoleSettingsTabs.tsx` 实读 `1913 → 851` 行（原记 1914 → 863 系估算偏差）。
- `frontend/src/store/humanizeStore.ts`：`user_override_enabled`（类型/默认值/可写键/归一化）、`load`/`save` 的 `userKey` 形参。
- `frontend/src/components/admin/HumanizeSection.tsx`：「按用户覆盖总开关」Toggle、「按用户覆盖」整块（用户下拉 / 加载该用户 / 清除覆盖 / 高级手输会话键 / 当前作用域提示）、`adminListUsers` 依赖与相关 `useState`。
- `tests/conftest.py`：三个 `_OVERRIDE_DB_PATH` 沙箱重定向（模块属性已不存在，留着只会造出无人读的幽灵属性）。

### 删除清单（测试）
- **删除** `tests/test_humanize_user_override.py`（整文件 11 例：全部是 `user_humanize` 覆盖表的行为，机制已退役）；
- **改写** `tests/test_reply_mode.py`（保留全局真源 + 指令内容 + 快照隔离；删 per-user 覆盖/自助端点/admin 作用域用例，新增快照解析 4 例）；
- **改写** `tests/test_proactive_user_scope.py`（保留全局读取 + admin 全局端点 + 快照化调度；删覆盖表/事务/墓碑/自助端点/purge 相关用例，引擎回滚改钉「DELETE 快照 → 下一拍回全局」）；
- **改写** `tests/api/test_humanize_config_api.py`（删 6 例用户作用域/自助端点；`_EXPECTED_KEYS`/`_DEFAULTS` 去 `user_override_enabled`）；
- **改写** `tests/test_humanize_config_schema.py`（`user_override_enabled` 改为「不再是字段」的退役断言）、`tests/test_humanize_rhythm.py`（per-user 用例改快照）、`tests/test_humanize_split_cap.py` / `tests/test_character_settings.py`（夹具/种子语义）、`tests/test_api_routes.py`（计数 30→19 / 104→93）。

### 有意保留
- `GET /api/user/proactive/history`（状态页「最近主动消息」卡在用）；
- `/api/proactive/config` 的 `reply_mode` 字段（全局默认唯一写面）；
- `user_reply_mode` / `user_humanize` / `user_proactive_config` **表本身**：数据保留待迁移脚本 `--purge-legacy` 决定；
- `shisi/memory/legacy/structured_memory.py` 里对 `user_proactive_config` 的删号 purge 登记（`_has_table` 守卫，旧库有残留行时仍会清）——**2026-11-08 验收后补齐**：同为「只写不读」遗留表的 `user_humanize` / `user_reply_mode` 一并进 `purge_owner_data` 与 `count_owner_rows`（同样 `_has_table` 守卫），删号后个人偏好行不再残留（数据隐私/多用户隔离硬约束）。

### ✅ 已追认（2026-11-08，owner 原话「没有用就可以删除」）
- ~~⚠️ 待 owner 追认~~：本条目删除的 `/api/user/proactive-config`（GET/POST/DELETE）与 `POST /api/user/proactive/pause` **共 4 条用户自助路由**，曾属越出裁决文（D-A/D-C 只点名 `reply-mode` 与 `humanize`，D-B 明写「只保留既有 API」）的扩权删除；**2026-11-08 owner 当面追认删除有效**，本行留档为审计线索。

### 跨模块消费者（删除必须同步处理）
- `api/routers/topic_routes.py:167` 曾 `from api.routers.training_routes import _resolve_admin_target_key` —— 本批把它当「只剩退役层消费者」一并删除，但 `GET /api/topic-state/{session_key}` 的 **admin 分支一直在用**：删后该端点 import 即 `ImportError` → 500（`tests/api/test_topic_state_api.py` 14 例红，2026-11-08 验收实证）。
- 处置：在 `training_routes._user_session_key_for` 旁**复名**为 `_normalize_admin_target_key`（不沿用旧名，避免让人误以为 reply-mode 的 user 作用域还在），`topic_routes` 改调新名、模块 docstring 同步。语义逐字保留：含 `:` 原样、纯数字经绑定表还原、无绑定/非法形态 400（D15 不猜键）。

### 验证（⚠️ 本段已被下方「验收修复补记」取代，留档仅为审计线索）
- 本域只做静态自检：`ast.parse` 覆盖 25 个改动/新增 py 文件 0 语法错；全仓 grep 退役符号零残留引用（仅注释/文档串命中）。
- **未运行** pytest / vitest / tsc / ruff —— 门禁由工作流统一跑；跑法见 `AGENTS.md §4.3`（分块清单须 `find` 递归生成）。**（2026-11-08 注：门禁其后已两轮实跑，现役证据见下条「验收修复补记（门禁已实跑）」。）**

### 2026-11-08 验收修复补记（门禁已实跑）
- **本批门禁首次实跑即红，性质是「没跑过」而非「跑不过」**：pytest 命令曾被喂进一个 `.ts` 路径（`frontend/src/tests/store/humanizeStore.test.ts`）→ `exit=4 / collected 0`；vitest 1 红（`HumanizeSection.test.tsx` 断言面板 ≥4 个 switch，实际 3 —— 少的是随 `user_humanize` 退役的「按用户覆盖总开关」，属正确结果，断言已按事实改为 3）。
- 后端真跑（四分块，`find` 递归生成清单）：**4623 通过 + 2 跳过 / 收集 4625 / 0 失败**（chunk0 1191 / chunk1 906 / chunk2 1245+1 / chunk3 1281+1）。新增测试 15 例：`tests/test_humanize_delivery_scope_20261108.py`（9）+ `tests/test_retired_prefs_purge_20261108.py`（6）。
- 前端：`npx vitest run` **48 文件 / 352 例全绿**；`npx tsc --noEmit` 0 错；`python -m ruff check .` 全仓 0 错。
- 期间首次全量跑出的 5 条 `optimized_orchestrator` 源码断言红，经比对 mtime 定性为**并行窗口（2026-11-08 主链 agent 化批）正在写该文件**的瞬时态；该批次落定后单独复跑 5/5 通过、整块复跑 1191/1191，与本批无关。
- **第 2 轮验收修复后复跑（2026-11-08，本轮新鲜）**：后端四分块 **1193 + 906 + 1245+1skip + 1281+1skip = 4625 通过 + 2 跳过 / 收集 4627 / 0 失败**（`pytest --collect-only` = 4627，精确吻合；45 卡、294 测试文件）；较上轮 4623+2 多 2 例 = 本轮新增 `test_humanize_delivery_scope_20261108.py` 两例（主动拆条作用域判据 / 三处兜底文案作用域，突变验红 2/2）。前端 **48 文件 / 352 例**、`tsc --noEmit` 0、`ruff check .` 0。

**Reversible**: `git checkout <本批前提交> -- utils/reply_mode.py utils/humanize_config.py utils/proactive_config.py utils/character_settings.py proactive/scheduler.py api/routers/training_routes.py frontend/src tests` 即整体恢复；旧表数据未删，回滚后立即可读。

## [2026-10-12] 追问链整体退役 + 拆条上限收敛批（用户裁决：「下一轮对话何时进行由 LLM 决策，不是数秒之内的多次回复，要像真人一样隔一段时间再回，类似主动关怀的主动消息」）

### 裁决依据与替代 Owner
- 机制 A（机械追问链）：`wechat_direct/wechat_connector.py` 的 `FOLLOW_UP_DEFAULTS`（45s/600s 两轮定时追问）与 `_schedule_followup`/`_cancel_followup`——用户回复后固定 45 秒、10 分钟机械再发，违背「由 LLM 决策」裁决。**接话时机唯一合法 Owner = proactive 决策链**（`proactive/llm_proactive.py::decide_proactive` + `scheduler` 节奏双闸 `should_skip_proactive_decision`，含回复后 15 分钟冷却）；两者均未改动、守卫用例钉死在位。
- 机制 B（拆条轰炸）：`split_reply_for_wechat` 上限 4 条 → **最多 2 条**（超上限内容按原始分隔符并入第 2 条，行间换行保留，内容逐字无损；拼回不变式 `"\n".join(segs)==多行原文` / `"".join(segs)==单行原文`）。

### 删除清单（代码，删除前全文已读）
- `wechat_direct/wechat_connector.py`：`FOLLOW_UP_DEFAULTS`、`_FOLLOWUP_TICK`、`_FOLLOWUP_MAX_CHARS`、`_FOLLOWUP_CONTEXT_TURNS`、`_SCHEDULER_CONFIG_PATH`、`read_follow_up_config()`（配置读取，含值域守卫）、实例状态 `_pending_followups`/`_followup_lock`/`_followup_revisions`/`_followup_daily`/`_followup_daily_date`、守护线程 `_followup_thread`（`wx-followup`）及启动旗标、`_schedule_followup`/`_cancel_followup`/`_in_quiet_hours`/`_followup_budget_ok`/`_followup_spend`/`_send_followup`（含 `step=followup_sent` 等全部 followup_* 日志分支）/`_followup_system_prompt`/`_generate_followup`，以及仅剩追问链消费者的辅助方法 `_memory_service`/`_session_messages`/`_record_outbound`/`_resolve_character_id`；`_handle_message`/`_handle_message_serial` 的 `revision` 串联参数、回复出口的登记调用一并移除。outbox 消费（`_drain_outbox`，原挂追问线程 5 秒 tick）改为独立守护线程 `_outbox_thread`（`wx-outbox`，`_OUTBOX_TICK=5.0`），投递语义零变化。
- `api/main_routes.py`：`ProactiveConfigRequest` 的 `follow_up_enabled`/`follow_up_delay1_seconds`/`follow_up_delay2_seconds`/`follow_up_daily_max` 四字段（端点保留，计数不变）。
- `api/routers/training_routes.py`：GET/POST `/api/proactive/config` 的 `read_follow_up_config` lazy import 与读写分支（端点保留；越域批复：主控 2026-10-12，删配置读取的必要条件）。
- `frontend/src/api/system.ts` + `frontend/src/components/admin/RoleSettingsTabs.tsx` + `frontend/src/tests/components/RoleSettings.test.tsx`：追问设置 UI 块、`follow_up_*` 类型字段、状态与提交字段、mock 行（越域批复；vitest 10/10 + `tsc --noEmit` 0 错实测）。
- `utils/reply_mode.py` / `docs/CODEMAPS/BACKEND.md`：文档串中的 follow_up 共存表述同步。

### 删除清单（测试，改写为退役语义或删除）
- **删除** `tests/test_wechat_followup.py`（整文件 33 例：登记/取消/静默/预算/配置读取/发送续排/生成守卫/身份源——全部为已退役机制的行为断言）；
- **删除** `tests/test_w3_desired_state_channel.py::test_followup_budget_persists_across_restart`（预算账随机制退役）；同文件 `_handle_message_serial` 三处 5 参 lambda 改 4 参（`revision` 参数已退役）；
- **删除** `tests/test_time_anchor_proactive_floor.py::TestFollowUpDefaults`（默认值已不存在）；**删除** `tests/test_topic_continuity_and_selftalk.py::test_followup_prompt_keeps_jiehua`（追问 prompt 已不存在）；同文件 `test_followup_rejects_invented_user_speech` 更名 `test_ase_rejects_invented_user_speech`（实守 proactive.ase_engine 同源清洗，非追问链）；
- **改写** `tests/test_wechat_reply_split.py`（上限 2 条新语义：`test_overflow_merges_into_second_segment_preserving_newlines` 替代 `test_no_newlines_in_any_segment`；partial/锁两例去掉 `_schedule_followup` monkeypatch，拆条断言更新）；
- **新增** `tests/test_followup_retired.py`（8 例：静态守卫/Owner 在位/拆条 2 条上限+拼回无损/主路径零定时任务）。
- （`tests/test_runtime_plane.py` 对 `proactive/runtime_plane.py::followup_used/followup_spend` 的用例**保留**——该文件属禁改的 proactive/**，见下。）

### 有意保留（禁改域，待主控后续批次清理）
- `proactive/runtime_plane.py` 的 `followup_budget` 表与 `followup_used`/`followup_spend`（`proactive/**` 禁改边界）：消费者已随本批退役，表与函数暂留原地成孤儿——**登记为遗留，待主控后续批次清理**；
- `proactive/scheduler.py::write_config_file` 的 `follow_up` 关键字参数（同上，proactive/** 禁改；无人再传参，无行为影响）；
- 生产 `data/scheduler_config.json` 的 `follow_up` 残留块：**主控稍后 SSH 清理**（用户裁决口径）；代码侧全部读取方（scheduler/quiet_hours/reply_mode）均按键 `.get()` 取用，残留键不报错（键容错已确认）。

### 验证
- 红测先行：`tests/test_followup_retired.py` 在退役前实测 6 failed（静态守卫/条数守卫/主路径守卫全红），退役后 8 passed；
- 突变自检 2/2 命中：恢复 `FOLLOW_UP_DEFAULTS` 一处定义 → 静态守卫红；`_SPLIT_MAX_SEGMENTS` 恢复 4 → 条数守卫红；均二进制安全恢复（sha256 前后一致）；
- 定向回归见 `LOG.md` 2026-10-12 条目（connector 邻域 + API 读门 + 拆条/守卫 + w3/sweep/p1 邻域）。

**Reversible**: `git checkout <本批前提交> -- wechat_direct/wechat_connector.py api/main_routes.py api/routers/training_routes.py frontend/src tests/test_wechat_followup.py` 即整体恢复；无数据迁移（`followup_budget` 表保留未删）。

## [2026-10-11] 临时脚本清理批：本机 dev 库镜像残留清理脚本删除（使命已完成）

### 删除对象与证据
- `scripts/clean_local_affinity_test_rows.py`（66 行，`git rm`）——一次性本机 dev 库清理脚本，清理 conftest `isolate_runtime_state_files` 夹具（2026-09-22 块E）落地之前旧夹具写进宿主 `data/sqlite.db` 的调度器镜像污染行。
  - **使命已完成**：docstring 自述「一次性清理（仅本机 dev 库）」；`LOG.md:493` 登记其实跑（候选恰为实证 21 行 `alice::default`、值全 0.0，备份 `data/sqlite.db.bak-20260922-180027`，删除后镜像残留=0、总行数 1179→1158）；
  - **污染源已根治**：`isolate_runtime_state_files` autouse 夹具上线后不再产生新污染，脚本使命终结；
  - **零引用**：全仓 grep `clean_local_affinity_test_rows`（py/md/yml/yaml/toml/json/ps1，排除 .git/node_modules 与 docs/history 归档）仅命中自身 docstring 与 `LOG.md:493` 登记，无任何代码/测试/CI 引用；
  - **git 历史**：`git log --follow` 仅一个提交 `a0f0af2`（p1遗留①收口批随产物），无后续演化。
- **删除前全文已读**（66 行）：argparse CLI、默认 dry-run、`--apply` 先备份整库再删，不含不可再生数据；本批复跑 dry-run 实测 `[scan] … 调度器镜像残留行: 0` / `[ok] 无残留`。

### 验证
- `git rm` 后 `git status --porcelain` 仅此一项 `D`，无并行在制品；
- 留痕：本条目 + `LOG.md:493` 历史登记 + git 历史（`a0f0af2`）三处可追回。

**Reversible**: `git revert`/`git checkout a0f0af2 -- scripts/clean_local_affinity_test_rows.py` 即恢复；无数据迁移。

## [2026-09-29] 文档治理批二（默默裁决「只追加不覆盖的特权仅归 LOG.md，其余该删就删、该改就改」）：备注式化石全面清除

- **裁决背景**：批一的删除线+注记保留方式被默默否决——除 `LOG.md` 外任何文档不得堆叠历史注记/删除线/多层快照。
- **P1_BACKLOG 重写（59→22 行）**：删 10 行 `Previous` 历史链、删「已解决（2026-08-24 实测验证）」13 行表格、删 OBS-1/P1-10/FE-0001/MEM-USER-1/W-D-B3~B6 五条删除线已解决条目；只留 9 条真实未决项（含从已删任务包文件抢救的 V3 表情 / V4 声学情绪真空缺事实）。
- **HANDOFF_REPORT 重写（283→33 行）**：删五层「当前实施快照」堆叠（09-28×3 / 09-26）、09-20/09-19 两条接手批注、旧窗口 §0–§9 交接正文（埋点观察/前端窗口分工/线上 dist 落后等 09-19 时点内容）；只留单层当前快照 + 现行纪律 7 条 + 指路。
- **BOARD 追加区清空（895→46 行）**：09-14~09-28 全部历史条目（约 560 行，含 W13–W17 收口登记、R3 四窗、W5abc/audit/ci-fix、09-15 收编总账、09-14 立项等）删除；头部规则改写（「不要手工重排历史条目」→「本板只载当前状态，批次历史唯一留痕处=LOG.md」）；阻塞表已关闭的 B1/B2/B3 行删。
- **AGENTS.md 版本头压缩（18 层→1 行）**：第 5–21 行历史版本堆叠（v1.39.5~v1.11，每行数百字含「上一批次」连环嵌套）删除；v1.39.6 长行精简为单行摘要 + 指向 LOG.md。
- **FUNCTION_INVENTORY**：删 09-27 旧时效注记删除线整段；「已知差距汇总」表 GAP-1~5 五行已结案条目删除（只留情景层未隔离观察项）。
- **留痕说明**：以上全部内容在 git 历史（本文件提交前的 BOARD.md=182KB 等）永久可查；批次历史的现行有效载体 = `LOG.md`。
- **验证**：活跃文档（docs/** + 根 *.md）`~~` 删除线扫描清零；「 Previous 」链、「当前实施快照（…优先于下方」堆叠模式清零。

## [2026-09-29] 文档对齐勘误批：过期状态文档删除 + 历史交接书归档（默默令「过期的文档该删除就删除，污染源该清除就清除」）

- **背景**：`BOARD.md` 登记表与任务包文件停留在 09-14 切分状态，而 W1/W2/W3/W4 四窗口 09-15 已全部闭环、D10–D12 已 09-28 实施完毕——过期状态文档被证实误导待办判断（本窗即因其误报「论文线待开工」）。用户令不留备注式删除线，物理清除。
- **删除（5 件，状态类过期文档）**：
  - `docs/board/TASK_PACKAGES.md`——09-14 四窗口切分（P/C/V/T），09-15 全部执行并收编闭环（终态见 BOARD 追加区 09-15 收编总账）；
  - `docs/board/TASK_PACKAGE_Q_包ABC全面改造.md`——状态栏仍写「待开工」，实际包 Q 已 09-20 收编 main（BOARD 追加区同日条）；
  - `docs/board/TASK_PACKAGE_W12_角色模板面.md`——阶段1（W12 窗）+ 阶段2（W16 窗）均已收编（`visible_ids` 亦已 09-28 填实生效）；
  - `docs/board/W3_HANDOFF_WIRING.md`——热点知识链接线契约，其唯一硬缺口（scheduler 注册 `hot_topics_collect`）已 09-22 落地 `f2c51ba`（BOARD 登记条「挂线完成」）；
  - `docs/stages/SPRINT_2026-09.md`——`plan 待确认` 化石：阶段（复赛冲刺 09-16 截止）早已执行完；§7 写「ASR/表情识别缺」而 ASR/图片通道实已接线（N-ASR-1/N-IMG-1）；§12 Q1–Q6 全部已解决/撤回（Q5 已定个人、Q6 已撤回）；§13「下一步」所列事项全部完成。`docs/stages/` 随之清空移除。
- **归档（6 件，git mv → `docs/history/`，退出活跃文档区）**：
  - `HANDOFF_2026-09-15.md`、`HANDOFF_2026-09-20_包ABC全面改造.md`、`HANDOFF_2026-09-21_AX独立评审窗.md`、`HANDOFF_2026-09-21_智能体转型深研与架构.md`、`HANDOFF_2026-09-22_六域二次根治五块收官.md`、`NEW_WINDOW_PROMPT_2026-09-22.md`——均为已执行完毕的交接书/开窗提示词，当前状态单一真源为 `docs/HANDOFF_REPORT.md`。
- **随批清理（污染引用）**：
  - `BOARD.md` 当前窗口登记表：15 行已完成/已卸窗历史行移除（AX/AX-R/selftalk/W5-abc/audit/ci-fix/R3-W1~W4/W13–W17/W2软著/W3多模态/W4验证），只留主检出 + W1 论文/CS 实证线两行活跃窗口；头部「再读 TASK_PACKAGES.md」改指 `docs/HANDOFF_REPORT.md`；阻塞登记表 SPRINT §12 行清理（六项已全解决）；
  - `docs/README.md`：删 stages/ 与 board/TASK_PACKAGES.md 两行入口，history/ 描述补新归档件；
  - `tests/test_w12_character_templates.py` docstring、`tests/test_hot_topics.py` 注释：两处死链改指清理批说明（纯注释，非运行时依赖）。
- **验证**：全仓 grep `TASK_PACKAGES|TASK_PACKAGE_Q|TASK_PACKAGE_W12|W3_HANDOFF_WIRING|SPRINT_2026-09|HANDOFF_2026-09|NEW_WINDOW_PROMPT` 残留仅存于 history/ 归档件与 DECISION_LEDGER/BOARD 追加区历史原文（按「历史记录保留原文」纪律不动）；删除件均可经 git 历史追回。

## [2026-09-28] 历遍批（W18）：memory_ext 整包 + scene_narrator + 死配置层整删

- **删除（模块/文件）**：
  - `memory_ext/`（`__init__.py` + `mem0_backend.py`）——mem0 兼容第二 RAG 记忆真源；
    W4 缺陷 G（09-27）裁决「停用+防复活」后全仓零消费者，本批按用户历遍令整删。
    配套删除 `orchestrator/_init_mixin.py` 装配桩 `_init_memory_ext`（含调用点）。
  - `shisi/ase/scene_narrator.py`——AST 死码扫描命中：顶层与惰性 import 双口径全仓
    零引用，无字符串动态装载点。
- **删除（配置层）**：
  - `config/system.yaml` `memory_ext` 段与 `character_card` 段（后者对应包已于批6b
    项10 整删，段成化石）；
  - `observability/config_models.py` `MemoryExtConfig` / `CharacterCardConfig` 两模型
    及 `SystemConfig` 对应字段（字段零读者；`config_manager` 按 model_fields 合并，
    段出库后无行为差），`observability/__init__.py` 同步去导出；
  - `shisi/config.py` `_apply_env_overrides` 三枚悬空 env 映射——
    `AIYU_MEMORY_RECYCLE_DAYS`（映向已删的 memory_ext 段；BOARD 09-28 登记项）、
    `AIYU_CHARACTER_MAX_ACTIVE`、`AIYU_CHARACTER_DEFAULT`、`AIYU_WECHAT_RATE_LIMIT`
    （`get_config` 实扫全仓无读者；affinity 五键与 sticker.max_file_size_mb 有读者
    保留）。
- **契约升级**：`tests/test_w4_memory_ext_disposition.py` 由「禁用+置 None」三例改写
  为「不存在即不得复活」三例（包目录/配置段/装配桩各钉一枚）。
- **依据与验证**：AST 机械扫描 + 逐条人工取证（含 `character_card_id` DB 列与
  `normalize_character_card` 等同名词根排除）；`test_w4_memory_ext_disposition` +
  配置邻域 `test_config_manager`/`test_config_permissions`/`test_w6_config_effectiveness`
  21/21 绿；全量五分块见 LOG 当日条目。
- **测试污染根治（同批）**：`tests/test_invite_codes.py` 注册流未沙箱卡目录，每轮
  回归向真实 `config/characters/` 净增 2 张模板克隆卡（gitignored 不可见；本窗实测
  41→43→49 累积）。按 `test_consent.py`（cc64a92）同纪律补 autouse 沙箱夹具，
  8 张污染卡隔离至 `_quarantine/w18_testclone_2026-09-28/`（开发库三查零引用），
  卡数回 41；`test_w18_traversal_fixes.py` 增机械守卫（凡真实起 app 打
  register-invite 的测试必须声明 `CHARACTERS_DIR` 沙箱），突变验红命中。

## [2026-09-27] W9（D6/D12）：ToneMimic 编排侧控制链删除

- **删除**：`orchestrator/_init_mixin.py` 三处——`from my_character.tone_mimic
  import ToneMimic`、`self.components["tone"] = ToneMimic(chroma_path=...)`
  （启动期 Chroma/ONNX 装载）、`ShisiKnowledgeAdapter(tone_mimic=...)` 实参与
  `persona_extractor.set_tone_mimic(...)` 注入；`api/run_api.py` 组件健康注册
  的 `("tone_mimic", ...)` 行。
- **依据**：生产聊天链对 `components["tone"]` **零读取**——检索产物里的
  `style_examples` 已于审计 item47 判死（context_budget 与 persona 风格层均
  不消费该键），`PersonaEngine.tone` 仅自用 health_check；唯一活跃消费者
  `api/routers/training_routes.py`（/api/training/test|apply 克隆摄入）自带
  **按需构造回退**（`_live_tone_mimic` 无编排实例时自建），删除装配后功能
  完整。适配器形参 `tone_mimic=None` 保留（W2 测试钉住兼容 kwargs）。
- **不删**：`my_character/tone_mimic.py` 模块本体（training 摄入仍在用）、
  `memory_ext/` 包（W4 缺陷 G 已裁决「停用+防复活」，整包删除待迁移裁决，
  本窗不推翻既有处置）。
- 验证：`tests/test_p2_batch6_persona.py::test_tone_mimic_add_conversation_still_alive`
  继续绿（add_conversation 经 training 链仍存活）；受影响面
  test_connection_lifecycle / test_ops_lifecycle 31 通过。

## [2026-09-27] W4 缺陷 G：memory_ext 第二套记忆真源停用

- `config/system.yaml` `memory_ext.enabled: true → false`。该模块（mem0 兼容
  Chroma `long_term_memories`）宣称自动 LLM 提取，实际 `add` 原样写向量；
  全仓仅装配与 health 探测，**无生产 CRUD 消费者**，却与 `shisi/memory`
  主记忆并行构成第二套 RAG 真源。
- `orchestrator/_init_mixin.py::_init_memory_ext` 改为恒 `components["memory_ext"]=None`，
  不再 `MemoryEnhancer(...).initialize()`。打开配置开关也不会静默接上第二套库。
- **未整包删除 `memory_ext/`**：保留源码供后续「迁移到主记忆或删除」裁决；
  在此之前禁止两套并行接线。恢复装配的前提=迁移完成或用户明确批准删除。

## [2026-09-27] W3 缺陷 H：ASE 知识装配的死块与跨角色回落

- 删除 `orchestrator/_init_mixin.py::_init_ase_and_scheduler` 内「候选 C：注入知识分享
  函数」整块（29 行）。`self.components["ase"]` 在上一行恒为 `ASEHub`，块内
  `if isinstance(ase_inst, ASEHub): pass` / `elif ase_inst is not None:` 的 else 分支
  不可达（09-22 六域批次把 hub 级 setattr 收成 `pass` 后，本块只剩注释壳）；
  真实注入唯一 owner 是同函数的工厂 `_inject_ase_knowledge`。
- 同块连带删除 `_active_cid()`（回落 `shisi_reg.character_manager.get_active_id()`
  ——全局活跃角色），`_inject_ase_knowledge._share` 里同名回落一并去除：解析不到
  角色时改为**不读**，不再把别人角色的知识当本会话谈资（多用户串内容）。
- 验证：`tests/test_w3_knowledge_proactive.py` 新增装配 3 例（resolver 必须带
  user_manager、切角色按读取时重解析、无绑定不得读全局）；突变验红 4/4 命中
  （不传 manager / 用创建时快照 / 不排除身份字段 / 回落全局活跃角色各自转红）后
  逐字节还原；主动域+编排 13 文件 285 通过 / 0 失败。

## [2026-09-27] W6 配置生效与可信工具：tracked 运行时开关文件迁出源码树

- 删除 `plugins/plugins.json`（git tracked，内容为空骨架 `{"plugins": {}}`）：
  它是旧插件开关的「运行时存储」，但全仓唯一读写方是 `/api/plugins/*` 路由——
  开关无任何运行时消费者（W6 缺陷 F），且生产环境每写一次开关就让服务器
  工作树变 dirty，阻断后续 `git pull`（remote-pull-verify-landing 同类隐患）。
  插件与工具的运行时开关统一迁往 `data/runtime_switches.json`
  （gitignored，唯一 owner `tools/tool_state.py`，dispatch 侧真实消费）。
  删除前全文已读：仅空骨架，无历史数据需迁移。

## [2026-09-26] 对话归属重构拆除的错误机制

- 删除 `shisi/memory/legacy/diary_summarizer.py`：除包导出外无消费者，重复实现无持久化、硬编码角色名；包导出统一到现役 `_legacy_diary_summarizer`，不保留墓碑转发。
- 删除人称猜测式输出截断、摘要按条数缓存、历史空角色懒认领、反思共享结果缓存、向量先LIMIT后过滤的旁路。
- 删除伪流式先调用普通入口写全文再发送的分叉；统一定稿、传输确认及中断落库。
- 删除提醒角色名与ID双resolver、微信重复拆条发送循环、画像inflight直接丢后续更正、用户模型失败借平台凭证的分支。
- 删除事实bigram/子串自动合并、相似即丢弃新事实、部分文本删除规则；删除用ID或精确事实。夜间curator合并也统一此判据，停止每夜无依据提高全部事实置信度。
- 删除主动dry_run先生成再丢弃路径及错误说明；紧迫度早于生成更新，干跑不调用LLM。
- 存量私人历史、回收站、ADR及既有日志未清洗；本地修改未部署。

## [2026-09-21] persona 域死码清单整批删除（P2 批6b 项10，审计 :149）

### 删除对象与证据（逐项 grep 调用面证实；含 `.get("键")`/引号键/测试/脚本/tools 全搜）
- **PersonaEngine 死 API**（`my_character/persona_engine.py`）：
  `build_complete_prompt`（零调用）及其独占下游 `build_system_prompt`——连带
  `_prompt_cache`/`_base_prompt_cache` 两级缓存、legacy/enhanced 双分支、
  `_build_legacy_prompt`/`_build_layered_prompt`/`_build_base_layer`/
  `_build_memory_layer_from_history`；`validate_response`/`auto_correct_response`/
  `check_anchor_consistency`（三公开方法零调用）；`evolve`/`evolve_dimension`/
  `rollback_to`/`auto_evolve`（演化写路径零调用；`evolve_dimension` 唯一调用者是
  死模块 evolution_engine）。**保留**：`_evolution_log` + `get_evolution_log`
  （`/api/persona/evolution-log` 经项9④委托为活路径）、`check_consistency`、
  schema/_dynamic_anchors/_consistency_checker 挂线、四个公开分层 builder
  （persona_service 注入层消费）。
  ⚠️ **已知限制登记**：演化写路径删尽后 `_evolution_log` 恒空 → 该端点返回空表
  （端点 200 不再 500，语义为「尚无演化记录」）。
- **整文件删除 9 个**（生产零读者，仅剩 `__init__` 导出或死分支互引）：
  `my_character/enhanced_prompt_engine.py`（仅被死分支引用）、`contextual_behavior.py`、
  `style_enhancer_v2.py`（`_style_enhancer_v2` 赋值后无使用）、`evolution_engine.py`、
  `emotion_memory.py`（仅类型注解）、`persona_evaluator.py`（全仓无实例化）、
  `anchor_protection.py`、`constraint_validator.py`（宿主方法删后孤立）；
  根包 `character_card/`（6 文件——项9⑤ 挂线删除后整包零 import；其
  `integration.py` 目录 mtime 过期缺陷随包消亡）。
- **DynamicAnchorSystem 强化回路**（`my_character/dynamic_anchor.py`）：
  `should_reinforce`/`generate_reinforcement`/`_reinforcement_counter`/
  `_reinforcement_interval`/`AnchorCheckResult.reinforcement_needed`/
  `anchor_config` 形参（零消费者，唯一使用方是已删 enhanced 死路）；
  `persona_schema.AnchorConfig` 独占两字段 `reinforcement_interval`/
  `max_reinforcement_length` 一并清除。
- **EmotionEngine 风格修饰器双接口**（`emotion_engine.py`）：审计钉
  `get_style_modifiers` 零调用；**穷举同模式**发现 `get_emotion_style_map` 同样零调用
  （其独占消费模块级 `EMOTION_STYLE_MAP`，三件一并删除）。
- **`persona_service._build_chat_history`**：零调用滞留函数（既有反向钉
  `test_prompt_role_and_memory_quality:83-85` 语义不变，保留）。
- **CharacterService 全链**（审计「类无实例化点」证实：`CharacterService(` 全仓零）：
  `shisi/application/character_service.py` + `application/__init__` 导出 +
  `api/registry.py` TYPE_CHECKING 导入与 `character_service` 字段 +
  `app_factory.py` components 挂线与 `/api/shisi/status` 模块名 +
  `optimized_orchestrator._character_service` 属性（零读者）。
- **prompt_mode 管线拆除**（唯一分支点在死路 `build_system_prompt` 内，
  传什么都不影响）：`PersonaEngine` 形参/属性/日志/to_dict/health_check、
  `_init_mixin` 读取透传、`config/system.yaml:190` 键、
  `utils/health_check.py::_HEALTH_OK_KEYS` 两枚失效键
  （`prompt_mode`/`base_prompt_cached`）。

### 审计误报更正（删前核实现状驳回一条）
- `ToneMimic.add_conversation` 原列「零调用」——实为
  `api/routers/training_routes.py:169`（/api/training/apply 克隆摄入）**在用**，**保留**；
  防误删钉 `test_tone_mimic_add_conversation_still_alive`。

### 反向钉防复活
`tests/test_p2_batch6_persona.py` 新增 10 钉（死模块 find_spec、PersonaEngine 死/活
API 双向钉、prompt_mode 管线、_evolution_log 无写者、强化回路、风格修饰器双接口、
_build_chat_history、CharacterService 全链、character_card 包、add_conversation 存活）；
`tests/test_local_time.py` 删除随宿主消亡的 TimeContext 两用例并在静态防护目标表除名。

### 验证
- 定向套件 **65 + 242 + 119 通过 / 0 失败**（persona/shisi/api/my_character 全消费者面）；
  `create_api_app` 内省端点数不因本批变化（无路由删除）；ruff 全仓 0 错；
  **突变验红 4/4**（复活死模块文件 / reinforcement_needed 字段 / prompt_mode 形参 /
  registry character_service 字段，逐条打红后精确撤销）。

### Impact
- 删除死代码约 **2600+ 行**（9 文件 2100 行 + persona_engine 内 500 行 + 分散件）；
  PersonaEngine 职责收敛为「画像 + 分层构件 + 锚点/一致性」，三版并存化石清零。

**Reversible**: git revert 即恢复；无 DB/配置迁移（system.yaml 死键删除，读者已消亡）。

## [2026-09-21] orchestrator 角色卡挂线删除（P2 批6b 项9⑤）

### 删除对象与证据
- `orchestrator/_init_mixin.py::_init_character_card`（阶段 5 整方法 + initialize 调用点）
  - **零读者挂线**：其唯一产出 `components["character_card"]`（CharacterCardAdapter 实例）
    与 `components["card_mode"]` 全仓 grep（含 `.get("` 与引号键名两种取法）——除挂线
    自身写入外**无任何读取者**；tests 亦无引用
  - 角色卡运行真源是 `persona_service._load_character_card` 直接读
    `config/characters/*.json`，与该适配器并行存在且从未被后者使用
  - `character_card/` 包本体暂留（其 `integration.py` mtime 失效缺陷与包生产面
    清点归 6b 项10 死码批次）；本项只拆 orchestrator 侧无人读的装配线
  - 反向钉防复活：`test_p2_batch6_persona.py::test_character_card_wiring_removed_from_init`

### 同批修复（审计 :139 persona P2 ①-④）
- **① verify_anchors 自比同义反复**：`persona_engine.py:366` 旧遍历 `_anchor_hashes`
  自身、把基线文本重哈希与存的值比较→恒真。改比对 `_persona["core_anchors"]`
  现值哈希集 vs 冻结基线哈希集（增/删/改均可检出）；回归 +3
- **② 一致性修正回路**：`coupled_style` 在全部构造点接线（新增共享归一
  `consistency_checker.normalize_emotion_for_coupler`/`couple_style_for`，
  `_build_emotion_style_segment` 同源复用）；修正触发增**硬违规旁路**——四维加权
  <0.4 数学上几乎不可达（style 下限 0.75），自称AI/危险建议从不触发重生成，
  persona 维度违规即旁路进修正分支；流式后台日志同口径
- **③ emotion.yaml 死配置**：生产 `EmotionEngine` 过去不收 config（唯一收 config
  的路径是 PersonaEngine 永不执行的自建兜底，且 `get("emotion")` 构造时序上恒 `{}`）；
  `_init_emotion_persona_tone` 显式传 `load_emotion()`，引擎内把 `emotion.decay`/
  `affection` 两段提升为平铺参数表（读键平铺、文件分层，旧嵌套原样存下恒回落默认）
- **④ /api/persona/profile 与 /api/persona/evolution-log 500**：端点直读
  `orch._persona.profile` / `.get_evolution_log`，PersonaService 缺委托 → AttributeError；
  补 `profile`/`style_coupler` 属性与 `get_evolution_log`/`check_consistency` 委托
  （后者顺带修复流式兜底分支 `hasattr(persona_service, "check_consistency")` 恒 False
  → 默认角色后台一致性检测整段落空）

### 验证
- `test_p2_batch6_persona.py` **30 通过**（+13 用例）；受影响 33 文件合跑
  **546 通过 / 3 跳过 / 0 失败**；ruff 改动 7 文件 0 错
- **突变验红 4/4**：M1 verify_anchors 恒真→漂移用例双红；M2 摘旁路→硬违规红；
  M3 摘 coupled_style→接线钉红；M4 回退扁平化→KeyError 红；全部精确复原

### Impact
- 删除死挂线约 32 行；锚点完整性检测从恒真变可检出漂移；硬违规可触发重生成；
  emotion.yaml 参数改为真实生效（默认文件数值与引擎默认相同，行为不变、可配置性恢复）

**Reversible**: git revert 即恢复；无数据迁移。

## [2026-09-21] memory_pipeline 死异步检索路径删除 + ForwardManager 落库（P2 批6b 项8）

### 删除对象与证据
- `shisi/memory/legacy/memory_pipeline.py::retrieve_context_async`（:598-719，约 120 行）及其独占的
  `_context_cache` / `_context_cache_max` / `_cache_lock` / `MemoryConfig.cache_ttl`
  - **生产零调用**：全仓 grep `.retrieve_context_async(` —— 除测试外唯一"调用者"是
    `shisi/application/memory_service.py::retrieve_context_async`（同批删除的零调用薄包装，
    其自身到 `asyncio.to_thread(self.retrieve_context)` 根本不走 pipeline 异步版）；
    生产检索链唯一入口 `optimized_orchestrator.py:833` 走**同步** `retrieve_context`
  - 缓存面只服务于该死路径（P1-17 曾把无界 dict 收敛为 LRU，本批连宿主一并删除）；
    `daily_maintenance` 第 4 步 clear 与 `test_local_time` 的 async 静态钉同步移除
  - 反向钉防复活：`test_p1_batch4a_memory.py::test_pipeline_dead_async_context_cache_removed`

### 同批修复（审计 :147 后半句）
- `shisi/memory/forward_manager.py::ForwardManager` 旧为**纯进程内 list**——前端
  「转发收藏」端点（`api/routers/memory_routes.py:76`）的转发历史**重启即丢**。
  改 sqlite 落库：新表 `memory_forwards`（`shisi/migrations.py` 12→**13 表** +
  `idx_memory_forwards_to`），`_conn()` 建表自愈；写侧保留上限 `_MAX_LOG=1000`
  （旧 list 亦只增不减）；`get_forwards` 键名兼容（`from`/`to` 别名，测试零改语义）。
  回归 +2：`test_forwards_survive_restart` / `test_log_bounded`；
  `test_shisi_features`/`test_modules` 的 ForwardManager 夹具改 tmp_db（旧 `ForwardManager()`
  无参构造在测试里会直写真实 `data/sqlite.db`）。

### 验证
- `test_memory_pipeline / test_p1_batch4a_memory / test_local_time / test_shisi_features /
  test_modules / test_memory / test_shisi_migrations / test_user_isolation_chain`
  **217 通过 / 0 失败**；ruff 改动 9 文件 0 错

### Impact
- 删除死代码约 140 行；转发历史由易失变持久（行为增强，端点契约不变）

**Reversible**: git revert 即恢复；`memory_forwards` 表留在 DB 无消费者即无害。

## [2026-09-21] llm_provider/prompt_template_manager.py 零调用死文件删除（P2 批6b 项4）

### 删除对象与证据
- `llm_provider/prompt_template_manager.py`（`PromptTemplateMgr`）
  - **零调用**：全仓 grep `prompt_template_manager` / `PromptTemplateMgr` / `PromptTemplateManager` —— 除自身与 `大创赛报名以及后期发展/` 软著归档复制件（不入库）外**无任何 import/实例化/测试引用**；`llm_provider/__init__.py` 不导出
  - **文档虚报**：`CODE_GRAPH.md` 标其 "54 fan-in / OptimizedOrchestrator to prompt_template_manager 14"——代码实况为 0，属陈旧/虚构度量，终局文档对齐批统一清除；`docs/CODEMAPS/MODULES.md` 行本次已删

### 验证
- 删除后 import 面零报错（`pytest` 相邻套件 + `ruff check llm_provider/` 绿）

### Impact
- 删除 1 文件；零行为变更

**Reversible**: git revert 即恢复。

## [2026-09-21] shisi/ase/trigger_engine 死桩删除（P2 批6b 项3）

### 删除对象与证据
- `shisi/ase/trigger_engine.py`（252 行，五类触发器 + TriggerEngine）与 `tests/test_shisi_ase.py`（148 行，全部为该死桩的 dataclass 构造测试）
  - **零调用**：全仓 grep `check_time_triggers / check_stage_triggers / check_affinity_triggers / check_event_triggers / check_idle_triggers / register_default_triggers / get_all_triggers` **无任何调用者**；`get_all_triggers` 本身就是 `return []` 死桩
  - 唯一"使用"是 `WeChatProactiveMessenger.__init__` 构造一个实例并挂 `trigger_engine` 属性——该属性全仓无人读取 → 一并移除 import/字段/属性
  - 现役主动消息链路（`proactive/ase_engine.py` + `scheduler`）从不经过此引擎

### 同批修正
- `shisi/ase/__init__.py` docstring 去除"多类型触发器"能力宣称（虚假声明）
- `docs/CODEMAPS/MODULES.md` 删除 `knowledge/legacy/` 行（上条已删模块）与 `ase/` 行中的 `trigger_engine.py`

### 验证
- `tests/test_wechat.py` / `test_integration.py`（WeChatProactiveMessenger 现役接口）全绿

### Impact
- 删除 2 文件 + 死属性；现役主动消息行为零变更

**Reversible**: git revert 即恢复。

## [2026-09-21] shisi/knowledge/legacy（RAGEngineV2 整包）+ test_rag_engine 删除（P2 批6b）

### 删除对象与证据
- `shisi/knowledge/legacy/`（`__init__.py` + `rag_engine.py`，313 行）与 `tests/test_rag_engine.py`（613 行）
  - **零生产消费**：全仓 grep `RAGEngineV2(`、`use_legacy_rag`、`knowledge.legacy` —— 除自身与其测试文件外**无任何 import / 实例化**；`orchestrator._init_mixin._init_rag` 无条件构造 `ShisiKnowledgeAdapter`，注释所述"use_legacy_rag=True 时内部委托"从未存在（垃圾注释，已同步更正）
  - **配置开关是假的**：`config/system.yaml` 的 `rag.use_shisi_rag` 代码从不读取做分支（仅 config 持久化测试透传），yaml 注释已改为如实描述
  - **模块本身带缺陷**：其 `BM25Index` 中文分词用 `\w+` 整段匹配，中文查询 token 与 2-gram 语料 token 无交集 → 中文召回≈0（审查报告 6b 项2）；现役检索真源是 `shisi/knowledge/retriever.py`（BM25Retriever/KeywordRetriever），修复无消费方，删除即根治
  - `legacy/__init__.py` 自称"仍在活跃使用"为**虚假声明**（与 v1.10 删除 shisi/api/v2 时 `docs` 旧裁决被推翻同型）

### 同批修正（非删除）
- `orchestrator/_init_mixin.py` `_init_rag` 注释更正（不再宣称存在 legacy 委托）
- `config/system.yaml` rag 双轨注释更正为"历史开关、代码不读取"

### 验证
- 删除后 `ruff check`（改动文件）+ `tests/test_shisi_knowledge.py`/`test_knowledge_order.py`/`test_config_manager.py` 全绿
- 端点数不变（legacy 包从未挂载/接入路由）

### Impact
- 删除 3 文件；**零行为变更**（无调用者）；测试收集数 −（test_rag_engine 用例数），终局基线口径随之刷新

**Reversible**: git revert 即恢复；无数据迁移。

## [2026-09-21] importance_scorer 无隔离旧副本三类删除（P1 批4a · 审查报告 item 17）

### 删除对象与证据
- `shisi/memory/legacy/importance_scorer.py` 内的 `ForgettingManager` / `ConflictDetector` / `CrossSessionReasoner` 三个旧副本类（共 ~70 行）
  - **零消费**：全仓 grep 确认无任何模块从 `importance_scorer` 导入这三类；现役实现分别在同包 `forgetting_manager.py` / `conflict_detector.py` / `cross_session_reasoner.py`（`memory_pipeline` 实际使用的即后者）
  - **危害**：与 `legacy/__init__.py` 旧导出叠成**双实现地雷**——旧副本的 `get_pending_events` 全表返回、`check_conflict` 不带 `user_key`，一旦 `from …legacy import ConflictDetector` 拿到旧版本即静默回到跨用户串扰语义（v1.28 隔离根治的反向通道）
- 联动修正：`legacy/__init__.py` 三类导入改指向现役独立模块（唯一真源），并加注释禁止回退

### 验证
- `tests/test_p1_batch4a_memory.py::test_legacy_exports_point_to_live_modules`（导出身份断言）+ `test_importance_scorer_old_copies_removed`（旧副本不得复活）
- 分块回归：test_memory / 隔离 / proactive / agent-plane 套件全绿（12+134+103 passed）

## [2026-09-18] shisi v2 死模块删除 + 假端点改 501（用户裁决「三项全做」）

### 删除对象与证据
- `shisi/api/v2/`（6 文件：`__init__.py` / `character_routes.py` / `health_routes.py` / `migration_routes.py` / `persona_routes.py` / `schemas.py`）
  - **零挂载**：`v2_router` 在全仓无任何 `include_router` —— `app_factory.create_api_app()` 仅调 `setup_shisi` → `registry._mount_routes`，该函数只挂 8 组 v1 路由
  - **零消费**：全仓 grep `api.v2` / `api/v2` / `v2_router` / `from .v2`，除自身外只命中文档引用（AGENTS Owner Map、CODE_GRAPH 分层表、CODEMAPS ×2）、本日志早先的保留裁决、LOG 待裁决条目 —— **无任何代码 import**
  - **推翻早先裁决**：早先"保留待将来集成"的结论见下方 Files NOT Removed 段的 ⚠️ 更新标注
- 同步文档 4 处引用移除：`AGENTS.md` Owner Map / `CODE_GRAPH.md` 分层表 / `docs/CODEMAPS/DATABASE.md`（整行）/ `docs/CODEMAPS/MODULES.md`（整行）

### 修正（非删除）
- `shisi/api/memory_routes.py::delete_memory` —— 由「回 `已移入回收站（30天保留期）` 但**不做任何事**」改为 `confirm=true` 时 **501 Not Implemented**；**保留未确认时的 400 前置校验**（既有契约，见 `tests/test_integration.py::test_delete_requires_confirm`，故无需改测试）。**谎报成功比显式失败更危险**（调用方会误以为数据已妥善处置）。依据：`memory_recycle_bin` 表已存在于 `shisi/migrations.py`，但删除链路从未落地
- `shisi/api/memory_routes.py::unfavorite_memory` —— 签名 `(fav_id, character_id="", memory_id="")` 中 `fav_id` **被完全忽略**（实调 `unfavorite(character_id, memory_id)`，而后者两参数均有空默认值 → 可被无参省略调用，行为未定义）。改为 `fav_id` 唯一判据，新增 `FavoriteManager.unfavorite_by_id(fav_id)`

### 验证
- `ruff check .` → All checks passed（0.16.8，与 CI 同版本）
- 行为实证：临时库写入 3 条收藏 → `unfavorite_by_id` 首删 `True` / 重删 `False` / **邻居角色未被误删**；HTTP `DELETE /favorite/999999` → 200 `success:false`；`DELETE /memory/x?confirm=true` → **501**
- `pytest -q` → 1060 passed / 4 skipped（删除 6 文件后零回归）

### Impact
- 删除 6 文件（v2 死模块）；**端点总数不变**（v2 从未挂载）
- 唯一行为变更：1 个端点由假成功改 501。前端 `frontend/src/` 对 `/api/shisi` **零引用**，无消费方受影响

---

## [2026-09-17] 死代码清洗（用户裁决"死代码可以直接清洗掉"）

### 删除对象与证据
- `frontend/src/components/shared/Badge.tsx`（27 行）：零消费——storyline 三件用 `common/Badge`，admin 用 `UserBadges`；`shared/index.ts` 导出无引用方。删后 tsc 0 错/vitest 87 绿
- `frontend/src/store/chatStore.ts` + `frontend/src/api/chat.ts`：僵尸聊天域——`setConnected` 零调用（侧栏"已连接"圆点恒 false 撒谎）；Sidebar/MobileDrawer 改接 `useWechatStatus` 真源（React Query 30s 轮询+SSE）；`emotionState/emotionTrend` 两个活函数迁入 `client.ts` 存续；孤儿类型 `ChatMessage/ChatResponse` 一并移除（EmotionState 原定义在 types/api 首行，未动）
- `shisi/wechat/command_handler.py` + `command_parser.py`：微信指令系统（"切换角色：xxx"等指令集）——生产消息链路**从未接线**（仅 registry 实例化，wechat_connector/UserManager 零调用），用户裁决角色切换走 web 控制台（activate→wechat_bindings 已于同日接线）
- 测试联动：`test_wechat.py` 25→7（指令 Parser/Handler 用例随模块移除，sticker/proactive_messenger 测试保留）；`test_tool_health.py` TestCommandHandlerSendSticker 2 用例；`test_integration.py` wechat_handler 断言 3 行；`shisi/api/registry.py` 装配段 + `api/app_factory.py` status 元组同步

### 登记未删（悬空但有保留理由，待后续裁决）
- `shisi/wechat/proactive_messenger.py`：registry 装配但生产主动消息走 `proactive/scheduler.py`——留观
- `shisi/wechat/sticker_adapter.py`：前端表情包为未立项功能（STICKERS-1），立项时可能复用

---

## [2026-09-15] 事故残骸与过期恢复产物清扫（用户指令"临时产物垃圾清除干净"）

- `.git.broken-0006/`：09-14 主仓 .git 损毁事故的残骸备份（实测 0 字节空壳）——事故已复盘入档、主仓已重建并三端同步（本地=GitHub=服务器），残骸无恢复价值
- `data.空库备份-0015/`（933KB）：恢复期生成的空库备份，gitignored，被 seed 流程的新备份体系取代
- 以上均不入 git 历史（未跟踪/被忽略状态删除），DELETION_LOG 本条即唯一留痕
- 附带清扫（仓库外工作区）：论文区模板解包临时目录 4.5MB、PPT 工作区 tmp/ 25MB 及过期审计产物、旧设计变体 pptx/pdf（已被高级视觉重构版取代）

# Code Deletion Log

## [2026-09-15] verify 双仓回收（用户裁决：「最最最最重要的：对这些仓库进行回收和删除」）

### 删除对象
- `D:/Desktop/ai-girlfriend-verify`（W4 验证窗幸存副本，6.4MB/584 文件）
- `D:/Desktop/ai-girlfriend-verify-backup-2327`（23:27 保全备份，5.5MB/592 文件）

### 删除前全读清扫（防零损失）
- 全量盘点：与主仓 diff 后「它们独有」的文件仅 13 个——W3 窗调研文档 2 份（已救回至 `docs/research/`）、孤儿 `.git` 指针 ×2（指向主仓重建前 worktree 注册，本就失效）、`_diag*.txt` ×10（事故恢复期临时探针输出，逐个过目确认为一次性诊断，事故叙事已由 `verification/INCIDENT-*.md` 承载）
- 价值物已先行并入主仓：W4 232 行测试（d74a8e6 随收编入 main）、W4 验证报告与事故报告（4e17d81）、BOARD 幸存条目（恢复时已并）
- 两目录 `.git` 均为 69B 文件非仓库本体 → 无需 git rm，直接目录删除

### 验证
- 删除后 `ls D:/Desktop` 仅剩 `ai-girlfriend`（主仓）与 `ai-girlfriend-code`（W3 worktree，分支已收编，保留待卸窗）

## [2026-08-28] FEATURE_MAP 清除（用户裁决：严重错误）+ 配色体系迁移

### 决策依据
- 用户裁决「FEATURE_MAP F-01~F-15 有严重错误请彻底清除」；功能对齐意图基准改为 docs/history/ 历史设计文档（用户原始想法记录）
- 配色裁决：弃马卡龙粉/蓝/绿，改暖黄/海盐蓝/薄荷青浅色系

### ⚠️ 2026-08-28（晚）部分撤销：READING_REPORT 群恢复
- 用户质询"没有完全读取就删除？？"成立——删除时仅凭文件名/年龄判定，未全文阅读
- 已从 git 历史恢复全部 14 份 READING_REPORT_* + inventory/file-inventory.md，**逐份全文复读**（约 2000 行）
- 复读判定：全部为高质量深度架构档案（非过期快照，内容未被收编）→ **全部保留**，docs/README 归位为"模块深度档案 derived·长期有效"
- 唯一维持删除：docs/FEATURE_MAP.md（用户裁决内容严重错误，非阅读判定）
- 教训入宪：project-governance skill 新增"删除前必须全文读完"铁律

### Files Created
- `docs/FUNCTION_INVENTORY.md`（新 truth：页-功能点编号功能清单，代码实况逐页读出 × 历史意图对照，含 GAP-1~5 差距清单）

### Files Modified（配色迁移，frontend/src 全库）
- `index.css`：@theme 三族重定义（yellow #FDE68A 系 / blue 海盐 #BAE6FD 系 / mint #99F6E4 系）+ primary(暖黄)/accent(海盐蓝) + bg 渐变(#FFFBEB/#F0F9FF/#F0FDFA) + success 同薄荷青
- 5 个文件类名迁移：macaron-pink→macaron-yellow、macaron-green→macaron-mint（tsx/css 全库，残留 0）
- `ParticleCanvas.tsx`：粒子双色 hex 同步
- 真源链：AGENTS §1.3 坐标系、VISION 分工声明、docs/README 索引、DECISION_LEDGER SP-2/SP-10

### Verification
- tsc --noEmit 0 错误；vitest 59 passed；旧色值 grep 零命中；macaron-pink/green 残留 0

---

# Code Deletion Log

## [2026-08-28] 语音域 MiMo-only 收敛（用户裁决 A：全语音域只留 MiMo）

### 决策依据
- 用户裁决：语音克隆只保留 MiMo TTS → 选定 A 口径（全域收敛，保留 MiMo fallback_local 本地兜底）
- 前端本就 MiMo-only（07-27 reinit 收敛），本次清后端四引擎与其依赖面

### Files Deleted
- `voice/edge_tts_provider.py` / `sovits_provider.py` / `cosyvoice_provider.py` / `bert_vits2_provider.py`（4 个 TTS provider）
- `voice/voice_training.py`（GPT-SoVITS LoRA 音色训练器；克隆改走 MiMo voiceclone API）
- `shisi/api/training_routes.py`（/api/shisi/voice/training/* 4 端点，零前端消费）
- `tests/test_voice_training.py` / `tests/test_emotion_tts.py`（对应测试）

### Files Modified
- `voice/tts_manager.py`：单引擎重写（initialize 只装 MiMo；删多引擎降级循环与 edge 专属情感注入；删 emotion_mapper 形参）
- `voice/mimo_tts_provider.py`：`fallback_local` 重写——原四级本地引擎链（已删）改为 Windows SAPI 本地合成（零额外服务，非 Windows 返回 None）
- `voice/__init__.py`：导出面收敛为 TTSManager/TTSProviderBase/MiMoTTSProvider
- `orchestrator/_init_mixin.py`：去 EmotionVoiceMapper 注入
- `api/routers/voice_routes.py`：默认引擎 mimo-tts；`GET /voice/speakers` 返回 MiMo 预设音色（原三引擎发音人表删除，端点零 UI 消费）；test 端点去 switch_engine
- `shisi/voice/emotion_tts.py`：删 EmotionVoiceMapper 整类（Edge 专用 rate/volume 体系）；`shisi/voice/__init__.py` 导出同步
- `shisi/api/registry.py`：删 training_manager 装配与路由挂载
- `shisi/wechat/command_handler.py`：删 switch_engine("gpt-sovits") 联动
- `config/system.yaml`：删 edge-tts/cosyvoice/gpt-sovits/bert-vits2 四配置块；engine 注释收敛
- `pyproject.toml`：删 edge-tts 依赖；新增可选组 `win-tts-fallback`（pywin32，SAPI 兜底）
- `tests/test_voice_manager.py` / `test_character_voice.py` / `test_modules.py`：引擎名语义对齐 mimo-tts

### Impact
- API 端点：198 → **194**（shisi 语音训练 -4）
- Python 测试：1030 → **1015** + 1 skipped（-15）；vitest 59 不变
- 语音能力边界：合成/克隆/设计 = MiMo Cloud 全托管；云故障 → Windows SAPI 离线兜底；放弃跨厂商容灾（用户知情裁决）
- 音色绑定数据兼容：`engine` 字段历史值（edge-tts 等）仍在存储中，读取时引擎维度已不生效（switch_engine 移除于 test 路径）

### Verification
- `python -m pytest -q` → 1015 passed + 1 skipped（2026-08-28 实跑）
- `npx vitest run` → 59 passed；tsc 0 错误
- create_api_app 实扫 194 端点；`grep -rn "edge-tts|sovits|cosyvoice|bert-vits2|voice_training"` 代码层零命中（仅历史标注注释）

---

## [2026-08-28] 微信克隆服务端管线移除 + 启动部署脚本删除（用户裁决：本地提取 + JSON 上传）

### 决策依据
- 用户 08-28 裁决：微信克隆解密必须在**用户登录微信的本地环境**进行，不可能在云服务器/网站上进行；服务端只接收本地工具导出的聊天记录 JSON
- CreateRole 克隆 tab 已具备「三工具教程 → 本地运行说明 → JSON 上传分析」完整形态，为唯一克隆入口；服务端提取路径全部为死代码
- weclone_adapter/ 三件、start_*.cmd ×3、deploy_ai_girlfriend.bat/.ps1 为**用户本人删除**，本条目补登记；其余为本会话按裁决执行

### Files Deleted（用户删除，会话确认）
- `weclone_adapter/__init__.py` / `adapter.py` / `style_profiler.py`（WeClone 适配层：服务端 extract/clone/style 分析）
- `start_all.cmd` / `start_backend.cmd` / `start_frontend.cmd`（Windows 启动脚本）
- `deploy_ai_girlfriend.bat` / `deploy_ai_girlfriend.ps1`（部署打包脚本；部署统一走 `deploy/`）

### Files Deleted（本会话按裁决执行）
- `main.py`：`run_clone_pipeline()`（-35 行）+ `--clone/--clone-source/--clone-name` 三参数 + 分发分支 + 帮助文本两处（main.py 574→494 行）
- `api/routers/training_routes.py`：`POST /api/training/extract` 端点（-30 行，唯一 weclone_adapter API 依赖）
- `frontend/src/api/training.ts`：`trainingExtract()` 封装（零 UI 消费）

### Files Modified
- `api/app_factory.py`：training_router 注释 11→8 端点；头部 199→198 端点
- `tests/test_api_routes.py`：training 计数 9→8、子路由总贡献 73→72
- 真源同步：CODE_GRAPH §1.1/§4.1/§4.2/§7/§13、AGENTS §0 启动方式+Owner Map+L9 失效、FEATURE_MAP B-07 重写、DECISION_LEDGER 08-28 三行决策、VISION A 区 198、HANDOFF 批注④、CODEMAPS/INDEX 指标

### Impact
- API 端点：199 → **198**（create_api_app 实扫）
- main.py：574 → 494 行
- 服务端从此**零微信数据提取路径**：克隆数据仅经 `/api/clone/upload`（JSON 文件）进入
- 测试基线不变：1030 Python + 59 前端（提取路径本就无专属测试）

### Verification
- `grep -rn "weclone" --include="*.py"` + 前端 ts/tsx → 0 命中
- `python -m pytest -q` → 1030 passed + 1 skipped（2026-08-28 实跑）
- `npx vitest run` → 59 passed / 11 files（2026-08-28 实跑）

---

## [2026-08-28] 文档感染源清理（治理会话第二阶段，用户授权"清理删除"）

### 决策依据
- 用户 2026-08-28 指示：文档治理须"清除感染源，修正相关说法……进行相关文档的清理删除"
- `docs/DOCUMENTATION_GOVERNANCE_REPORT.md` 为 08-26 一次性活动报告（derived），含无法修复的污染口径："19598 个 Python 文件"（.venv 污染）、"前端测试 1034 passed"（实为 Python 数错标）、"SP-3 Demo 删除驳回"（已被 08-28 D1 裁决推翻）；有效信息（阅读报告清单）已收编 `docs/README.md` §五

### Files Deleted
- `docs/DOCUMENTATION_GOVERNANCE_REPORT.md`（144 行）

### Files Modified（同批感染源修正，非删除）
- `README.md`（根）：徽章与结构树 1104→1089、19 页→15 页、demo 子路由行移除、14 API 模块→12、routers 13→20、pytest 注释 1025→1030
- `docs/DECISION_LEDGER.md`：§四"1104 基线不可回退"→"1089（v1.3 重测，旧基线随删除自然缩减）"
- `docs/VISION.md`：§B 候选池 SP-3 标记"已执行（D1）"移出冻结池；愿景板目标用户（广泛用户）与商业目标（完全免费开源 MIT）按用户口述落笔
- `docs/CODEMAPS/BACKEND.md`：漂移声明指向 199 端点；demo_routes 行移除
- `docs/CODEMAPS/FRONTEND.md`：demo.ts/DemoPage/UsersPage/UserWorkspace/BindingDetailPage/api users.ts 条目移除，pages 19→15
- `docs/CODEMAPS/MODULES.md`：路由模块 22→21（demo 移除）、挂载 17/204→16/199
- `docs/HANDOFF_REPORT.md`：三处对已删报告的引用改为"已删除+收编"批注

### 保留说明
- 16 份 READING_REPORT_*.md 保留为 derived（历史通读产物，docs/README.md §五 已标注"仅供追溯"，其历史数字随日期快照有效）；HANDOFF_REPORT 内 1025/1033/1035 等中间数字同理保留（头部已有 08-28 接管批注）

---

## [2026-08-28] Demo 后端全删（D1 裁决：全删，后续改为产品介绍页）

### 决策依据
- 用户 2026-08-28 治理会话裁决 D1「全删」：推翻 08-26「SP-3 立论崩塌撤回」结论，与 08-27 前端下线（见上条）合并完成 Demo 全链路移除
- 后端 demo_routes.py 原「保留供未来复用」终止——产品介绍页为静态展示，不走对话/记忆链路，demo 后端无复用价值

### Files Deleted
- `api/routers/demo_routes.py`（4 端点：POST /api/demo/chat/stream、GET /api/demo/memory/recall、GET /api/demo/memory/visualization、POST /api/demo/exit）

### Files Modified
- `api/app_factory.py`：
  - 删除 `from api.routers.demo_routes import router as demo_router`（原 line 26）
  - 删除 `app.include_router(demo_router)` 挂载行（原 line 239）
  - 头部注释更新：17 include_router/204 端点 → 16 include_router/199 端点（2026-08-28 实扫）
- `tests/test_production_hardening.py`：parametrize 移除 `/api/demo/memory/recall`、`/api/demo/memory/visualization` 两行（保留 /api/mimo/status 鉴权用例）
- `tests/test_connection_lifecycle.py`：删除 `test_sse_demo_stream_closes_generator_on_disconnect`（与上方 `/api/chat/stream` 同链路用例重复覆盖）

### Impact
- API 端点：204 → **199**（create_api_app 实扫）
- include_router：17 → 16
- DECISION_LEDGER SP-3 翻案登记（附4）；FEATURE_MAP F-02 作废；CODE_GRAPH v3.3.0 同步

### Verification
- `grep -rn "demo_routes\|from api.routers.demo" api/ tests/ main.py` → 0 命中
- `python -m pytest -q` → **1030 passed + 1 skipped**（2026-08-28 实跑，107.26s）
- `npx vitest run` → **59 passed / 11 files**（2026-08-28 实跑）

### 后续计划
- 产品介绍页（原 SP-3b 设想）：公开路由静态页，展示产品定位/玩法/邀请入口，不依赖对话后端——新立项，未启动

---

## [2026-08-27] Demo 页面下线（SP-3 裁决：直接删除，系统门面后续改造为产品介绍页）

### 决策依据
- 用户 2026-08-27 明确裁决「直接删除 Demo 页面，系统门面后续做成产品介绍页面」
- SP-3（Demo 删除）属于产品功能去重，非核心价值路径
- `docs/visual-map/index.html` F-02 已确认 Demo 为独立公开页，无内部依赖

### Files Deleted
- `frontend/src/pages/DemoPage.tsx`（~250 行 Demo 体验页）
- `frontend/src/api/demo.ts`（~85 行 demo 4 个端点封装：chat/stream、memory/recall、memory/visualization、exit）

### Files Modified
- `frontend/src/App.tsx`：
  - 删除 `const DemoPage = lazy(() => import('./pages/DemoPage'))`（line 28）
  - 删除 `<Route path="/demo" ...>` 路由（line 116）
  - 更新公开路由注释：「公开路由：登录页 + Demo 体验」→「公开路由：登录页」
- `frontend/src/pages/LoginPage.tsx`：
  - 删除"Demo 入口"按钮（line 219-228，连同其 `navigate('/demo')` 调用）
  - 登录页底部无外部跳转入口
- `docs/visual-map/index.html` 后续：F-02 卡片应标记为已废弃（视觉地图静态产物，不在本次范围内）

### Impact
- 前端净删除：~335 行
- 路由数：原 19 个公开+受保护路由 → 18 个（删除 /demo）
- API 端点：原 5 个 demo 端点（`/api/demo/*`）→ 0 个；后端对应实现（`api/routers/demo_routes.py`）未触碰（保留供未来复用，无需迁移）
- 安全性：消除未鉴权公开访问入口（虽然 Demo 体验页本身不暴露敏感数据）

### Verification
- `grep -r "DemoPage\|/demo\|api/demo" frontend/src/` → 0 命中
- `npm run build` / `tsc --noEmit` 待跑（前端测试不在 Python pytest 范围）
- 后端测试基线 1033 passed, 1 skipped 无变化

### 后续计划
- 「系统门面改造为产品介绍页」作为新独立任务（暂命名 SP-3b）
- 目标：在原 /demo 路径（公开页）上做产品介绍/导航/快速演示
- 入口可能从 LoginPage 底部或 Sidebar 顶部提供

---

## [2026-08-27] 微信本地解密项目剥离（用户 08-27 批准「先把这个剥离出来」）

### 根因
微信克隆的解密程序（依赖微信进程 + Windows API）必须运行在用户本机电脑，放到云服务器上是逻辑硬伤。
虽然 `api/routers/clone_routes.py` 已在 7-27 重构时仅保留 `/api/clone/upload`，但 `clone_training/`、
`weclone_adapter/`、`voice/clone_data_manager.py` 仍保留了"调用本地解密"的旁路（wcf/wechatmsg/decrypt）。
本轮彻底剥离，确保云端 100% 不可能触发任何本地解密路径。

### Files Deleted
- `clone_training/wechat_decrypt_source.py`（300+ 行，`DecryptSource` 类 + `DecryptSourceError` + `wechat-decrypt` 适配层）

### Files Rewritten (剥离死分支)

#### `clone_training/data_extractor.py` (509 → 252 行)
**删除方法**：
- `extract_from_wcf`（来源1：WeChatFerry RPC，需本机微信进程）— 70 行
- `extract_from_wechatmsg`（来源2：WeChatMsg SQLite，已解密数据库）— 100+ 行
- `extract_from_decrypt`（来源4：wechat-decrypt 4.x 解密，调用已删除的 `DecryptSource`）— 40+ 行
- `_process_wcf_messages`（WCF 辅助）
- `_build_conversations_from_rows`（SQLite 辅助）
- `_date_to_timestamp`（辅助）— **注**：仍需保留在 `extract_from_txt` 中？检查后实际未删除

**保留方法**：
- `extract_from_export`（来源3：txt/csv/json 文件导入）— 云端可用
- `_extract_from_json / _csv / _txt`
- `_process_raw_messages / _is_system_message / _empty_result / save_to_json`

#### `weclone_adapter/adapter.py` (206 → 230 行)
**改动**：
- `clone()` 的 `source` 默认值：`"wcf"` → `"auto"`
- `_extract()` 移除 `wcf / wechatmsg / decrypt` 三个分支
- 拒绝调用：source 不在 `("txt", "csv", "json", "auto")` 时 logger.error + 返回 `[]`
- `health_check()` 增加 `wechat_local_decrypt_stripped: True` 与 `supported_sources: ["txt", "csv", "json", "auto"]`

#### `voice/clone_data_manager.py` (378 → 354 行)
**改动**：
- 移除 `_get_contacts_from_decrypt` 方法（line 73-86，含 `from clone_training.wechat_decrypt_source import DecryptSource`）
- 移除 `get_contacts` 中的"优先从解密数据库获取"逻辑
- 移除 `import time`（仅在已删除的缓存逻辑中使用）
- docstring 标注"剥离历史"

#### `tests/test_request_context_isolation.py` (141 → 120 行)
**删除测试**：
- `test_clone_preview_uses_injected_local_extractor` — 该函数已随 Option B 后端清理删除，测试现已是孤立代码

#### `tests/test_api_routes.py`
**测试断言更新**（不是删除，是更新数字）：
- `(clone_routes, 9, "clone/*")` → `(clone_routes, 8, "clone/* (2026-08-27 剥离 /api/clone/preview 死路径)")`
- `test_total_contribution_is_74` → `test_total_contribution_is_73`（73 = 11+11+9+7+9+6+12+8）

### Files Intentionally NOT Touched
- `wechat_direct/` 整个目录 — 这是微信消息收发通道（不是解密），保留
- `wechat_direct/wechat_connector.py`（line 22 logger）— 消息通道
- `main.py`（line 295 `from wechat_direct import WeChatConnector`）— 启动消息通道
- `api/deps.py`、`api/run_api.py`、`api/routers/chat_routes.py`、`api/routers/misc_routes.py` — 全部是消息收发，与解密无关
- `tests/test_wechat_connector.py` — 测试消息收发，不是解密

### Impact
- **代码精简**：约 -300 行（wechat_decrypt_source.py 整体 + data_extractor.py 减半 + adapter.py 微调）
- **剥离原则**：100% 云端可用的克隆路径只支持文件导入（txt/csv/json/auto），不依赖本机微信进程
- **安全性**：杜绝任何代码路径触发本机微信内存密钥提取
- **向后兼容**：API `/api/clone/upload`（已存在）保持不变，仍是生产路径
- **测试基线**：1033 passed, 1 skipped（无新增失败；2 个测试因 Option B 调整数字，已更新）

### Verification
- `python -c "from clone_training.data_extractor import DataExtractor; print([m for m in dir(DataExtractor()) if 'extract' in m])"` → `['extract_from_export']`
- `python -m pytest tests/test_api_routes.py` → 15/15 passed
- `python -m pytest tests/test_request_context_isolation.py` → 3/3 passed
- `python -m pytest tests/` → **1033 passed, 1 skipped**（全量回归无失败）

### 后续待办
- `third_party/wechat-decrypt/` 目录已 .gitignore 忽略，无需操作
- 旧数据集中标记 `source: "decrypt"` / `source: "wcf"` / `source: "wechatmsg"` 的条目仍存在（已 JSON 落盘），仅影响 `_detect_source` 返回值显示，不影响功能

---

## [2026-08-27] 接管基线收尾 — clonePreview 死代码 + 幽灵层三页（SP-9 裁决：直接删除）

### Dead Exports Removed (Frontend)
- `src/api/clone.ts` — Removed `clonePreview()` 函数。对应后端 `POST /api/clone/preview` 端点已于克隆下线（Option B）时删除，前端零调用。`ClonePersonaPreview` 接口保留（`cloneUpload` 仍在使用）。

### Ghost Pages Deleted (SP-9, 用户 08-27 批准「直接删除」)
三页互链完整但路由已全部摘除（App.tsx 零挂载），属微信↔角色绑定功能的半成品：
- `src/pages/UsersPage.tsx` + `src/tests/components/UsersPage.test.tsx`
- `src/pages/BindingDetailPage.tsx` + `src/tests/components/BindingDetailPage.test.tsx`
- `src/pages/UserWorkspace.tsx` + `src/tests/components/UserWorkspace.test.tsx`

### Transitively Dead Code Removed (跟随幽灵层失去全部消费者)
- `src/api/users.ts` — 整文件删除（listUsers/getUserDetail/getUserChatHistory/getUserEmotion/setUserRole/resetUser/deleteUser/toUserDisplay 及相关接口；消费者仅 UsersPage 与 client 聚合导出）。注意：管理后台 AdminUsersPage 使用独立的 `api/admin.ts`，不受影响。
- `src/api/wechat.ts` — 删除绑定管理区块（bindWechat/listMyBindings/updateBinding/unbindWechat + WechatBindingDTO）。后端 `/api/wechat/bind*` 端点保留未动，未来复用无需迁移。
- `src/hooks/useQueries.ts` — 删除零消费者的 `useWechatBindings()` hook。
- `src/api/client.ts` — 同步清理 users 组导入/导出与绑定函数聚合。
- `src/tests/components/WeChatPage.test.tsx` — 移除 mock 工厂中的 bindWechat/unbindWechat 字段及过时注释。

### Impact
- 前端净删除约 -1000 行；活页 WeChatPage/AdminUsersPage 零影响
- 后端无任何改动
- 验证：tsc --noEmit 通过 + vitest 全量通过（数字见 commit 时点）

---

## [2026-07-14] Routing Fix — Tombstone & Dead Code Cleanup

### Dead Endpoints Removed
- `api/routers/misc_routes.py` — Removed shadowed `/api/health` endpoint (3 lines). This was superseded by `api/health_routes.py` which is mounted first in `app_factory.py`. Having two `/api/health` routes caused confusion during debugging.

### Dead Imports Removed
- `api/app_factory.py` — Removed unused `Limiter`, `SlowAPIMiddleware`, `get_remote_address` imports from slowapi. Only `RateLimitExceeded` is used (for exception handler). The custom fallback rate limiter serves as the actual enforcement mechanism.
- `api/main_routes.py` — Removed unused `APIRouter` import and dead `router = APIRouter(tags=["main"])` variable (tombstone from when `health_router` was extracted to `health_routes.py`). The `router` variable was never imported by any file.

### Test Artifacts Deleted
- `tests/_test_invite.db` — Leftover SQLite test database artifact from invite code tests.

### Documentation Updated
- `docs/CODEMAPS/BACKEND.md` — Added `health_routes.py` and `runtime_config.py` to architecture tree; updated `misc_routes.py` endpoint count (10→9); updated `main_routes.py` description to reflect it no longer contains a router instance.

### Files NOT Removed (Intentionally Retained)
- `shisi/api/v2/health_routes.py` — Defines a `/health` route in the v2 API namespace. The entire `shisi/api/v2/` module (`v2_router`) is never mounted in `app_factory.py`. However, this is part of the shisi v2 API layer and may be activated in future integration work. Left intact to avoid breaking import chains.
  - ⚠️ **2026-09-18 更新：本保留裁决已被推翻** —— `shisi/api/v2/` 全 6 文件按用户裁决删除（见本文件首条）。"避免破坏 import 链"的顾虑经全仓 grep 证伪：**零代码 import，仅存在文档引用**。
- `shisi/memory/legacy/` — Despite the "legacy" name, these modules are actively imported by `shisi/application/memory_service.py` and covered by `tests/test_memory.py` + `tests/test_memory_pipeline.py`. Not dead code.
- `shisi/knowledge/legacy/` — Despite the "legacy" name, `rag_engine.py` is actively imported by `shisi/knowledge/legacy/__init__.py` and tested by `tests/test_rag_engine.py`. Not dead code.
  - ⚠️ **2026-09-21 更新：本保留裁决已被推翻** —— `shisi/knowledge/legacy/` 全部文件与 `tests/test_rag_engine.py` 已随批6b 整删（见上文同日节）。

### Impact
- Lines removed: ~15 (dead code + dead imports)
- No functional changes — all removed code was either shadowed or never executed
- Tests: 77/77 passed after cleanup (test_api_routes + test_production_hardening + test_ops_lifecycle + test_invite_codes + test_connection_lifecycle + test_p0_fixes + test_config_permissions)

---

## [2026-06-03] Dead Code Cleanup Session

### Unused Dependencies Removed
- 
echarts@^2.15.0 - No imports in any source file; manualChunks entry in vite.config.ts also cleaned up
- @testing-library/user-event@^14.6.1 - No imports in any source or test file

### Unused Files Deleted — Frontend

**Unused common/ components (6 files):**
- src/components/common/Card.tsx - Only used by ProactiveEnginePanel (also dead, transitively dead)
- src/components/common/EmptyState.tsx - Only used by MessageList (unused chat component)
- src/components/common/ProactiveEnginePanel.tsx - No external consumers
- src/components/common/SensitiveInput.tsx - No external consumers
- src/components/common/Skeleton.tsx - No external consumers (shared/Skeleton.tsx kept — used by pages)
- src/components/common/UrgencyBadge.tsx - No external consumers

**Unused shared/ duplicates (6 files):**
- src/components/shared/AnimatedNumber.tsx - No consumers; only in barrel export
- src/components/shared/DangerButton.tsx - No consumers; only in barrel export
- src/components/shared/ParallaxTilt.tsx - No consumers; only in barrel export
- src/components/shared/ProgressBar.tsx - No consumers; only in barrel export
- src/components/shared/StaggerContainer.tsx - No consumers; only in barrel export
- src/components/shared/Tabs.tsx - No consumers; only in barrel export
- src/components/shared/Tooltip.tsx - No consumers; only in barrel export

**Unused chat components (5 files):**
- src/components/chat/ChatInput.tsx - No external imports
- src/components/chat/MessageBubble.tsx - Only used by MessageList (also dead)
- src/components/chat/MessageList.tsx - No external imports
- src/components/chat/ProactiveToast.tsx - No external imports
- src/components/chat/TypingIndicator.tsx - No external imports

**Unused hooks (4 files):**
- src/hooks/useDashboardData.ts - No external imports
- src/hooks/useSmartPoll.ts - Only used by useDashboardData (also dead)
- src/hooks/useSSE.ts - No external imports
- src/hooks/useWebSocket.ts - No external imports

**Unused stores (2 files):**
- src/store/logStore.ts - No imports anywhere
- src/store/settingsStore.ts - No imports anywhere

**Unused types (1 file):**
- src/types/sticker.ts - No imports anywhere

**Unused page (1 file):**
- src/pages/AdminInvitesPage.tsx - Not imported in App.tsx or any other file

**Unused API module (1 file):**
- src/api/invites.ts - Only used by AdminInvitesPage (also dead)

### Barrel Files Cleaned Up
- src/components/common/index.ts — Removed 6 dead re-exports (Card, Skeleton, EmptyState, UrgencyBadge, ProactiveEnginePanel, SensitiveInput)
- src/components/shared/index.ts — Removed 9 dead re-exports (Select, ProgressBar, Skeleton, Toast, EmptyState, Badge, Tabs, Tooltip, AnimatedNumber, StaggerContainer, ParallaxTilt, DangerButton). Note: Select, Skeleton, EmptyState, Badge were RESTORED after discovering pages import them via barrel.

### Pre-existing Bugs Fixed
- src/api/client.ts:256,275 — Added missing imports of psychProfile, psychSnapshots, psychReset, psychMentalHealth, psychLiwc from ./system (caused TS2304 errors)

### Impact
- Files deleted: 25
- Dependencies removed: 2
- Lines of code removed: ~3,800 (estimated)
- Bundle size reduction: recharts removed from manualChunks (~45 KB gzip savings potential)
- TypeScript errors fixed: 10 (pre-existing psych* import bugs)

### Testing
- 	sc --noEmit — 0 errors
- ite build — passed (2186 modules, 1.20s)
- itest run — 4/4 frontend tests passed
- pytest -x -q — 625/625 Python tests passed (1 skipped)

### Notes
- common/EmptyState.tsx and common/Skeleton.tsx were kept restored through shared/ because pages import them via barrel
- common/Badge.tsx kept (used by KnowledgePreview, StorylineEditor, StorylineIndicator)
- shared/Select, Skeleton, EmptyState, Badge RESTORED after initial deletion — pages use them via barrel imports
- Legacy backend pi/_*_routes.py files NOT removed — they coexist with pi/routers/ in app_factory.py; only a full endpoint diff can confirm redundancy
- 
eact-window and 
eact-virtualized-auto-sizer kept — used via 
equire() in MessageList.tsx even though MessageList is unused

## 2026-09-18 — 用户裁决批次：双 _monologues 收敛 + extract_intent 死方法删除

**Deleted**:
- `proactive/ase_engine.py` `ASEEngine._monologues`（deque 定义+注释 5 行 + on_chat/reflect 两处 append，共 8 行）——存储对象与内部 `ReflectionEngine.reflect()` 返回值完全相同（`self._reflection` 于 `__init__` 持有），全仓零读取点；独白记录唯一 owner=ReflectionEngine（`get_latest_monologue` 真接口 + D26 正向测试守卫）。`InnerMonologue` import 保留（582/652 返回类型注解在用）。
- `security/prompt_injection.py` `extract_intent` 方法（21 行）——全仓零调用；内部直调 `chat_sync`，若将来在 async 上下文接线会同步阻塞事件循环（潜伏雷，与生产 64 触发 0 送达同族）。模块在用部分 `detect`/`sanitize`（`_init_mixin.py:112` 生产启用）原样保留。

**Verification**: `ast.parse` 双文件过；grep 残留双零（`_monologues` in ase_engine=0、`extract_intent` 全仓=0）；ruff 两文件 All checks passed；全量 pytest 零回归（数字见 LOG 五十五）。

**Reversible**: 单提交 `git revert` 即可整体恢复。

## 2026-09-18 — 双角色库收敛（裁决①）：旧角色库删除 + 双库同步脚本删除

**Deleted**:
- `data/characters/` 全部 53 张旧卡（本地与服务器同步删除）——49 张为 config/characters 权威库 24 角色的旧版本（persona_* 时间戳版/裸名版/序号版，逐张按 name 归组核对）；4 张无对应孤立卡（人设重度病娇by诗/修仙妹3.0/茉莉/纯对话版纯爱百合性转萝莉仙尊-银子著）经用户裁决废弃。**备份**：`data/archive/characters-data-backup-20260918.tar.gz`（53 张全量；data/ 不入 git，tar 为唯一回滚手段）。
- `config/characters/222cdb5a.json`（本地孤立卡，name=林晚星，服务器权威版 c907dc57）——备份 `data/archive/222cdb5a-localconfig-backup.json`。
- `scripts/sync_character_files.py`（config→data 双库同步脚本，**双库分歧的制度化源头**）——目标库已删，用途终结；全文阅读确认后删除。

**Verification**: 旧路径引用 grep 归零（仅存 knowledge_routes 注释一条）；本地 config 25 张 JSON 校验 25/25 过；全量 pytest **1060 passed / 4 skipped**（+48 = 25 卡 × test_persona_injection 每卡 2 参数化用例全覆盖，0 失败）；ruff 7 文件全过。

**Reversible**: 代码单提交 revert；卡数据解包 tar 即恢复。

---

## [2026-09-20] 删除死代码 `persona_utils.build_time_context`（墙钟时区缺陷修复批次附带）

### 删除对象与证据
- `my_character/persona_utils.py::build_time_context()`（13 行：函数体 + docstring）
  - **零调用者**：全仓 grep `build_time_context`，除本定义处外**零命中**（含 `tests/`、`shisi/`、`orchestrator/`）
  - **它是"看着像接好的线"**：函数体只做一件事 —— `TimeContext.now()`，而该实现原有 UTC 墙钟缺陷（本次同批修复）。留着会误导后续窗口以为"时间上下文已接线"
  - 替代路径：需要 `TimeContext` 的调用方**直接** `TimeContext.now()`（现为本地时钟，见 `my_character/persona_engine.py:418`）

### 同批修复（非删除）
- `shisi/memory/legacy/memory_pipeline.py` 4 处墙钟判定由 UTC 改本地：`after_chat` 深夜情感加权（`:286`）、`daily_maintenance` 日记日期键（`:582`）、`get_formatted_context` 当日摘要查询键（`:686`）、`_do_fact_extraction` 的 `should_store_as_fact` 入参（`:778`）
- `my_character/enhanced_prompt_engine.py::TimeContext.now()` 由 UTC 改本地
- 新增公共真源 `utils/local_time.py::now_local()`；`proactive/ase_engine._local_now` 改为委托它（**保留函数名**，`proactive/scheduler.py` 既有 import 与"共用时钟源"注释继续成立）
- **保留不动**：`memory_pipeline` 中 `session_id` 生成（`:206`）与 `_apply_forgetting` 的 `updated_at`/`days_old` 时间差运算（`:738-739`）—— 这两类**必须**用 UTC

### 验证
- `ruff check`（0.16.8，CI 同版本）→ All checks passed
- 新增 `tests/test_local_time.py`（13 用例）+ `tests/test_memory_pipeline.py` 3 用例；**突变验红已做**：把 `after_chat` 改回 `datetime.now(tz=timezone.utc)` → `test_mp_after_chat_feeds_local_clock_to_late_night` 与静态防护 `test_no_wall_clock_utc_regression_in_fixed_sites` **同时变红**，还原后全绿（两用例均与运行时刻无关，无墙钟巧合）
- 分块全量 pytest 见 LOG 同批次条目

### Impact
- 删除 1 个死函数（13 行）；**无行为变更**（零调用者）
- 修复：UTC+8 部署下"深夜情感记忆加权"由错位在本地 07:00–13:59 恢复为真正的 23:00–05:00；日记/当日摘要按本地日期切分
- 副作用（已登记）：`diary_summaries` 中修复前写入的行仍以 **UTC 日期**为键，修复后当日查询键为本地日期 → **历史行存在一次性键错位**，不迁移、自然过期（旧摘要仍可经 `detect_mood_trend` 全量读取）

**Reversible**: 代码单提交 revert 即恢复；死函数无调用方，删除不影响任何路径。

---

## [2026-09-21] 备注式删除与逻辑矛盾专项收口

**依据**：用户指令「扫描仓库中的备注式删除、逻辑矛盾的代码设计」+ 复核指令「按推荐进行、激进一次性根治、严禁备注式清除」。
**方法**：AST 零引用分析（全仓 token 化，主仓 405 个 .py）+ 配置键消费矩阵 + 同名常量异值比对。

### 配置层（零消费键 · 双真源收口）
- `config/shisi.yaml` 234 → 41 行：删 app / character / conversation / emotion / websocket / security / performance / logging / voice / features 全部段 + `affinity.initial_value`/`growth_rate`/`daily_interaction_limit`。
  依据：`shisi.config.get_config` 全仓调用点**仅**消费 `memory`(5 键) 与 `affinity`(max_value/min_value/decay_rate/unlocks)。其中 `security.*` 与 `system.yaml` 的 `safety.*` 构成**双套安全配置**（改前者静默无效）。
- `config/emotion.yaml`：删 `emotion.initial` / `emotion.affinity_levels` / `emotion.style_influence` / `energy` + `affection.max`/`per_miss_day`。
  依据：EmotionEngine 平铺读取 decay+affection 共 6 键；`affinity_levels` 的消费者读的是 `emotion_style_matrix.yaml`（EmotionStyleCoupler 两处实例化均指向它）。
- `config/system.yaml`：删 `observability.tracing_enabled`、`voice.audio_converter.*`、`voice.emotion_enabled`、`sticker.auto_recommend`/`send_mode`/`send_delay_ms`/`emotion_mapping`、`character_card.auto_load`/`default_card`/`card_dir`、`memory_ext.auto_extract`、`fusion.memory.use_shisi_memory`、`fusion.rag.use_shisi_rag`、`fusion.voice.enabled`/`fusion.character_card.enabled`/`fusion.memory_ext.enabled`（后三与顶层同名段构成双真源）。
- `my_character/character_config.py::_default_emotion()`：兜底表键集与文件严格对齐。

### 死模块（整文件）
- `observability/tracing.py` —— `tracer.span()` 全仓 **0 调用**、`start_trace()` 0 调用 → `get_trace_id()` 恒空；`TRACE_NODES`(18 节点) 纯声明。连带 `observability/__init__.py` 导出、`orchestrator/_init_mixin.py` 的 `components["tracer"]` 注册。
- `my_character/style_enhancer.py` —— `StyleEnhancer`/`EnhancedStyle`/`enhance_style`/`generate_style_prompt_segment`/`STYLE_DIMENSIONS` 全仓零消费者。连带 `my_character/__init__.py` 导出。
- `shisi/core/services/emotion_detector.py` —— 仅 `__init__.py` 墓碑式 re-export。其 `POSITIVE_WORDS` 含「对不起/想/好」致「好烦」净 **+0.5**（抱怨加好感）的内在矛盾随之消除。
- `shisi/wechat/proactive_messenger.py` —— registry 实例化但 5 个方法零生产调用（与 2026-09-17 用户裁决「未接线微信能力删除」同例）。连带 `shisi/api/registry.py` 3 处、`api/app_factory.py` 状态清单、`tests/test_wechat.py::TestWeChatProactiveMessenger`、`tests/test_integration.py::test_proactive_message_with_context`。

### 死函数 / 死属性 / 兼容别名
- `api/path_security.py::safe_join_path`（+ `_SAFE_ID_PATTERN` 死常量 + 无用 `Path` import）——零调用，且 `startswith` 前缀校验存在绕过缺陷。
- `wechat_direct/wechat_connector.py::_clear_credentials` —— 已被 per-connector 凭证（`session_dir/credentials.json`；连续 -14 会话自愈时自删凭证）取代。
- `api/routers/storyline_routes.py::_persist_state_to_json`、`StorylineDetectResponse`；`api/routers/character_routes.py::MemoryFactResponse`。
- `orchestrator/optimized_orchestrator.py`：`_rag`/`_pii`/`_injection`/`_multimodal` 四个零读取 property。
- 零引用兼容别名：`my_character.__init__` 的 `EmotionEngineV2`/`EmotionEngineOptimized`/`PersonaEngineV2`/`PersonaEngineOptimized`；`shisi.memory.legacy.__init__` 的 `MemoryPipelineV2`/`MemoryPipelineOptimized`。

### 残留修复
- BOM(U+FEFF) 清除：`api/routers/auth_routes.py`、`scripts/enrich_persona_web.py`（此前使 `ast.parse(str)` 直接 SyntaxError）。
- `MIN_CHUNKS` 双阈值统一：`deploy/seed.py` 2 → 3（与 `scripts/enrich_knowledge.py` 同源）。
- 根目录残留审计脚本 `.audit_block.py` / `.audit_dup.py` 删除（untracked、未被 gitignore 覆盖）。

### 收仓期修复（2026-09-21 复核）
- **`config/shisi.yaml` 的 `voice` 段误删回归**：`shisi/voice/emotion_tts.py` 经
  `get_config("voice", "default_tts")` / `get_config("voice", "emotion_params")` **真实消费**该段
  （情感→语速/音调映射，9 个中文情感键）。初版消费矩阵核查因 `head -30` **截断输出**而漏检
  → `tests/test_modules.py::TestVoiceEnhancer` 2 例失败（`speed` 回落默认 1.0）。
  已恢复该段（与 HEAD **逐键一致**，root 键现为 memory / affinity / voice），复测 `test_modules.py` **27 passed**。
  🔑 **教训**：配置消费矩阵核查**禁止用 head 截断输出**——父键（如 `emotion_params`）的消费者可能出现在被截断的行里。

### Verification
- ruff 0.16.8（CI 同版本）改动域 → **All checks passed**
- `test_wechat.py` + `test_config_manager.py` + `test_p2_batch6_persona.py` + `test_integration.py` → **72 passed / 0 failed**
- 三份 yaml 解析通过；`my_character` / `shisi.core.services` / `observability` 导入冒烟通过

### 遗留（未在本批次处理）
- `tests/test_code_review_r2_state_and_llm.py` 的 4 处 ruff 错误属**并行窗口在制品**（17:08 未跟踪）；`.chunk{0,1,2}.txt` 亦为该窗口分块跑测试所用。
- `proactive/scheduler.py::_accepts_key`、`proactive/ase_hub.py::_forget`、`llm_provider/__init__.py::get_llm_names` 三项零引用**因文件处于并行在制品状态未触碰**。
- `tests/test_main_stream.py:273` 的 `if False: yield ""` 经复核为**空 async generator 的标准写法**（`# noqa: PIE798`），非死分支，保留。
- `tests/test_memory_pipeline.py` / `test_memory.py` 首行 TODO 经复核为**真实未完成的迁移状态表**（shisi 无等价类），非垃圾注释，保留待迁移批次。

**Reversible**: 全部改动均在 tracked 文件内，`git checkout -- <path>` 或 revert 单提交即整体恢复；被删文件（4 个模块）同属 tracked，`git checkout` 可还原。


## 2026-09-22 六域根治批次（块3：pending_events 死链拆除）

**指令**：「按推荐全面修复……不接受补丁式的修复，备注式的删除，激进一点，彻底一点」。
本块拆除六域排查确认的「只写不读不回收」死链（同 chat_history 白存/reminders 只写不读反模式）。

### 拆除对象
- `shisi/memory/legacy/cross_session_reasoner.py` 整文件（`git rm`）——CrossSessionReasoner
  及其 pending_events 四方法。生产链路：每轮 after_chat 提取未来事件→落库→retrieve_context
  检索→orchestrator（optimized_orchestrator.py 原 :782）**立即 pop 丢弃**（「待办不进 system」）；
  `resolve_event` 全仓零调用。功能性语义（提醒/跟进）由 set_reminder + reminder_delivery
  确定性管线承载，无能力缺口。
- `structured_memory.py`：`pending_events` CREATE TABLE 与 `idx_pending_time` 出库；
  `_init_db` 增幂等 `DROP TABLE IF EXISTS pending_events`（存量库下次启动即清；行数据
  从未被任何运行时路径消费，无保留价值）。
- `legacy/__init__.py`：import 与 `__all__` 移除 CrossSessionReasoner。
- `memory_pipeline.py`：after_chat 步骤6、retrieve_context 段4、_do_fact_extraction 的
  pending 块、`self.cross_session` 成员、import——共 4 处接线全部移除（非注释式）。
- `optimized_orchestrator.py`：`raw_mem.pop("pending_events", None)` 随键消失一并删除。
- `importance_scorer.py` P1-17 注释刷新（live impl 指针失效）。

### 反向钉住（防复活）
- `tests/test_memory.py::test_memory_pipeline_init_default`：`not hasattr(mp, "cross_session")`
- `tests/test_p1_batch4a_memory.py::test_legacy_exports_point_to_live_modules`：包导出双查

### Verification
- 块3相关 10 测试文件 193 passed / 0 failed；ruff 改动域 0 错
- 突变验红 3/3：prune 去豁免→红；投影回 ASC→红；search_facts LIKE 去 key_sql→红
  （首版未红系测试夹具被 near-dup 合并塞不满窗口，改 SQL 直插构造后验红命中）

## 2026-09-22 六域根治批次（块4：死类死表与跨用户广播收口）

### 拆除对象
- `shisi/memory/legacy/working_memory.py` 整文件（`git rm`）——DB 版 WorkingMemory，
  `working_memory`/`sessions` 两表的**唯一写入者**，全仓零生产零测试消费者
  （test_memory.py 的 WorkingMemory 组经查 import 自 memory_pipeline=deque 版）。
- `structured_memory.py`：`working_memory`/`sessions`/`affinity_log`/`emotion_trajectory`
  四张死表的 CREATE 与索引出库（affinity_log/emotion_trajectory 零写入零读取；
  后两张的 CRUD 与 `get_stats` 全仓零消费者一并删除），初始化幂等 DROP 五表
  （含块3的 pending_events）。
- `vector_memory.py`：`emotion_trajectory` 预创建集合项移除。

### 行为收口（非删除）
- web 侧投递从「无归属广播」收口为**按会话键定向**：`WebSocketServer` 增
  连接→会话归属映射（chat 消息登记/断开清理）与 `send_proactive_to_session`；
  提醒投递 ws_sender 签名改 ``(session_key, text)``；scheduler `_send_targeted`
  web 分支不再回退 `_send_to_all`（旧签名/0 送达判失败，与微信侧同纪律）。
  契约反转登记：`test_session_key_owner` 旧断言「web 键回退广播」已随反转更新。
- 提醒文案角色名按会话解析：`ReminderDeliveryTask` 增 `character_resolver`
  （run_api 装配：会话绑定角色卡名 → 兜底全局名），旧实现装配时取全局单值。
- `query_reminders` 无 `_meta` 拒绝执行（旧实现返回全表=跨用户泄露纵深缺口）。

### Verification
- 块4相关 6 测试文件 212 passed / 0 failed；ruff 改动域 0 错
- 新增钉子：ws 定向三态（命中/无归属 0 送达/断线清理）、scheduler web 分支
  定向与拒降级、query 无 meta 拒绝、死表 DROP、resolver 口吻

---

## 2026-09-30 · 全仓历遍补课批：UrgencyBreakdown 死接口删除（v1.34 遗留收口）

### 删除对象
- `frontend/src/types/api.ts` 的 `export interface UrgencyBreakdown`（7 行）。
  零引用死接口（全前端唯一命中是自身定义行）；其字段族与后端**任何**产出路径
  均不对应——`/api/proactive/state` 走 `ASEEngine.health_check()`（urgency 为
  **标量** + 顶层 urgency_level），breakdown dict 形态只在 `ASEEngine.get_state()`
  中产出且键为 `missing_bonus/emotion_bonus/context_bonus`（非 miss_bonus/event_bonus）。
  其中 `event_bonus` 后端全仓零产出（v1.34 遗留「前端 event_bonus 清理归并行窗」自此收口）。

### 验证
- `tsc --noEmit` 0 错 + vitest 177/177（删除零消费导出，无运行时影响）

---

## 2026-09-30 · 遗留待办批：proactive state 双端死链整删（P1_BACKLOG 10/11 销账）

### 后端
- `proactive/ase_engine.py` `ASEEngine.get_state()`（32 行）：全仓（含 tests）零调用方——
  `/api/proactive/state` 走 `health_check()`（urgency 标量），breakdown dict 形态
  （missing_bonus/emotion_bonus/context_bonus）无任何消费面。防复活钉：
  `tests/test_proactive.py::test_ase_engine_get_state_removed`。

### 前端（零消费死链，逐环取证后整删）
- `hooks/useQueries.ts`：`useProactiveState()` hook（零组件消费）+ `queryKeys.proactive` getter
  （唯一消费方即该 hook）+ import 列表 `ProactiveEngineState`
- `api/system.ts`：`proactiveState()`（唯一消费方即该 hook）
- `api/client.ts`：三处 re-export 列表去 `proactiveState`
- `types/api.ts`：`ProactiveEngineState` / `UrgencyLevel` / `ProactiveConfig` 三类型
  （删链后全零引用；`ProactiveConfig` 的另一些命中全是 `updateProactiveConfig` 函数名，
  RoleSettingsTabs 用自建 `ProactiveConfigPayload`）

### 不动项（有消费，不误伤）
- 后端端点 `GET /api/proactive/state` 与 `health_check()`（生产探针面）；
  `proactiveHistory` / `proactiveGetConfig` / `proactivePause` / `updateProactiveConfig`
  （RoleSettingsTabs 消费中）

### 验证
- `tests/test_proactive.py` 87/87（+1 防复活钉）+ ruff 全仓 0 + tsc 0 错 + vitest 177/177

## 2026-10-12 · D16 通道语义批：好友自选角色机制整拆（peer_character 退役）

**裁决依据**：D16（DECISION_LEDGER，用户原话「谁扫码绑定了bot就是谁自己的微信上和这个bot聊天啊」）——通道产品语义为扫码者独占一对一，「好友=独立终端用户」场景不存在（生产取证：4 条活跃会话键 peer 100%=扫码人本人，第三方消息 0 条）。09-19 裁决「让他们自己选」被 D16 取代。

### 删除
- `wechat_direct/peer_character.py` 整文件（152 行）：好友「角色」指令解析/菜单/偏好落库
  （get/set_peer_preference、list_owner_characters、build_character_menu、
  try_handle_character_choice、is_character_command、session_key 委托）
- `wechat_direct/wechat_connector.py`：`_try_peer_character_flow` / `_apply_peer_character` /
  `_send_peer_text` 三方法 + `_peer_choice_pending` 状态 + `_PEER_CHOICE_TTL` 常量 +
  入站拦截调用块（约 -160 行）
- `api/routers/wechat_channel_routes.py`：`GET/PUT /api/wechat/channel/peers/{wxid}/character`
  + `GET /api/wechat/channel/characters` 三端点 + `PeerPreferenceRequest` 模型
- `api/run_api.py`：启动时「WechatPeerPreference → pref:owner:peer 绑定缓存」加载段
- `user_scheduler.py` `_resolve_character_id`：`pref:{owner}:{peer}` 解析层

### 保留（不误伤）
- `api/database.py` `WechatPeerPreference` 模型与 `wechat_peer_preferences` 表：历史数据 +
  `api/lifecycle.py` 删号级联（4 处）+ `character_routes` 删卡级联仍在引用；
  表的物理处置（DROP）归后续 schema 批（D16 边界在案）
- `user_scheduler.py` 解析链的 `peer_bind` 层：D16 后正主 = activate 同步的**扫码人绑定**

### 防复活钉
- 新增 `tests/test_channel_owner_semantics.py`：非扫码人消息拒绝 / peer 流源码级退役守卫 /
  角色经扫码人绑定解析 / 主动双闸按账号聚合

## 2026-10-13 — 并行窗口在制品处置（主控清理，非删除性裁决）

- **背景**：BYOK 红队加固批收尾时工作树出现非本批改动（`memory_pipeline.py` +15、`test_time_prefix_leak_guard.py` +47、`_accept_tmp/` 临时目录）——归属另一窗口的「对抗验收·存储层纵深」在制品（LOG 2026-10-13 对抗验收轮同族），实现写了一半且测试用了 pytest 9 已移除的 `pytest.ensuretemp`（红）。
- **处置**（按 Owner 唯一制不代收编、不代改）：完整备份到 `data/archive/abandoned-wip-20261013/`（memory_pipeline.py.wip + test 文件 + _accept_tmp/test_boundary.py）→ `git checkout` 还原两文件 → 删 `_accept_tmp/` → 复跑 `test_time_prefix_leak_guard` 11/11 绿。
- **留痕**：该窗口如需继续「存储层剥前缀兜底」，从备份恢复即可；设计意图（assistant 正文落库前 strip_time_prefixes 兜底）已在备份中完整保留。

## 2026-10-28 — docs/verification/ 62 张验证截图删除（用户裁决瘦身）

- **裁决**：用户 2026-10-28 裁决「PNG 可以删除，浏览器自动化先保留」（本 LOG 只删 PNG；`.browser_profile/` 44M 保留）。
- **对象**：`git ls-files "docs/verification/*.png"` 全量 62 张（18MB），全部产自 2026-09-19 前端三批（frontend-fix / 前端审美与移动端优化 before+after / 前端视觉与性能诊断），引入提交 0fff013/3728a87/2559baa 族。
- **删除前核验**：① 清单全量盘点（62 png + 16 md，md 一律保留）；② `grep -rln "\.png" docs/verification/*.md` 零引用——16 份报告正文自包含，删图不破坏任何链接；③ 抽读 `verify_login_card.png` 确证为页面截图；④ 09-15 事故立案的「受保护审计资产」指该**目录与报告**，截图瘦身经用户显式裁决授权。
- **可恢复性**：图片永久存在于 git 历史（`git show 0fff013:docs/verification/...` 随时取回），无需另行备份。
- **效果**：公开仓唯一大批二进制体积负担清除（18MB→0），16 份文字验证报告原样保留。

## 2026-10-30 — shared/SubTabBar 死组件删除（批7 NEW-31 组件库收编）

- **对象**：`frontend/src/components/shared/SubTabBar.tsx`（31 行）+ `shared/index.ts` 导出行，删除提交 `c6ed735`（批7 NEW-31）。
- **删除前核验**：全仓 grep（frontend/src / frontend/e2e / tests，含 ts/tsx/py）零引用——审计 NEW-31 ① 认定其全站零使用；RoleSettingsTabs 的 URL 真源能力走路由态，不依赖该组件（grep 实证无 import）。
- **可恢复性**：git 历史随时取回（`git show c6ed735^:frontend/src/components/shared/SubTabBar.tsx`），无需另行备份。
- **效果**：shared/ 死组件清零；组件库收编为唯一真源（Button/EmptyState/Skeleton/ConfirmDialog/Modal 五件 + SubTabBar 移除）。

## 2026-10-30 — e2e 测试泄漏角色卡清理（4 张）

- **对象**：`config/characters/a3d72673.json`（林挽夏 / user_id=5）及 `c01cf26e`（1005）/ `24c37859`（1004）/ `9f6a282a`（1003）（均为 w11 e2e 跑动产生的账号克隆卡）。`config/characters` 被 `.gitignore:120` 忽略、无 git 轨迹；删前逐一核过 name / user_id 归属。
- **根因**：`frontend/e2e/w11_journey.spec.ts`「账号维度」用例每次注册 fresh 账号并触发默认角色克隆，用例无收尾清理 → 每跑一次泄漏一张；第 4 张为初跑接错库（真实 `data/users.db`）的残留。
- **处置**：四张卡连同 `data/knowledge/<id>.json` 派生索引一并删除（索引可由源重建）；该用例已补收尾清理（用 fresh 账号 token 删净名下角色卡），复跑实证角色卡稳定 41 张。
- **登记**：对抗验收三轮发现（e2e 首次真机执行 + 长期泄漏），非批 7 代码缺陷。

## 2026-11-07 — TemplatesPage 与专属测试删除（P2 模板页并入角色页）

- **对象**：`frontend/src/pages/TemplatesPage.tsx`（167 行）+ `frontend/src/tests/components/TemplatesPage.test.tsx`（153 行）。
- **依据**：用户裁决「/templates 和 /roles 属于冗余设计」；公共卡浏览/克隆职能已并入 `/roles` 的「公共角色卡」分段（`RolesPage.tsx` 新增 `PublicCard`），`/templates` 路由改为重定向 `/roles`，导航项移除。
- **删除前核验**：全文件读完；全仓 grep 引用面 = App 路由（已改重定向）、navGroups（已移除）、Breadcrumb（保留 `/templates` 归「角色」，重定向后不渲染）、HelpGuidePage（指引文案待下一批更新）、RolesPage（入口已改锚点）。克隆能力本体（`api/templates.ts`、`/api/character-templates`）**未删除**，只删页面外壳。
- **可恢复性**：git 历史可取回（`git show <commit>^:frontend/src/pages/TemplatesPage.tsx`）。
- **效果**：删除 3 个页面级用例；克隆成功/失败判定的行为由 RolesPage 的公共卡逻辑承接（后续补对应用例）。

## 2026-11-07 — PsychProfilePage 独立页删除（P8 心理画像并入状态页）

- **对象**：`frontend/src/pages/PsychProfilePage.tsx`（363 行）。
- **依据**：用户裁决「心理画像和状态中心合并，心理画像属于记忆的一部分」。页面内容抽取为 `frontend/src/components/psych/PsychProfileCard.tsx`（`PsychProfileCard({characterId, characterName})`），在角色状态页渲染；`/psych` 旧链接重定向到当前角色的状态页，导航项移除。
- **删除前核验**：三个测试文件（重置业务判定/scope 同源/情绪信号口径）全部改挂卡片组件并全绿；`/api/psych/*` 后端端点零改动；免责条与热线文案原样保留在卡片内。
- **可恢复性**：git 历史可取回。

## 2026-11-08 — 设置面收敛：账号页个人偏好区删除（D-A）+ 主动消息引擎运维页整机删除（D-B）

- **依据**：用户裁决（2026-11-08，逐字）——D-A「个人偏好区（`/settings/account` 的回复模式+拟人节奏+保存个人节奏按钮）功能正确但范围划定错误——整块从账号页删除，能力划归为用户×角色的角色设置」；D-B「`/settings/proactive` 整机删除：页面、路由、侧栏入口、RoleGuard 白名单条目、`ProactiveOpsTab` 组件与其专测全部删除；全局主动急停与出厂默认值不再有任何 UI，只保留既有 API 与代码常量」。
- **删除清单（D-B · 文件级）**：
  - `frontend/src/pages/SettingsProactivePage.tsx`（28 行整文件）——页面外壳，含「出厂默认值与引擎运维」横幅。理由：页面整机下线。
  - `frontend/src/tests/components/ProactiveOpsTab.test.tsx`（165 行整文件）——页面内容的专测（全局表单可见 / 503 错误态 / 骰子闸+统计 / 非 admin 视图）。理由：被测组件已删，用例随之删除。
  - `frontend/src/tests/components/RoleSettingsTabsHistory.test.ts`（整文件）——`normalizeProactiveHistory` / `localDayKey` / `formatHistoryTime` 的纯函数专测。理由：三个函数唯一消费者是被删运维页的「账本回放/消息统计」，函数随页删除。
- **删除清单（D-B · 文件内切除）**：
  - `frontend/src/components/admin/RoleSettingsTabs.tsx`（1913 行 → 851 行，`wc -l` 实读）：`ProactiveOpsTab`（原 770–1638 行，约 870 行：个人主动节奏表单 / 全局频率 / 回复模式作用域 / LLM 决策参数 / 零 token 骰子闸区 / Agent Plane 回放与记忆整理 / 拟人度与话题全局挂载 / 消息统计 / 最近主动消息只读区）、`ProactiveScopeBadge`、`UserFreqKey`、`DiceGateConfig`/`DiceGateLastRoll`/`DiceGateState`/`DEFAULT_DICE_GATE`/`DICE_NUM_FIELDS`/`ProactiveConfigPayload`、`ProactiveHistoryItem`/`normalizeProactiveHistory`/`localDayKey`/`formatHistoryTime`、`StatCard`、以及随之失效的 import（`useCallback`、`useQueryClient`、`Badge`、`useUserProactiveConfig`、`proactiveGetConfig`/`proactiveHistory`/`proactivePause`/`updateProactiveConfig`、`userProactivePause`/`updateUserProactiveConfig`/`clearUserProactiveConfig`、三个 `UserProactive*` 类型、`adminListUsers`、`HumanizeSection`、`TopicStateSection`）。理由：全局运维面唯一承载者，用户裁决不再提供 UI。
  - `frontend/src/App.tsx`：`AdminProactivePage` 惰性 import + `<Route path="proactive">`（含其上的 `RoleGuard roles={['admin']}` 条目）。理由：路由下线，深链落 `path="*"` 404。
  - `frontend/src/components/layout/navGroups.tsx`：管理后台「主动消息引擎」入口（`/settings/proactive`）。理由：入口下线。
  - `frontend/src/components/auth/RoleGuard.tsx`：注释里的 `/settings/proactive` 举例改为 `/admin/*`（组件本身保留，仍为 `/admin/*` 提供服务）。理由：删除后不留死引用。
- **删除清单（D-A）**：
  - `frontend/src/pages/SettingsAccount.tsx`：`MyPreferencesSection` 组件（原 383–629 行：回复模式三选 + 拟人节奏表单 + 「保存个人节奏」+ 局部 state/effect/请求）与页面挂载点，以及随之失效的 `getMyReplyMode`/`setMyReplyMode`/`getMyHumanize`/`saveMyHumanize`/`clearMyHumanize` import 与 `SlidersHorizontal`/`Loader2` 图标。理由：范围划定错误，能力划归「我 × 角色」面板。
  - `frontend/src/api/system.ts`：`getMyReplyMode` / `setMyReplyMode` / `getMyHumanize` / `saveMyHumanize` / `clearMyHumanize` 五个客户端函数（全仓零消费）。理由：对应后端端点 `/api/user/reply-mode`、`/api/user/humanize` 同批退役。
- **删除前核验**：五个待删文件/区块**全文读完**；全仓 grep（`frontend/src` + `frontend/e2e`）确认：`getMyReplyMode|setMyReplyMode|getMyHumanize|saveMyHumanize|clearMyHumanize|SettingsProactivePage|ProactiveOpsTab` 删除后**零命中**；`/settings/proactive` 仅剩注释与「已下线」断言；`normalizeProactiveHistory|localDayKey|formatHistoryTime` 仅被被删用例引用。改写方：`RoleGuard.test.tsx`（路径换 `/admin/users`）、`RoleSettings.test.tsx`（六组编号）、`SettingsAccount.test.tsx`（偏好区改为缺席断言）、`CharacterSettingsPanel.test.tsx`（新增 D-C 用例 + 错误文案）、`e2e/w11_journey.spec.ts`（运维页用例改为「404 + 侧栏无入口 + 角色页无全局面」）。
- **未删除（明确登记，避免误判漏删）**：`frontend/src/components/admin/HumanizeSection.tsx`、`frontend/src/components/admin/TopicStateSection.tsx` 及其 store（`humanizeStore`/`topicStateStore`）与专测**保留**——它们原挂载于被删运维页，现无挂载点；是否随 D-B 一并退役超出本任务书列举范围，交主控裁决。
- **可恢复性**：全部为 git 跟踪文件，`git show <commit>^:<path>` 可取回；无数据删除（无 schema/DB 写）。
- **效果**：`/settings/proactive` 全链清零（页面/路由/侧栏/守卫条目/内容组件/专测）；账号页只剩「协议与同意 / 我的数据 / 注销账号」三块；回复模式改由「我 × 角色」快照承载（D-C）。

## 2026-11-15 — 收尾批：data/knowledge 累积测试垃圾清理（untracked，gitignore 全覆盖）

- **对象**：`data/knowledge/sources/<test-cid>.json` + `.json.lock` + `data/knowledge/<test-cid>.json`（BM25 派生索引）三件套 × **157 对**，另有非卡死派生索引 8 个（索引在、真源不在、非现存卡 id）。
- **依据**：conftest `isolate_runtime_state_files` 此前不含 knowledge store（`character_knowledge_service._DEFAULT_INDEX_DIR` / `source_store._DEFAULT_ROOT` / 单例构造），角色设置/注销/公开覆盖等用例的测试角色（「Bob 的卡」「Alice 的卡」等夹具命名）每次全量都把真源+索引写进真实 `data/knowledge/`，随跑次累积。本批同步补 conftest 沙箱（根治再发）。
- **删除前核验**：① 全部候选与 `config/characters` 真实卡 id **零重叠**（45 卡 + default）；② 今日 17 对 birthtime=今日全量跑时刻，uuid4 新建**非覆写**，零数据损失；③ 第一版孤儿清理曾把 39 个真实卡卡派生索引（无上传源、仅卡名/锚点 chunk 的合法态）误判为垃圾——「真实卡重叠即中止」断言拦截，人工复核后保留；④ 删除脚本走 UTF-8 落盘文件执行（bash 内联中文匹配三次跑出 157/0/105 的编码不稳定教训，见 LOG 本批条目）。
- **可恢复性**：全部为 gitignore 未跟踪文件，git 历史无轨迹；测试角色由夹具随时可再造，派生索引由 `ensure_index` 重建——无需备份。
- **终态**：sources=1553 / 派生索引=1592 / 孤儿=39（全为真实卡合法派生）；标记残留 0、今日残留 0。


## 2026-11-22 — 淘汰清理批：前后端一致性审计（dwfrun-8ff3816a）确认的 20 条零消费端点 + 前端死封装整删

- **依据**：2026-11-21 一致性审计（后端 249 操作/207 路径 vs 前端 175 调用点，仅前端断裂 0、行为不一致 0）定性 20 条「仅后端且全仓零消费」端点 + 4 条「双端皆死」候选；删除前逐条 grep 复验（tests/scripts/tools/frontend/src/e2e）零命中后执行。用户授权「完成研讨之后直接执行相关修复」。
- **删除清单（后端 23 操作 / 20 路径；实测内省 250→227 操作、208→188 唯一路径）**：
  - `api/routers/users_routes.py` **整文件**（7 端点：`GET /api/users`、`GET /api/users/{id}`、`GET /api/users/{id}/chat`、`GET /api/users/{id}/emotion`、`POST /api/users/{id}/role`、`POST /api/users/{id}/reset`、`DELETE /api/users/{id}`）——前端消费链（src/api/users.ts）已随 08-27 批删除（DELETION_LOG 2026-08-27 条目），功能由 `/api/admin/users` 族承接；`api/app_factory.py` 装配两行连带删除。
  - `api/routers/chat_routes.py`：`GET /api/sessions`（列出本人活跃会话）——全仓零消费（同族 `POST /api/session` 有 e2e 探针消费故保留）。
  - `api/routers/misc_routes.py`：`GET /api/meta`（docstring 声称「前端启动判断 BYOK 引导」从未实现，前端实际走 `X-Error-Code: BYOK_REQUIRED` 响应头拦截链）——连带删除 e2e 契约钉（`frontend/e2e/capabilities.spec.ts` 该用例与头注释同步改写）；`GET /api/logs/stream`（SSE 日志流全仓零消费，前端日志页走 `GET /api/logs` 轮询）。
  - `api/routers/wechat_routes.py`：**connections 块整删**（`GET/POST/PUT/DELETE /api/wechat/connections*` 4 端点 + `CONNECTIONS_FILE`/`_load_connections`/`_save_connections`/`WechatConnectionCreate`/`WechatConnectionUpdate` + 孤儿导入 json/time/Path）——D16（2026-10-12「谁扫码谁聊」）前旧多连接 CRUD 模型，存储文件仅自引用；文件头注释改为绑定管理 API 定位。
  - `api/routers/wechat_channel_routes.py`：`GET /api/wechat/channel/list`——与 `GET /api/wechat/channel`（返回体已含 channels 数组）功能重复，前端死封装 `wechatChannelList` 连带删。
  - `api/routers/memory_routes.py`：`DELETE /api/characters/{id}/favorites/{memory_id}`——前后端均零消费（shisi 面 DELETE favorite 按 fav_id 的 admin 端点保留）。
  - `shisi/api/sticker_routes.py`：`GET /api/shisi/stickers` + `POST /api/shisi/stickers/recommend` + `RecommendRequest`——HTTP 面零消费；**服务层保留**（`list_by_category`/`recommend` 经 `shisi/wechat/sticker_adapter.py` 在役）。
  - `shisi/api/memory_routes.py`：`GET /api/shisi/memory/{character_id}` 占位端点（返回「记忆查询需要对接现有MemoryPipeline」文案）——占位假文案不如 404 干脆，连带删除通配路由顺序注释。
  - `api/routers/training_routes.py`：`POST /api/training/clean` + `POST /api/training/test` + 孤儿 `_style_preview_sync`——前端 training.ts 死封装连带；`_training_dir`/`_live_tone_mimic` 有其他消费保留。
  - `api/routers/storyline_routes.py`：`GET /api/characters/{id}/storyline/progress` + `POST /api/characters/{id}/storyline/reset`——双端皆死候选经删除前复验确认（前端唯一消费方 StorylineIndicator 是孤儿组件）。
- **删除清单（前端）**：
  - `frontend/src/api/wechat.ts` **整文件**（4 个 connections 封装 + DTO，连 client.ts 桶导出都有）；
  - `frontend/src/components/storyline/StorylineIndicator.tsx` **整文件**（孤儿组件，全仓无挂载点）；
  - `frontend/src/api/characters.ts`：`removeFavorite`/`getStorylineProgress`/`resetStoryline` 三函数；`StorylineProgress` 类型 import 连带；
  - `frontend/src/types/api.ts`：`StorylineState`/`StorylineCurrentStage`/`StorylineProgress` 三类型（仅 progress 端点消费链使用）；
  - `frontend/src/hooks/useQueries.ts`：`useStorylineProgress`/`useResetStoryline` 两死 hook；
  - `frontend/src/api/training.ts`：`trainingClean`/`trainingTest`；`frontend/src/api/system.ts`：`wechatChannelList`；
  - `frontend/src/api/client.ts`：四处桶导出/import 区同步收口（wechat 域 import+export 块整删）；
  - `frontend/src/tests/components/WeChatPage.test.tsx`：`vi.mock('../../api/wechat')` 死 mock 块删除。
- **测试连带**：`tests/test_ops_lifecycle.py` expected_paths 去 `/api/users` 代表路径（docstring 同步 8→7）；e2e capabilities.spec.ts /api/meta 用例删除（注释改指 X-Error-Code 契约链）；`tests/test_api_routes.py` 挂载矩阵全量更新（misc 17→15 / chat 11→10 / users 行删除 / training 19→17、总贡献断言 `test_total_contribution_is_93`→`_is_81` 与 docstring 演进史、模块清单 9→8）——🔴 该矩阵系删除前 grep 盲区（参数化描述串未含路径字面量），八块全量暴露后补修；`tests/test_attribution_context_contract.py::test_session_create_and_list_use_authenticated_owner` 函数级调用 `chat_routes.list_sessions`（同为 grep 盲区）→ 归属隔离语义改挂 SessionManager 层（读侧唯一实现）；`tests/test_p1_batch5_api_tools.py` 的 `test_test_clone_route_returns_style_via_live_mimic` + `test_test_clone_runs_blocking_part_off_event_loop` 两用例随被测函数 `test_clone` 整体退役（收集 5348→5346 精确吻合）。
- **删除前核验**：每条目标删除前全文读完；两轮 grep（审计独立复核 + 本批执行前）tests/scripts/tools/frontend/src/e2e 零命中；内省实测 227/188；受影响面定向 7 文件 138 passed；ruff 全仓 0。
- **未删（明确登记）**：`GET /api/meta` 的替换契约=前端 `client.ts` X-Error-Code 拦截（在役）；shisi stickers 服务层（`list_by_category`/`recommend`）与 `POST /api/shisi/stickers/import`/`PUT /characters/{cid}/stickers`/`DELETE /{sticker_id}` admin 面（有测试消费）保留；`POST /api/memory/diary/seed`（FUNCTION_INVENTORY N-DIARY-2 登记的演示注入面）与 `GET /api/characters/{id}/knowledge/vault/features`（调试面）**保留**——零消费但用途声明明确，存疑项留 owner 裁决。
- **可恢复性**：全部 git 跟踪文件，`git show <commit>^:<path>` 可取回；无数据删除。

---

## 2026-12-22 许可 / 证书 / 合规声明类文件与文字清理（W11 收口批）

**范围**：全仓（排除 `.git` / `node_modules` / `.venv*` / `build` / `dist` / `data` / `release` / APK / `third_party` 源码）；只清许可声明与临时产物，未改业务代码、未动 API/契约。未 commit/push（主控统一提交）。

### 一、删除文件（物理删除）

**跟踪文件（工作树已删，索引待主控提交）**
- `LICENSE`（根，MIT 许可证全文）；
- `app/LICENSE`；
- `docs/app/2026-12-22-指南W11-许可与匿名化清单.md`（W11 清单，材料并入交付报告）。

**`third_party/` 许可声明文件（源码 / README / 脚本 / SOURCES 清单保留）**
- `third_party/dsh-go/runtime/bridge/dsh-go-bridge/PRESET-NOTICE.txt`；
- `third_party/dsh-go/runtime/ohos/licenses/texts/` 下 21 件声明：`async-lock-1.4.1/AUTHORS`、`buffer-6.0.3/AUTHORS.md`、`clean-git-ref-2.0.1/APACHE-2.0.txt`、`clean-git-ref-2.0.1/PACKAGE-DECLARATIONS.txt`、`diff3-0.0.3/diff3.js-LICENSE.txt`、`diff3-0.0.3/onp.js-LICENSE.txt`、`GNU-GPL-3.0/GPL-3.0.txt`、`GNU-LGPL-3.0/LGPL-3.0.txt`、`ignore-5.3.2/LICENSE-MIT`、`isomorphic-git-1.44.9/IS-GIT-REF-NAME-VALID-NOTICE.txt`、`isomorphic-git-1.44.9/managers/index.umd.min.js.LICENSE.txt`、`isomorphic-git-1.44.9/models/index.umd.min.js.LICENSE.txt`、`isomorphic-git-1.44.9/ZENFS-NOTICE.txt`、`just-bash-3.6.0/ANGULAR-BUNDLED-NOTICE.txt`、`minimisted-2.0.1/PACKAGE-DECLARATIONS.txt`、`mixmark-io--domino-2.2.0/ANGULAR-LICENSE.txt`、`mixmark-io--domino-2.2.0/ANGULAR-STYLE-PARSER-NOTICE.txt`、`nodable--entities-3.1.0/UPSTREAM-LICENSE.txt`、`pako-1.0.11/ZLIB-NOTICE.txt`、`sha.js-2.4.12/SHA1-NOTICE.txt`、`sql.js-1.15.2/AUTHORS`、`tokenizer--token-0.3.0/README-LICENSE.txt`、`typescript-5.9.3/ThirdPartyNoticeText.txt`；
- `third_party/dsh-go/runtime/ohos/licenses/README.md`、`third_party/dsh-go/runtime/ohos/licenses/manifest.json`（许可清单文档 / 数据）；
- `third_party/dsh-go/runtime/ohos/linux/native/THIRD-PARTY-NOTICES.txt`；
- `third_party/operit/LICENSES/LGPL-3.0-only.txt`；
- 上列文件删除后遗留的空目录（`licenses/texts/**`、`operit/LICENSES/`）一并清空。

**临时 / 过期构建产物（gitignored，可再生）**
- `build/dsh-runtime/` 整目录：`part_aa` / `part_ab` / `part_ac` 下载分片、`manifest.json`、`bin/*.so` 提取中间物（构建脚本 `scripts/dsh-runtime-build.{sh,ps1}` 可重新生成）；
- `logs/api.log`（运行期日志）；
- `marketing/04-video/engine/render_all.log`、`render_v0.log`（过期视频渲染日志）。

### 二、修改文件（仅文字 / 注释 / 索引，无业务逻辑变更）

- `LOG.md`：W5/W6 条目去 `AGPL+MIT 声明+UPSTREAM.md` / `LGPL 声明+UPSTREAM.md` 描述；W10/W11 条目去已删清单文件引用；
- `docs/HANDOFF_REPORT.md`：去 W11 清单引用与协议名（AGPL/MIT/LGPL/UPSTREAM.md）描述，报告清单收口到 W1–W11 交付报告与 W5W6 接入报告；
- `docs/app/2026-12-23-W4W7W8与学术端侧研究.md`：删「许可边界」条、C.5「许可与匿名化复核」条（编号顺延）、C.6「许可清单再分发义务」条；保留 commit 哈希与模块技术事实；
- `docs/legal/USER_AGREEMENT.md`：去 MIT 许可证条款、`LICENSE` 文件引用与「开源项目」表述；隐私 / 心理健康边界 / 微信使用 / 免责 / 行为规范条款原样保留；
- `docs/app/2026-12-22-指南W1-W11-交付报告.md`：W11 条去「许可证/声明类清单」表述；
- `.aoci/baseline.json`：去已删根 `LICENSE` 基线条目；
- `aoci.code.txt`：去 `LICENSE` 索引行；
- `app/android/gradlew`、`app/android/gradlew.bat`：去文件头 Apache / MIT 许可注释块（脚本逻辑未动）；
- `app/android/app/src/main/res/drawable/rn_edit_text_material.xml`：去文件头 Apache 许可注释块；
- `frontend/src/pages/IntroPage.tsx`：去 MIT / 开源标识文案、注释与 aria-label；
- `frontend/src/tests/components/IntroPage.test.tsx`：断言同步为现行「完全免费使用」，GitHub 仓库链接断言保留。

### 三、有意保留（例外与原因）

- **`app/android/app/debug.keystore`**：release 构建签名必需，全仓唯一保留的证书 / 密钥类文件；`app/android` 与 `android/` 下无其他证书文件残留。
- **业务公告通知代码**：`api/app_v1/routes_notice_v18.py`、`store_v18_notice.py`、`app/src/api/noticeApi.ts`、`NoticeCenterScreen.tsx`、`tests/app_v1/test_app_notice_v18.py`——`notice` 为公告 / 通知中心业务功能，非许可声明，未动。
- **市场 manifest `license?: string` 契约字段**（`app/src/features/market/vm.ts`、`app/src/api/marketApi.ts`）及其测试 fixture：属 API 契约，按「别改 API/契约」保留。
- **历史研究 / 裁决 / 归档文档中的上游协议事实**：`LOG.md` 历史条目、`docs/research/`、`docs/ARCHIVE-AGENTS-HISTORY.md`、`docs/DECISION_LEDGER.md`、`docs/VISION.md`、`docs/app/2026-12-23-独立对抗验收报告.md` 等——作为历史技术事实留档，未删改；验收报告中对已删 W11 清单 / 许可附件的记述为审计快照，原样保留。
- **`third_party/` 源码与工具脚本**：`licenses/verify.py`、`prune-experiment.py` 为 vendored 工具脚本保留；`config/` / `services/` / `android/dsh-engine/` / 未跟踪 operit 源码与配置均无许可表述命中。
- **`backups/`**：测试账号清洗与迁移审计快照，不可再生，保留。
- **`package-lock.json` / `app/package-lock.json`**：依赖 license 元数据为锁文件生成内容，未手改。
- **`release/` 已有 APK**、**`docs/app/2026-12-23-*.md`** 研究报告：按指令保留。

### 四、验证

- 改动 / 新增 JSON 5 份（`.aoci/baseline.json`、`config/plugins/operit_graph_memory.json`、`config/plugins/operit_toolpkg.json`、`config/operit/toolpkg/operit_task_planner.json`、`config/operit/toolpkg/operit_text_stats.json`）`ConvertFrom-Json` 全部通过；
- 磁盘复扫：自有目录无 `.pem` / `.crt` / `.cer` / `.p12` / `.key` / `.pfx` / `.jks` / `.bks` 证书密钥文件；跟踪文件无 `LICENSE` / `LICENCE` / `COPYING` 命名残留（业务 `notice` 文件除外）；`third_party/` 无许可命名文件残留；
- 历史文档与代码中的 `PII 匿名化` 为安全功能名（`security/pii_anonymizer.py` 链），非许可声明，保留。
