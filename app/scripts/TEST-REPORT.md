# 测试与冒烟自检报告（真实执行记录）

执行时间：2026-12-15（Asia/Shanghai）
执行主机：Windows，node v22.23.2 / npm 10.9.8
App：Expo 58.1.3 / RN 0.88.2 / React 19.3.0 / TypeScript 6.0.3
设备：MuMu Player 12 实例 index=1，adb `127.0.0.1:16416`，Android 15
目标包：`com.fourteen.aigirlfriend`

> 本报告所有数字均来自下面列出的真实命令输出，未通过的项如实标注。

## 1. Jest 单元测试基建

### 安装版本（package.json devDependencies）

| 包 | 版本 |
| --- | --- |
| jest | 30.5.2 |
| jest-expo | 58.0.16 |
| @types/jest | 30.0.0 |
| @react-native/jest-preset | 0.88.2（jest-expo 带入） |

### 用例覆盖（只测稳定纯函数，未测并行重写中的 UI 组件）

| 测试文件 | 被测模块 | 覆盖点 |
| --- | --- | --- |
| `__tests__/chatTime.test.ts` | `src/lib/chatTime.ts` | 无效时间戳、当天 HH:mm、昨天、本周星期、更早 YYYY/MM/DD、默认当前时间 |
| `__tests__/worldFormat.test.ts` | `src/features/world/format.ts` | clock、relative（刚刚/分钟/小时/天/未来钳制）、dayLabel、minutesLabel、moodColor、NEED_LABEL 顺序 |
| `__tests__/apiBase.test.ts` | `src/api/base.ts` | isValidApiBase 形状校验、env 优先、app 配置次级、内置兜底、保存值读写与清除；`expo-constants` / `expo-secure-store` 用 jest.mock 打桩 |

### 真实结果：`npm test`（即 `jest --ci`）

```
PASS __tests__/chatTime.test.ts
PASS __tests__/worldFormat.test.ts
PASS __tests__/apiBase.test.ts

Test Suites: 3 passed, 3 total
Tests:       29 passed, 29 total
Snapshots:   0 total
```

**3 个套件 / 29 个用例全部通过。**

### 类型检查：`npx tsc --noEmit`

```
tsc-exit=0
```

无报错，退出码 0。
（过程中曾出现过一次 `src/lib/portrait.ts` JSX 语法报错，属并行重写中的临时状态，复测时已清零；本基建未改动该文件。）

## 2. 真机冒烟

### adb 状态（`wait-emulator.ps1`）

```
设备 online：127.0.0.1:16416
Android 15
wait-exit=0
```

### `smoke.ps1` 真实运行（产物目录 `scripts/out/20261215-105739/`）

| 步骤 | 状态 | 明细 |
| --- | --- | --- |
| adb 就绪 | PASS | device 127.0.0.1:16416 online |
| 冷启动 App / 等首页 | PASS | 前台包 com.fourteen.aigirlfriend |
| 登录 | PASS（SKIP 断言） | 未出现登录表单，按已登录态继续；`.smoke.env` 为空模板，未做登录断言 |
| 进单聊 | PASS | 会话「十四」 |
| 单聊发送第 1 条 | PASS | 已发送 smoke-01 |
| 单聊发送第 2 条 | PASS | 已发送 smoke-02 |
| 重启后回到单聊校验消息 | PASS | 消息 smoke-01 仍在会话内（force-stop 后重启持久化成立） |
| 进多人会话并发送 1 条 | PASS | 会话「周五晚饭局」，已发送 smoke-group |
| 生活页截图 | PASS | 08-life.png |
| 「我」页截图 | PASS | 09-me.png |

**9 项全部 PASS，脚本退出码 0。** 截图 8 张（`02-login` 因无登录表单未截）：

`01-cold-start` / `03-direct-chat` / `04-direct-msg-1` / `05-direct-msg-2` /
`06-relaunch-chat` / `07-group-chat` / `08-life` / `09-me`。

截图已人工核对：`06-relaunch-chat.png` 可见重启后 `smoke-01` 气泡仍在；
`07-group-chat.png` 可见 `smoke-group` 已发出且群成员有回复。

### `shots.ps1` 固定截图（`docs/app/screenshots/1.3.0/`）

10 张全部落盘，退出码 0：

