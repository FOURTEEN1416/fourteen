"""App BFF（`/api/app/v1`）：只做投影与转发，不改内核语义。

模块划分：
- contracts.py  请求体模型与错误信封（改字段须同步 docs/app/contracts 与 App 端 contracts.ts）
- deps.py       认证、幂等、服务单例
- router.py     聚合所有子路由
- routes_*.py   各域实现（各自 owner 可改）

VERSION 仅为路由模块版本号（随 App 交付版本同步），App 产品版本见 app/app.json（当前 1.8.2 / versionCode 30）。
"""

from __future__ import annotations

API_PREFIX = "/api/app/v1"
VERSION = "1.8.2"
