# 指南 W5/W6：DSH 与 Operit 端侧运行时接入报告

- 日期：2026-12-22
- 仓库 HEAD：`709a808`
- 范围：fork 上游 DSH Go（取执行层、弃 Flutter 壳）与 Operit（按模块摘执行件、弃 Compose 壳）到 `third_party/`；宿主 Android `dsh-engine` 模块骨架；runtime 构建脚本；后端 `runtime_dsh.py` + `runtime_router.py` + 插件清单；定向测试。
- 本轮纪律：**不 commit / 不 push / 不部署主服务**；未改 `routes_*.py` / `router.py`；未碰图程目录。

## 1. 结论概览

| 项 | 状态 | 说明 |
|----|------|------|
| dsh-go 上游 vendored | ✅ 完成 | `third_party/dsh-go/`，25.3 MB（解压）/ tar 5.5M、1717 项；保留 runtime/tooling/sdk/examples + Android Kotlin 精选子集 |
| Operit 上游 vendored | ✅ 完成 | `third_party/operit/`，1.1 MB / tar 259K、268 项；摘取 quickjs、llm、showerclient、tools（toolpkg/compose_dsl/example_packages/mcp_bridge/shower）、aidl、accessbility/root/system |
| Android 宿主模块骨架 | ✅ 完成（未编译验证） | `android/dsh-engine/` 9 个文件；`DshEngine` / `DshDeviceControl` / `DshPluginHost` / `DshEnginePackage` / `DshEngineModule`；已注册到 `settings.gradle` 与 `MainApplication.kt` |
| runtime 构建脚本 | ✅ 完成（未实跑） | `scripts/dsh-runtime-build.sh` / `.ps1`；本机无完整工具链与 1GB runtime 构建条件，未执行 |
| 后端通道 `runtime_dsh.py` | ✅ 完成 | 四方法 `submit_task / stream_events / approve / cancel`；错误原样透传，不伪造成功 |
| 路由 `runtime_router.py` | ✅ 完成 | 纯函数 `route_task / route_task_detail`；native / dsh_engine / academic_mcp；图程分支保留但默认禁用 |
| 插件清单 `dsh_engine.json` | ✅ 完成 | `schema=aiy.plugin/2`，`kind=runtime`，embedded=true，target=dsh，endpoint 127.0.0.1:3080 |
| 定向测试 | ✅ 11 passed | `tests/app_v1/test_wave8_runtime_dsh.py`；ruff check / format 全过 |
| 生产部署 | ⛔ 未做 | 按任务要求不部署、不重启 `ai-girlfriend`、不改 `.env` 与主服务 unit；dsh-engine 上生产待主控统一接入 |

## 2. 文件清单

### 2.1 后端 / 配置 / 脚本（本仓 tracked 域）

| 路径 | 作用 |
|------|------|
| `services/runtime_dsh.py:48` | `DshRuntimeClient`：DSH 引擎 loopback 通道；`submit_task`（:79）、`stream_events`（:95）、`approve`（:129）、`cancel`（:136）；`DshRuntimeError`（:34）携带 `status` / `detail` |
| `orchestrator/runtime_router.py:86` | `route_task(task) -> provider_id`；`route_task_detail`（:91）返回 `{provider, reason}`；纯函数无 IO |
| `config/plugins/dsh_engine.json` | v2 runtime 清单：endpoint `http://127.0.0.1:3080`，trusted_host `127.0.0.1`，auth token env `DSH_ENGINE_TOKEN`，cloud_fallback.enabled=false，permissions `device_control/filesystem/shell` |
| `scripts/dsh-runtime-build.sh` | WSL/CI 构建：`tooling/setup-toolchain.sh` → `runtime/build-runtime.sh <arch>` → `dsh-runtime-<arch>.tar.zst` + sha256 |
| `scripts/dsh-runtime-build.ps1` | Windows 入口，路径换算到 WSL 挂载后转发 `.sh` |
| `tests/app_v1/test_wave8_runtime_dsh.py` | 清单 schema 校验；四方法 mock transport 成功快照 / HTTP 错误 / 连接失败 / SSE 解析；路由分类与图程禁用分支 |

### 2.2 Android 宿主模块 `android/dsh-engine/`（0.01 MB，9 文件）

