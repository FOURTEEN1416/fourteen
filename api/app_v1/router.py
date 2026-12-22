"""`/api/app/v1` 聚合器（冻结）。

app_factory 只调用一次 `install_app_v1(app)`；本文件负责：
1. 挂载所有子路由；
2. 注册 AppError → 统一信封（含 retryable / retry_after_sec）；
3. 注册 401/403/404 的「产品语义」翻译（App 永远看不到「无权限」）。
"""

from __future__ import annotations

import logging

from fastapi import FastAPI, Request
from fastapi.exception_handlers import request_validation_exception_handler
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse

from api.app_v1 import API_PREFIX
from api.app_v1.contracts import (
    ERR_INPUT,
    AppError,
)

logger = logging.getLogger("api.app_v1.router")


def _sub_routers() -> list[tuple[str, object]]:
    """按域聚合。顺序即路由优先级；`/chat` 必须在 `/characters` 之后，避免前缀吞并。"""
    from api.app_v1 import (
        routes_account_v18,
        routes_agent_v2,
        routes_calls,
        routes_characters,
        routes_chat,
        routes_chat_manage_v18,
        routes_device,
        routes_diag_v18,
        routes_groups,
        routes_identity,
        routes_insight_v18,
        routes_integration,
        routes_knowledge,
        routes_market,
        routes_me,
        routes_media,
        routes_memories,
        routes_modules,
        routes_moments,
        routes_notice_v18,
        routes_plugin_kernel,
        routes_plugins,
        routes_portal,
        routes_presence,
        routes_relationship,
        routes_search_v18,
        routes_settings,
        routes_storyline_bff,
        routes_sync_v18,
        routes_voice,
        routes_world,
    )

    return [
        ("identity", routes_identity.router),
        ("account_v18", routes_account_v18.router),
        ("sync_v18", routes_sync_v18.router),
        ("characters", routes_characters.router),
        ("chat", routes_chat.router),
        ("chat_manage_v18", routes_chat_manage_v18.router),
        ("search_v18", routes_search_v18.router),
        ("media", routes_media.router),
        ("groups", routes_groups.router),
        ("world", routes_world.router),
        ("storyline_bff", routes_storyline_bff.router),
        ("voice", routes_voice.router),
        ("calls", routes_calls.router),
        ("presence", routes_presence.router),
        ("modules", routes_modules.router),
        ("relationship", routes_relationship.router),
        ("memories", routes_memories.router),
        ("knowledge", routes_knowledge.router),
        ("settings", routes_settings.router),
        ("notice_v18", routes_notice_v18.router),
        ("insight_v18", routes_insight_v18.router),
        ("diag_v18", routes_diag_v18.router),
        ("moments", routes_moments.router),
        ("me", routes_me.router),
        ("portal", routes_portal.router),
        ("agent_v2", routes_agent_v2.router),
        ("device", routes_device.router),
        ("plugins", routes_plugins.router),
        ("plugin_kernel", routes_plugin_kernel.router),
        ("market", routes_market.router),
        ("integration", routes_integration.router),
    ]


def install_app_v1(app: FastAPI) -> None:
    for name, router in _sub_routers():
        app.include_router(router, prefix=API_PREFIX)
        logger.info("App BFF 已挂载 /%s", name)

    # 跨端 ticket 兑换/回写的根路径入口（指南 §9.3：/api/integration/*）
    from api.app_v1 import routes_integration as _integration_routes

    root_router = getattr(_integration_routes, "root_router", None)
    if root_router is not None:
        app.include_router(root_router, prefix="/api")
        logger.info("Integration 根路径入口已挂载 /api/integration/*")

    @app.exception_handler(AppError)
    async def _app_error_handler(request: Request, exc: AppError) -> JSONResponse:
        if exc.status_code >= 500:
            logger.warning("App BFF %s %s → %s", request.method, request.url.path, exc.code)
        headers = {}
        if exc.retry_after_sec:
            headers["Retry-After"] = str(exc.retry_after_sec)
        return JSONResponse(status_code=exc.status_code, content=exc.envelope(), headers=headers)

    @app.exception_handler(RequestValidationError)
    async def _validation_error_handler(
        request: Request, exc: RequestValidationError
    ) -> JSONResponse:
        """BFF 的 422 也要是 App 信封；非 BFF 路由保持 FastAPI 默认格式。"""
        if not request.url.path.startswith(API_PREFIX):
            return await request_validation_exception_handler(request, exc)

        first = (exc.errors() or [{}])[0]
        location = ".".join(str(part) for part in first.get("loc", ()) if part != "body")
        message = str(first.get("msg") or "请求参数不对")
        detail = f"{location}：{message}" if location else message
        app_exc = AppError(ERR_INPUT, detail)
        return JSONResponse(status_code=app_exc.status_code, content=app_exc.envelope())

    # 不注册全局 404/401 处理器：既有非 BFF 路由的错误信封口径由 app_factory 负责，
    # 这里只保证自己的路由永远 raise AppError（见 deps.app_error）。

