"""内置 Agent 后端运行时（内部能力，不对外提供工作台页面）。

- ``store.py``：sqlite 表与 CRUD（user_id 严格隔离，库路径跟随 ``api.app_v1.store.db_path``）；
- ``registry.py``：工具注册表、权限中心、内置 server / client / mcp 工具定义；
- ``mcp_client.py``：JSON-RPC 2.0 over HTTP 客户端与内置 demo handler；
- ``engine.py``：多步任务循环、审批 / 客户端回执 / 插话 / 取消 / 恢复；
- ``file_parser.py``：聊天附件解析（txt/md/csv/json/docx/pdf），失败自然降级。

聊天内多步循环由编排器 ``_run_agent_turn`` 驱动，普通单聊与 SSE 流式共用同一条链。
"""

from __future__ import annotations