| 文件 | 类 / 职责 |
|------|----------|
| `build.gradle.kts` | AGP library 模块；`namespace=com.fourteen.aigirlfriend.dsh`；依赖 `react-android` |
| `src/main/AndroidManifest.xml` | 空清单（无独立组件声明） |
| `DshEngine.kt:32` | 引擎状态机：`status / start / stop / installRuntime / runtimeInstalled`；缺 rootfs → FAILED + 明确 reason，不假装 ready |
| `DshDeviceControl.kt:20` | `screen / tap / type / back / openApp`；未接 a11y/Shizuku/root 前返回结构化失败 |
| `DshPluginHost.kt:14` | 插件卡 / 表单 / 面板桥占位；`listPlugins()` 空表待注册表接入 |
| `DshEngineModule.kt:30` | RN NativeModule `DshEngine`：生命周期、任务桥、审批/取消、设备；事件经 `dsh-engine-events` 事件通道下发（`EVENT_NAME` :127） |
| `DshEnginePackage.kt:11` | `ReactPackage` 注册 `DshEngineModule` |
| `consumer-rules.pro` / `proguard-rules.pro` | ProGuard 预留 |

注册改动（最小改动）：
- `app/android/settings.gradle`：`include ':dsh-engine'`，`projectDir` 指到仓根 `android/dsh-engine`。
- `app/android/app/src/main/java/com/fourteen/aigirlfriend/MainApplication.kt`：`import ...dsh.DshEnginePackage` + `add(DshEnginePackage())`。

### 2.3 第三方 vendored（`third_party/`，已被 `.gitignore` 忽略，本地保留）

| 目录 | 体积 | 条目 | 说明 |
|------|------|------|------|
| `third_party/dsh-go/` | 25.3 MB 解压（tar 5.5M） | 1717 | 上游 dsh-go 精选子集；`UPSTREAM.md` 记录 commit / 保留丢弃 / 许可 |
| `third_party/operit/` | 1.1 MB（tar 259K） | 268 | 上游 Operit 精选子集；`UPSTREAM.md` 记录 commit / 摘取落点 / 许可 |

## 3. 上游 vendor 事实

### 3.1 dsh-go

- 上游：`https://github.com/ccch1mneyyy/dsh-go`
- commit：`77e63ba86aace810860b0326ae175c14d09f6029`
- 摘取方式：生产机 `/tmp/dsh-go`（depth1 clone，926M）→ GNU tar 精选（`--exclude` 置于位置参数前）→ scp 解压到本地。
- 保留：`runtime/`（执行层：patches/bridge/agent-host/locks/tawcroot 等，20.05M）、`tooling/`（工具链脚本，0.14M）、`sdk/plugin-kit/`（0.9M）、`examples/`（0.21M）、Android Kotlin 精选目录 `phone/ root/ runtime/ launch/ diagnostics/ files/ nativefiles/ remote/`。
- 丢弃：`app/lib/` Flutter 壳、`app/assets/` 吉祥物资产、`app/test/`、`app/integration_test/`、`app/ios|ohos|linux|windows|shaders|tool`；`runtime/tests/` 与缓存/产物；`tooling/fixtures|companion|benchmark|ios|ohos|desktop` 与 `test_*.py`；`packages/ market/ site/ docs/ services/ infra/`。
- 许可：根 `LICENSE` AGPL-3.0；`sdk/plugin-kit/LICENSE` MIT；`examples/` 各插件 LICENSE MIT；第三方通知见 `THIRD_PARTY_NOTICES.md`。
- 重写边界（已写入 `UPSTREAM.md`）：vendored 源码仅作参考实现，不直接编译进宿主；`phone/` 内对上游 companion/pet 桥接件的引用必须在移植时剥离。

### 3.2 Operit

- 上游：`https://github.com/AAswordman/Operit.git`
- commit：`5311d673a40ab013bec183b727b4ce69e79427b3`
- 摘取方式：生产机经 gh-proxy 浅克隆 `https://gh-proxy.com/https://github.com/AAswordman/Operit.git` → `/tmp/operit` → tar 精选 → scp 解压。
- 摘取方向：`quickjs/`（QuickJS JNI 桥）、`llm/`（llama.cpp / MNN 的 C+++Kotlin 源码）、`showerclient/`（投屏 / Shell 环境桥）、`tools/toolpkg|compose_dsl|example_packages|mcp_bridge|shower`、`app/src/main/aidl/`、`defaultTool/accessbility|root`、`core/tools/system`（Shizuku/Root/无障碍授权与执行器）。
- 丢弃：Compose 应用壳与其余 UI/角色/聊天/桌宠目录；`avator/ web-chat/ annual-report/ docs/ examples/ terminal/ ci/ cmake/`；全部二进制产物（`**/*.so|*.aar|*.jar|jniLibs|androidTest`）。
- 未随 vendor 分发的大件：
  - `llm/mnn/src/main/jniLibs/arm64-v8a/libsherpa-mnn-jni.so`（3,755,168 B，预编译 .so）；
  - `showerclient/src/main/assets/shower-server.jar`（1.1 MB 预编译件）。
  - 二者需按上游 release 获取或由 C++ 源码重建；本地 vendor 不含可执行二进制。