| 文件 | 状态 | 备注 |
| --- | --- | --- |
| 01-login.png | OK | 当前为已登录态，截的是首页（无登录表单可截） |
| 02-messages.png | OK | 消息列表 |
| 03-direct-chat.png | OK | 单聊「十四」 |
| 04-group.png | OK | 多人会话「周五晚饭局」 |
| 05-life.png | OK | 生活页 |
| 06-character.png | OK | 角色页 |
| 07-me.png | OK | 「我」页 |
| 08-settings.png | OK | 「我」页未发现设置入口，截取当前「我」页 |
| 09-moments.png | OK | 未发现独立朋友圈/动态入口，截取生活页 |
| 10-create-role.png | OK | 角色页未发现创建角色入口，截取当前角色页 |

## 3. 后端 pytest（`ci.ps1` 第 3 步）

### 解释器与依赖现状

- 系统 `python` 3.13.16：**未安装 pytest**（`No module named pytest`）。
- 仓库内 `.venv-verify\Scripts\python.exe`：Python 3.12.12，pytest 9.2.0，pytest-asyncio 1.5.0。
- `ci.ps1` 优先使用该 venv；找不到才回退系统 python。

### 基线首跑（`scripts/out/pytest-baseline.log`）

```
collected 90 items
10 failed, 80 passed in 170.71s
exit=1
```

### CI 复测（`scripts/out/ci-run.log`）

```
collected 103 items
9 failed, 94 passed in 169.06s
exit=1
```

### CI 流水线真实结论

```
[PASS] tsc --noEmit
[PASS] jest --ci        （3 suites / 29 tests）
[FAIL] pytest tests/app_v1 -q（exit=1）
CI 中止：后端 pytest 未通过。
ci-exit=1
```

前端两步通过；后端 9 个用例失败，CI 按约定非零退出。

### 9 个失败用例与报错摘要

| # | 失败用例 | 报错要点 |
| --- | --- | --- |
| 1 | `test_group_runtime.py::test_plain_message_yields_silence` | 期望 types 不含 `speech_start`，实际含 |
| 2 | `test_modules_run.py::test_run_note_writes_fact_and_thread` | 备忘回执文案 `嗯，我记住了。`，断言期望 `已经记下了：她周四想吃火锅` |
| 3 | `test_modules_run.py::test_run_note_repeat_is_idempotent` | 重复备忘未出现指定文案（幂等断言 0 == 1） |
| 4 | `test_modules_run.py::test_run_reminder_and_call_write_thread` | 提醒回执 `好，2026-12-19 02:00我提醒你。`，不以 `提醒已安排：` 开头 |
| 5 | `test_presence.py::test_presence_projection_human_readable_and_stable` | `api.app_v1.routes_presence` 无属性 `PHOTO_KEYS` |
| 6 | `test_seed_characters_groups.py::test_seed_characters_listed` | 角色 ids 仅 `['default']`，缺 `alan` / `xiaoman` |
| 7 | `test_seed_characters_groups.py::test_seed_character_detail_card_fields` | alan 详情 404 `APP_CHARACTER_NOT_FOUND`（她暂时不在） |
| 8 | `test_seed_characters_groups.py::test_bootstrap_exposes_seed_characters_and_groups` | bootstrap 角色 ids 缺 `alan` / `xiaoman` |
| 9 | `test_world.py::test_append_event_projects_state` | 投影 mood=56，断言 `mood < 0` 不成立 |

以上失败均位于后端 `api/app_v1/**` 与 `tests/app_v1/**`，不在本次基建可改范围内，未做任何修补。

## 4. 缺口与注意事项

1. **登录断言未执行**：当前包已保持登录态，且 `.smoke.env` 凭据为空；填入 `SMOKE_USERNAME` / `SMOKE_PASSWORD` 后再跑 `smoke.ps1` 才会走表单登录流程。
2. **非 ASCII 输入**：adb `input text` 对中文支持不稳，冒烟消息固定 ASCII；中文输入链路需后续接剪贴板/ADBKeyboard 方案。
3. **三个入口在当前 UI 缺失**：设置、创建角色、独立朋友圈/动态。`shots.ps1` 已按兜底截图并标注，待对应页面落地后补定点截图。
4. **后端测试红**：9 个失败用例为后端并行重写期间的契约/种子数据/回执文案不一致，需后端侧对齐；前端基建不兜底。
5. **pytest 环境**：系统 python 无 pytest，CI 依赖仓库 `.venv-verify`；换干净环境需先装依赖（pytest / pytest-asyncio 及 pyproject 所列后端依赖）。
