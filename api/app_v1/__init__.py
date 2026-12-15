"""App BFF（`/api/app/v1`）：只做投影与转发，不改内核语义。

模块划分：
- contracts.py  请求体模型与错误信封（冻结）
- deps.py       认证、幂等、服务单例（冻结）
- router.py     聚合所有子路由（冻结）
- routes_*.py   各域实现（各自 owner 可改）
"""

from __future__ import annotations

API_PREFIX = "/api/app/v1"
VERSION = "1.0.0"