- 许可：HEAD `LICENSE` 为 MITNC-1.0 授权范围声明；早期 LGPL-3.0-only 贡献保留在 `LICENSES/LGPL-3.0-only.txt`，相应文件继续受 LGPL-3.0-only 约束。应用图标（国作登字-2026-F-00271809）为登记美术作品，不搬运。

## 4. 后端实现说明

### 4.1 `services/runtime_dsh.py`

桥协议对齐指南 §9.5：

| 方法 | 端点 | 请求体 |
|------|------|--------|
| `submit_task` | `POST /aiy/task` | `{session_id, text, attachments?, profile?}` |
| `stream_events` | `GET /aiy/events?session_id=` | SSE 流，事件 `delta/tool/approval/done/error` |
| `approve` | `POST /aiy/approve` | `{session_id, approval_id, decision}` |
| `cancel` | `POST /aiy/cancel` | `{session_id}` |

- 端点默认 `http://127.0.0.1:3080`；env 覆盖优先级 `DSH_ENGINE_URL` > `AGF_DSH_ENGINE_URL` > 默认。token 取 `DSH_ENGINE_TOKEN`，以 `Authorization: Bearer` 注入。超时 `DSH_ENGINE_TIMEOUT_MS`（默认 5000ms）。
- 传输可注入（`transport=`，测试用 `httpx.MockTransport`）；模块级复用客户端工厂 `default_client()`。
- 错误语义：连接失败 / 非 2xx / 响应非 JSON 一律抛 `DshRuntimeError`（带 `status`、`detail`），不返回伪造成功；SSE 单条事件解析失败降级为 `{"type","payload": raw}`，不中断整条流。

### 4.2 `orchestrator/runtime_router.py`

`route_task(task)` 分类（优先级：显式 `provider` > `routing.hint` > 关键词 > 默认 native）：

- `native`：宿主内置轻工具 / 对话；
- `dsh_engine`：设备操控、文件、自动化、安装执行类关键词；
- `academic_mcp`：论文 / 文献 / 综述 / 竞赛 / 建模等学术流程关键词；
- 图程（dscript）关键词命中后仍落 `native`，reason 标注 `dscript route disabled by decision`（暂缓分支，默认不启用）。

纯函数、无 IO；未在 `optimized_orchestrator.py` 内挂 hook（该文件工作树干净、属编排 owner；接线由主控统一处理）。

### 4.3 清单 `config/plugins/dsh_engine.json`

`schema=aiy.plugin/2`、`kind=runtime`、`embedded=true`、`target=dsh`、`endpoint=http://127.0.0.1:3080`、`trusted_host=127.0.0.1`、`auth.scheme=token`（env `DSH_ENGINE_TOKEN`）、`cloud_fallback.enabled=false`、`permissions=[device_control, filesystem, shell]`。v2 registry 读取器属 W2 范围；本清单当前做 JSON/schema 级校验。

## 5. Android 模块骨架与未接线点

- `DshEngine`：状态机 `stopped/booting/ready/failed`；rootfs 未安装 → FAILED；READY 只能由真实健康检查回调置位。骨架未随 APK 分发 rootfs。
- `DshDeviceControl`：五个设备动作均先查引擎就绪；未接无障碍 / Shizuku / root 执行器前返回 `{ok:false, error}`。
- `DshPluginHost`：插件清单占位，待插件注册表接入。
- `DshEngineModule`：RN 桥方法 `start/stop/status/installRuntime/submit/approve/cancel/screen/tap/type/back/openApp`；事件经 `dsh-engine-events` 下发，JS 侧用 NativeDeviceEventEmitter 订阅。`submit/approve/cancel` 在引擎未 READY 时 reject `ENGINE_NOT_READY`，桥接未接线时 reject `NOT_IMPLEMENTED`。

**未完成的接线（待后续）**：rootfs 安装/校验流程；HTTP 提交到引擎 loopback；SSE 事件桥接；无障碍/Shizuku/root 执行器接入；三级确认与敏感拦截（参考 `third_party/dsh-go/.../phone/` 与 `third_party/operit/.../system`）。

## 6. 构建脚本与阻塞

### 6.1 脚本

- `scripts/dsh-runtime-build.sh`：`DSH_GO_SRC`（默认 `third_party/dsh-go`）→ `tooling/setup-toolchain.sh` → 可选 `source tooling/env.sh`（若存在）→ `runtime/build-runtime.sh <arch>` → `build/dsh-runtime/dsh-runtime-<arch>.tar.zst` + `.sha256`。
- `scripts/dsh-runtime-build.ps1`：Windows 入口，`D:\...` 换算到 `/mnt/...` 后经 WSL 调 `.sh`。

### 6.2 阻塞与诚实记录

