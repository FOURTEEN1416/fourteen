# 测试与真机冒烟基建

纯 PowerShell（pwsh 7）+ adb，不依赖 Maestro。仅包含测试与脚本，不改动业务源码。

## 目录

| 路径 | 作用 |
| --- | --- |
| `jest.config.js` | Jest 配置（preset: jest-expo，测试目录 `__tests__`，忽略 dist/android） |
| `__tests__/` | 纯函数单元测试 |
| `scripts/adb.ps1` | adb 通用包装（连接/等待/点击/输入/截图/UI 树解析/文本定位） |
| `scripts/smoke.ps1` | 真机冒烟编排（冷启动 → 登录 → 单聊发 2 条 → 重启校验持久化 → 多人会话 → 生活 → 我） |
| `scripts/shots.ps1` | 10 张固定文件名主屏截图，落 `docs/app/screenshots/<版本>/` |
| `scripts/wait-emulator.ps1` | 阻塞等待 MuMu 设备 online |
| `scripts/ci.ps1` | CI 入口：`tsc --noEmit` → `jest --ci` → `pytest tests/app_v1 -q`，任一步失败非零退出 |
| `scripts/out/` | 冒烟截图与运行日志（已 gitignore） |
| `.smoke.env` | 登录凭据（本地文件，已 gitignore；不存在时 `smoke.ps1` 自动写模板并跳过登录断言） |

## 前端命令

```powershell
cd app
npm test            # jest 全量跑
npm run test:watch  # jest 监听
npm run typecheck   # tsc --noEmit
```

## 真机脚本

```powershell
# 等待模拟器 online（默认 127.0.0.1:16416，Android 15）
.\scripts\wait-emulator.ps1 -TimeoutSec 300

# 冒烟；-Apk 可选，传入先 adb install -r
.\scripts\smoke.ps1
.\scripts\smoke.ps1 -Apk .\ai-girlfriend-release.apk

# 10 张主屏截图（固定文件名）
.\scripts\shots.ps1

# CI 流水线
.\scripts\ci.ps1
```

### 环境变量覆盖

- `AGF_ADB_EXE`：adb 绝对路径，默认 `D:\Program Files\Netease\MuMu Player 12\shell\adb.exe`
- `AGF_ADB_DEVICE`：设备串口，默认 `127.0.0.1:16416`

### `.smoke.env` 格式

```
SMOKE_USERNAME=
SMOKE_PASSWORD=
```

留空或文件缺失：冒烟跳过登录断言（按已登录态继续）。

## 定位策略

- 优先 `uiautomator dump` 解析文本 / content-desc，按包含或精确匹配取节点中心点点击；
- 坐标只在文本定位失败且调用方给了兜底坐标时使用；
- adb 子命令统一走字符串数组 splat，避免 `-p` 等参数被 PowerShell 绑定器拦截。

## 已知限制

- `adb shell input text` 对非 ASCII 支持有限，冒烟文案用 ASCII（`smoke-01` / `smoke-02` / `smoke-group`）。
- 当前 UI 若缺「设置 / 创建角色 / 朋友圈」入口，`shots.ps1` 退而截当前页并在汇总 Note 标注，不臆造页面。
- 后端 pytest 结果与缺口见 `TEST-REPORT.md`。
