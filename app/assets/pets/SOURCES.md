# 桌宠精灵素材来源台账（1.9.1）

> 生成日期：2026-12-21 ｜ 处理管线：image_edit（图生图，参考角色底座头像）→ Python PIL 去背景（边缘洪水填充 + 近黑 / 近平色全局抠除）→ 透明边裁剪 → 统一画布 512×640、脚底对齐、主体居中。
> 许可口径：以下精灵仅用于本项目「唯一的你 / 爱语」内部 App 与配套系统桌面悬浮窗，不对外分发、不二次售卖；形象基于项目自有底座角色（`assets/characters/`）生成，未引入第三方受版权保护的角色形象。

## 角色参考图

| 角色键 | 参考素材 | 说明 |
|--------|----------|------|
| shisi（十四） | `assets/characters/shisi/avatar.jpg`、`assets/characters/shisi/portrait.jpg` | 深棕中长发、米白开衫、温柔气质 |
| alan（阿岚） | `assets/characters/alan/avatar.jpg` | 棕短发、银白发夹、墨绿连帽卫衣、活泼 |
| xiaoman（小满） | `assets/characters/xiaoman/avatar.jpg` | 深灰黑长直发、米色针织背心 + 浅蓝衬衫、文静 |
| generic（林挽夏 / 默认） | `assets/characters/generic/avatar.jpg` | 深棕波浪长发、黄色蝴蝶结发带、白衬衫黄领结 |

## 精灵清单（20 张，均为 RGBA 透明 PNG，512×640）

| 素材路径 | 角色 | 状态 | 参考角色图 | 生成工具 | 生成日期 | 许可 / 使用范围 |
|----------|------|------|------------|----------|----------|----------------|
| `assets/pets/shisi/idle.png` | shisi | idle 待机 | avatar.jpg + portrait.jpg | image_edit（Seedream 图生图） | 2026-12-21 | 仅本项目内部使用 |
| `assets/pets/shisi/happy.png` | shisi | happy 开心 | avatar.jpg + portrait.jpg | image_edit（Seedream 图生图） | 2026-12-21 | 仅本项目内部使用 |
| `assets/pets/shisi/sleep.png` | shisi | sleep 睡觉 | avatar.jpg + portrait.jpg | image_edit（Seedream 图生图） | 2026-12-21 | 仅本项目内部使用 |
| `assets/pets/shisi/read.png` | shisi | read 看书 | avatar.jpg + portrait.jpg | image_edit（Seedream 图生图） | 2026-12-21 | 仅本项目内部使用 |
| `assets/pets/shisi/listen.png` | shisi | listen 倾听 | avatar.jpg + portrait.jpg | image_edit（Seedream 图生图） | 2026-12-21 | 仅本项目内部使用 |
| `assets/pets/alan/idle.png` | alan | idle 待机 | avatar.jpg | image_edit（Seedream 图生图） | 2026-12-21 | 仅本项目内部使用 |
| `assets/pets/alan/happy.png` | alan | happy 开心 | avatar.jpg | image_edit（Seedream 图生图） | 2026-12-21 | 仅本项目内部使用 |
| `assets/pets/alan/sleep.png` | alan | sleep 睡觉 | avatar.jpg | image_edit（Seedream 图生图） | 2026-12-21 | 仅本项目内部使用 |
| `assets/pets/alan/read.png` | alan | read 看书 | avatar.jpg | image_edit（Seedream 图生图） | 2026-12-21 | 仅本项目内部使用 |
| `assets/pets/alan/listen.png` | alan | listen 倾听 | avatar.jpg | image_edit（Seedream 图生图） | 2026-12-21 | 仅本项目内部使用 |
| `assets/pets/xiaoman/idle.png` | xiaoman | idle 待机 | avatar.jpg | image_edit（Seedream 图生图） | 2026-12-21 | 仅本项目内部使用 |
| `assets/pets/xiaoman/happy.png` | xiaoman | happy 开心 | avatar.jpg | image_edit（Seedream 图生图） | 2026-12-21 | 仅本项目内部使用 |
| `assets/pets/xiaoman/sleep.png` | xiaoman | sleep 睡觉 | avatar.jpg | image_edit（Seedream 图生图） | 2026-12-21 | 仅本项目内部使用 |
| `assets/pets/xiaoman/read.png` | xiaoman | read 看书 | avatar.jpg | image_edit（Seedream 图生图） | 2026-12-21 | 仅本项目内部使用 |
| `assets/pets/xiaoman/listen.png` | xiaoman | listen 倾听 | avatar.jpg | image_edit（Seedream 图生图） | 2026-12-21 | 仅本项目内部使用 |
| `assets/pets/generic/idle.png` | generic | idle 待机 | avatar.jpg | image_edit（Seedream 图生图） | 2026-12-21 | 仅本项目内部使用 |
| `assets/pets/generic/happy.png` | generic | happy 开心 | avatar.jpg | image_edit（Seedream 图生图） | 2026-12-21 | 仅本项目内部使用 |
| `assets/pets/generic/sleep.png` | generic | sleep 睡觉 | avatar.jpg | image_edit（Seedream 图生图） | 2026-12-21 | 仅本项目内部使用 |
| `assets/pets/generic/read.png` | generic | read 看书 | avatar.jpg | image_edit（Seedream 图生图） | 2026-12-21 | 仅本项目内部使用 |
| `assets/pets/generic/listen.png` | generic | listen 倾听 | avatar.jpg | image_edit（Seedream 图生图） | 2026-12-21 | 仅本项目内部使用 |