- 本轮**未实跑** 1GB runtime 构建：本机无完整工具链（JDK17 / Flutter 3.47.7 / Android SDK），且生产机内存紧张（约 196Mi free）；脚本保留可复现命令，不虚构构建结果。
- 指南正文写的 `source tooling/env.sh` 在上游当前 HEAD **不存在**；工具链环境变量由 `tooling/setup-toolchain.sh` 自身导出。脚本已如实记录该差异，`env.sh` 仅在存在时 source。
- 修剪后的 vendored 副本缺完整构建上下文；在完整上游 checkout 上构建示例：
  ```bash
  DSH_GO_SRC=/tmp/dsh-go bash scripts/dsh-runtime-build.sh arm64-v8a
  ```
- 本机 Gradle 编译未验证：当前环境无 Android SDK / 未跑 `./gradlew :dsh-engine:assembleDebug`。真实命令：
  ```bash
  cd app/android && ./gradlew :dsh-engine:assembleDebug
  ```
  阻塞原因：未安装 Android SDK 与 Gradle 工具链；模块 `build.gradle.kts` 引用 `rootProject.ext.compileSdkVersion/minSdkVersion/ndkVersion`，与现有 RN 工程约定一致。

## 7. 测试与静态检查

- 运行器：`.venv-verify/Scripts/python.exe`，env `AI_GF_ENV=dev`、`JWT_SECRET=test-secret-key-0123456789abcdef0123456789abcdef`、`API_KEY_ENABLED=false`。
- 定向测试：`pytest tests/app_v1/test_wave8_runtime_dsh.py -q` → **11 passed**（清单 1、通道成功快照 3、错误透传 3、路由 4）。
- ruff：`ruff check` All checks passed；`ruff format --check` 已格式化。
- 未跑全量测试（按任务纪律）。

## 8. 生产部署状态

- 本轮**未部署** dsh-engine 到生产：未上传二进制 / 未安装 systemd unit / 未重启 `ai-girlfriend`；未改生产 `/opt/ai-girlfriend/.env` 与主服务 unit。
- 上一任务的 Rust sidecar `agf-scorer` 独立监听 `127.0.0.1:8766`（8765 为主服务 WebSocket 通道，禁止占用），与本任务无耦合。
- `third_party/` 已被 `.gitignore` 忽略：vendored 源码本地保留，不随公开仓分发；若后续需入仓分发，须先按 AGPL-3.0 / LGPL-3.0-only 义务重新评估（源码披露、可替换性等）。

## 9. 主控接入步骤与验证

1. 工具链就绪后在完整 checkout 上构建 runtime 包，产物 `build/dsh-runtime/dsh-runtime-arm64.tar.zst`（+ sha256），随 App 分发或由引擎 `installRuntime` 拉取校验。
2. 主服务 env 接入（主控统一改 `.env` / unit）：
   - `DSH_ENGINE_URL=http://127.0.0.1:3080`（端侧引擎 loopback）；
   - `DSH_ENGINE_TOKEN=<强随机>`（若引擎启 token 鉴权）；
   - `DSH_ENGINE_TIMEOUT_MS=5000`（按需）。
3. 后端验证：
   - 健康：`GET {DSH_ENGINE_URL}/health`；
   - 任务：`POST /aiy/task` → 回执；`GET /aiy/events?session_id=` 收流式事件；`POST /aiy/approve`；`POST /aiy/cancel`；
   - 日志/统计：`services.runtime_dsh.default_client()`；通道调用异常在服务端日志可见 `DshRuntimeError`；路由分类理由取 `route_task_detail(task)["reason"]`。
4. 真机 DoD 对照（指南 §6 W6）：首启引擎 `status=ready`；聊天下发设备/文件任务 → 端侧执行 → 宿主会话收到流式事件；需审批任务 → 审批卡片可点可过；断网可执行；卸载/重启状态自愈；DSH 插件可从市场装入并被调用。

## 10. 未完成项与风险

- **未接线**：rootfs 安装/健康检查、HTTP/SSE 桥接、设备执行器（a11y/Shizuku/root）、三级确认与敏感拦截、插件注册表对接。
- **未编译验证**：Android 模块 Gradle 构建未跑；Kotlin 类型与 RN 桥签名待真机/CI 核验。
- **未构建 runtime 包**：1GB rootfs 产物未在本地产出；Operit 预编译 `.so` / `.jar` 未随 vendor。
- **许可风险**：dsh-go 为 AGPL-3.0，Operit 部分贡献为 LGPL-3.0-only；整包闭源搬用不合规，移植须保持独立模块/可替换。
- **边界**：`market_adapters/dsh_index.py`、`operit_mira.py` 属另一 agent 范围，本轮未写；`routes_*.py` / `router.py` 未改。