## 原生悬浮窗副本

上表每张 PNG 同时复制到 `app/android/app/src/main/res/drawable-nodpi/pet_{角色}_{状态}.png`，文件名仅小写字母数字下划线，供 Android 原生悬浮窗（`AgfPetOverlay`）复用；两份内容一致。

## 备注

- 本轮 4 角色 × 5 状态全部产出，无缺失状态；未使用失败图 / 纯色图充数。
- 角色基础立绘（`assets/characters/` 下的 avatar / portrait / 生活照）保持原样，未删除、未覆盖。
- 去背景由本地管线完成：边缘洪水填充 + 平色阈值抠除，再按主体 alpha 裁剪、统一高度并脚底对齐；精灵自带浅色描边轮廓，未额外加方形底 / 卡片 / 头像框。

## 2.0.0 Live2D-like 分层资产

> 生成脚本：`app/scripts/build_live2d_layers.py`（可重复执行，系统 Python + PIL）。
> 分层口径 / 锚点 / 视差弹簧 / 状态映射：`assets/pets/layers/layer_ir.json`。

- 目录：`assets/pets/layers/<char>/<state>/`，每层 512×640 全画布透明对齐；状态层含
  `back_hair` / `body` / `face` / `eyes_open` / `mouth` / `front_hair` / `ornament`。
- 跨状态 rig 覆盖层：`<char>/eyes_closed.png`（闭眼：肤色填眼椭圆 + 下弯睫毛弧线）、
  `<char>/mouth_open.png`（开口型）。
- 共享伪光照：`layers/_lighting/`（`ao.png` 软阴影 / `highlight.png` 顶部高光 / `hair_flow.png` 发丝流向），低透明度整帧叠加，非 3D 模型。
- 分层原则：保留原图像素不重绘，每个非透明像素恰好归入一层，按 z-order 重组与原图外观一致。
- Android 预渲染帧：`app/android/.../drawable-nodpi/pet_<char>_<state>.png`（base）与
  `pet_<char>_<state>_blink.png`（闭眼帧，仅 idle / happy）；repo `app/android` 与构建目录 `C:\agfb\app\android` 双写。
- 眨眼状态映射：idle / happy 可眨眼；sleep / read / listen 不叠闭眼层（锚点未对齐，避免错位）。
