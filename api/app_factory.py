"""
REST API 应用工厂

仅负责创建 FastAPI 实例、配置中间件、挂载子路由。
业务路由按域拆分挂载。当前口径（2026-12-11 淘汰批）：生产 openapi 实测
**165 条唯一路径 / 200 个操作**；旧 `wechat_routes` 与 7 个 shisi 旧路由文件已删除。
主路由块挂载 misc/chat/personality/training/tools/safety/clone/topic/
announcement/announcement_admin 等固定域 router（agent-plane 条件挂载）。
详细端点分布见 `docs/CODEMAPS/BACKEND.md`。

改路由后请同步本节与 `docs/CODEMAPS/BACKEND.md`。
"""

from __future__ import annotations

import logging
import os
import threading
import time
from typing import Any, cast

from fastapi import FastAPI, HTTPException, Request, Security
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles

from api.auth import configure_auth, verify_api_key_dep
from api.auth_jwt import verify_token
from api.deps import deps
from api.health_routes import health_router
from api.routers.announcement_routes import admin_router as announcement_admin_router
from api.routers.announcement_routes import router as announcement_router
from api.routers.chat_routes import router as chat_router
from api.routers.clone_routes import router as clone_router
from api.routers.misc_routes import router as misc_router
from api.routers.personality_routes import router as personality_router
from api.routers.safety_routes import router as safety_router
from api.routers.tools_routes import router as tools_router
from api.routers.topic_routes import router as topic_state_router
from api.routers.training_routes import router as training_router
from api.runtime_config import (
    UNSAFE_API_KEYS,
    is_explicit_dev,
    is_production,
    resolve_api_key_enabled,
)
from observability.logging_setup import _user_id
from utils.project_paths import project_path
from utils.time_caliber import ensure_time_caliber_migrated

logger = logging.getLogger("app_factory")

# 进程级一次：create_api_app 可能被多次调用（测试/热重载），ASR 预热线程只起一次
_asr_prewarm_lock = threading.Lock()
_asr_prewarm_done = [False]

# ── 速率限制（slowapi 可选） ────────────────────────────

try:
    from slowapi.errors import RateLimitExceeded

    HAS_SLOWAPI = True
except ImportError:
    HAS_SLOWAPI = False

# ── 常量 ──────────────────────────────────────────────

MAX_REQUEST_SIZE = 10 * 1024 * 1024  # 10MB


class UserContextMiddleware:
    """从 Authorization header 提取当前用户 ID，写入日志上下文变量。

    让后续 ring_buffer / 安全日志能够按用户维度隔离，非管理员只能查看本账号信息。
    """

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope.get("type") == "http":
            headers = dict(scope.get("headers", []))
            auth_header = headers.get(b"authorization", b"").decode("latin-1")
            user_id = None
            if auth_header.startswith("Bearer "):
                token = auth_header[7:]
                try:
                    payload = verify_token(token)
                    user_id = int(payload.get("sub")) if payload.get("sub") else None
                except Exception:
                    user_id = None
            token_ctx = _user_id.set(user_id)
            try:
                await self.app(scope, receive, send)
            finally:
                _user_id.reset(token_ctx)
        else:
            await self.app(scope, receive, send)


# ── 应用工厂 ──────────────────────────────────────────


def create_api_app(
    orchestrator=None,
    health_checker=None,
    config_manager=None,
    session_manager=None,
    user_manager=None,
    lifespan=None,
) -> FastAPI:
    # ── 时间口径版本闸（M10 修复，2026-11-22）：唯一收口在应用工厂 ──
    # uvicorn api.run_api:app 与 python main.py（控制台/微信模式）最终都经
    # create_api_app 创建应用，闸在这里触发才能同时覆盖两个入口（旧实现只挂在
    # run_api 模块导入时，main.py 直启完全不经过）。只读、幂等、不写库：
    # 生产未迁移 fail-closed 拒启；开发/测试 CRITICAL 告警后放行。
    ensure_time_caliber_migrated()

    _is_prod = is_production()

    # ── Sentry 错误监控（生产环境自动启用） ──
    if _is_prod:
        try:
            from observability.sentry import init_sentry
            init_sentry()
        except Exception:
            pass  # Sentry 不可用不影响启动

    # ── FastAPI 实例 ──
    app = FastAPI(title="唯一的你 API", version="3.1.0", debug=not _is_prod, lifespan=lifespan)

    # ═══════════════════════════════════════════════════
    # 中间件
    # ═══════════════════════════════════════════════════

    # ── CORS ──
    cors_origins_env = os.environ.get("API_CORS_ORIGINS", "http://localhost:5173")
    cors_origins = [o.strip() for o in cors_origins_env.split(",") if o.strip()]
    if _is_prod and (cors_origins == ["*"] or cors_origins == ["http://localhost:5173"]):
        logger.warning("Production environment detected with default CORS - set API_CORS_ORIGINS to restrict origins")
    app.add_middleware(
        CORSMiddleware,
        allow_origins=cors_origins,
        allow_credentials=True,
        allow_methods=["GET", "POST", "PUT", "DELETE", "OPTIONS"],
        allow_headers=["Content-Type", "Authorization", "X-API-Key"],
    )

    # ── 用户上下文中间件（用于日志/安全日志按用户隔离） ──
    app.add_middleware(UserContextMiddleware)

    # ── 安全响应头 ──
    @app.middleware("http")
    async def security_headers(request: Request, call_next):
        response = await call_next(request)
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["X-Frame-Options"] = "DENY"
        response.headers["X-XSS-Protection"] = "1; mode=block"
        response.headers["Referrer-Policy"] = "strict-origin-when-cross-origin"
        response.headers["Content-Security-Policy"] = "default-src 'self'"
        if _is_prod:
            response.headers["Strict-Transport-Security"] = "max-age=31536000; includeSubDomains"
        return response

    # ── 请求体大小限制 ──
    @app.middleware("http")
    async def request_size_limiter(request: Request, call_next):
        content_length = request.headers.get("content-length")
        if content_length:
            try:
                size = int(content_length)
                if size > MAX_REQUEST_SIZE:
                    return JSONResponse(
                        status_code=413,
                        content={"detail": f"Request body too large (max {MAX_REQUEST_SIZE // 1024 // 1024}MB)", "error_code": "REQUEST_TOO_LARGE"},
                    )
            except ValueError:
                pass
        return await call_next(request)

    # ── 速率限制 ──
    _rate_limit_enabled = os.environ.get(
        "RATE_LIMIT_ENABLED", "true" if _is_prod else "false"
    ).lower() == "true"
    _rate_limit_per_minute = int(os.environ.get("RATE_LIMIT_PER_MINUTE", "60"))

    # SlowAPI 的 SlowAPIMiddleware 与 FastAPI 0.139+ 的 _IncludedRouter 不兼容，
    # 因此无论 slowapi 是否安装，都使用自定义回退限流器作为实际执行机制。
    # slowapi 的异常处理器仍注册，以支持 per-route @limiter.limit() 装饰器。
    if HAS_SLOWAPI:
        async def _rate_limit_exceeded_handler(
            request: Request, exc: RateLimitExceeded
        ) -> JSONResponse:
            return JSONResponse(
                status_code=429,
                content={
                    "detail": f"Rate limit exceeded: {exc.detail}",
                    "error_code": "RATE_LIMIT",
                },
            )

        app.add_exception_handler(
            RateLimitExceeded,
            cast(Any, _rate_limit_exceeded_handler),
        )

    if _rate_limit_enabled:
        _setup_fallback_rate_limiter(app, max_requests=_rate_limit_per_minute)

    # ═══════════════════════════════════════════════════
    # 异常处理器
    # ═══════════════════════════════════════════════════

    @app.exception_handler(HTTPException)
    async def _http_exception_handler(request: Request, exc: HTTPException):
        status_code_map = {
            401: "AUTH_ERROR", 429: "RATE_LIMIT", 503: "FEATURE_UNAVAILABLE",
            404: "FEATURE_UNAVAILABLE", 504: "LLM_TIMEOUT", 502: "NETWORK_ERROR",
        }
        error_code = (exc.headers or {}).get("X-Error-Code") or status_code_map.get(exc.status_code, "UNKNOWN")
        detail = exc.detail if isinstance(exc.detail, str) else str(exc.detail)
        return JSONResponse(status_code=exc.status_code, content={"detail": detail, "error_code": error_code})

    @app.exception_handler(Exception)
    async def _global_exception_handler(request: Request, exc: Exception):
        logger.exception("Unhandled exception on %s %s", request.method, request.url.path)
        if isinstance(exc, ValueError):
            return JSONResponse(status_code=400, content={"detail": str(exc), "error_code": "VALIDATION_ERROR"})
        return JSONResponse(status_code=500, content={"detail": "Internal server error", "error_code": "INTERNAL_ERROR"})

    # ═══════════════════════════════════════════════════
    # 认证
    # ═══════════════════════════════════════════════════

    # 口径唯一真源（审查：此前三处各写一份，app_factory 与 main 曾分叉）
    _api_key_enabled = resolve_api_key_enabled()
    _api_key = os.environ.get("API_KEY", "").strip()
    _explicit_dev = is_explicit_dev()
    if _api_key_enabled and _api_key in UNSAFE_API_KEYS:
        if _explicit_dev:
            logger.warning(
                "API_KEY 为公开占位符/弱默认（仅显式 dev 允许）。生产请替换为强随机密钥。"
            )
        else:
            # 审查 F-high-1：公开仓 .env.example 占位符不得在非 dev 启用认证时静默生效
            raise RuntimeError(
                "API auth is enabled but API_KEY is missing or is a public placeholder/weak default "
                "(e.g. CHANGE_ME_TO_STRONG_RANDOM_KEY_32_CHARS_MIN). "
                f"production={_is_prod} explicit_dev={_explicit_dev}. "
                "Set a strong random API_KEY (openssl rand -base64 32) "
                "or run with AI_GF_ENV=dev for local development."
            )
    if _is_prod and not os.environ.get("API_KEY"):
        logger.warning("Production environment detected without API_KEY set - authentication is enabled but no key configured")
    configure_auth(enabled=_api_key_enabled, api_key=_api_key)

    # 开关一致性校验（B-2，2026-11-11）：与 orchestrator/_init_mixin.initialize
    # 共用同一个实现（utils.speaker_switches，幂等、纯读环境变量），禁止第二份
    # 判定。--no-api 入口由 initialize 覆盖，这里只管 API 入口；校验异常
    # fail-open —— 开关一致性是运维可观测项，不能成为启动硬门。
    try:
        from utils.speaker_switches import validate_speaker_switches

        logger.info("启动开关校验: %s", validate_speaker_switches())
    except Exception as exc:  # noqa: BLE001 —— 配置校验不得阻塞启动
        logger.warning("启动开关校验失败（忽略）: %s", exc)

    # ═══════════════════════════════════════════════════
    # 注入依赖
    # ═══════════════════════════════════════════════════

    deps.set_deps(
        orch=orchestrator,
        health=health_checker,
        config=config_manager,
        sessions=session_manager,
        gf=user_manager,
    )
    deps.shisi_reg = None
    deps.route_mounts = {}

    # ═══════════════════════════════════════════════════
    # 挂载健康检查路由（无需认证，优先于其他路由注册）
    # ═══════════════════════════════════════════════════

    app.include_router(health_router)       # 2 端点: /api/health + /api/ready（无认证）
    logger.info("健康检查路由已挂载 (/api/health, /api/ready)")

    # ── 角色素材静态目录（P1-4）：只挂文件，StaticFiles 默认不开目录列表 ──
    _characters_dir = project_path("app", "assets", "characters")
    if _characters_dir.is_dir():
        app.mount(
            "/static/characters",
            StaticFiles(directory=str(_characters_dir)),
            name="characters-assets",
        )
        logger.info("角色素材静态目录已挂载 (/static/characters)")

    # ── 表情包静态目录（契约 §2）：App 本地图失败回落该 url ──
    _stickers_dir = project_path("app", "assets", "stickers")
    if _stickers_dir.is_dir():
        app.mount(
            "/static/stickers",
            StaticFiles(directory=str(_stickers_dir)),
            name="stickers-assets",
        )
        logger.info("表情包静态目录已挂载 (/static/stickers)")

    # ═══════════════════════════════════════════════════
    # 挂载主路由（按域拆分的多个 router；端点计数口径见文件头）
    # ═══════════════════════════════════════════════════

    app.include_router(misc_router)         # health/stats/memory/logs/config/channels/routes
    app.include_router(chat_router)         # chat/session + wechat channels
    app.include_router(personality_router)  # emotion/persona/psych
    app.include_router(training_router)     # training/* + proactive/*（含手动控制）
    app.include_router(tools_router)        # tools/* + plugins/*
    app.include_router(safety_router)       # safety/rag/voice/files/cache
    app.include_router(clone_router)        # clone/*
    app.include_router(topic_state_router)  # topic-state/config + 快照
    app.include_router(announcement_router)  # V2-5 公告: active 读面 + 已读标记（2 端点）
    app.include_router(announcement_admin_router)  # V2-5 公告 admin CRUD（4 端点）
    try:
        from api.routers.agent_plane_routes import router as agent_plane_router

        app.include_router(agent_plane_router)
        logger.info("Agent Plane 路由已挂载 (/api/agent-plane/*)")
    except Exception as e:  # noqa: BLE001
        logger.warning("Agent Plane 路由挂载失败: %s", e)
    logger.info("主路由已挂载（11 个固定域 router + 条件 agent-plane）")

    # ── 用户认证 API ──
    # 2026-08-31：去 try 静默吞——认证路由消失=登录全挂，必须 fail-fast 而非降级
    # （CI 曾因此炸 test_consent_route_is_mounted：静默少挂路由，测试才暴露）
    from api.routers.auth_routes import router as auth_router  # noqa: E402

    app.include_router(auth_router)
    logger.info("用户认证API已挂载 (/api/auth)")

    # ── App BFF（Expo 客户端唯一读写面）──
    try:
        from api.app_v1.router import install_app_v1

        install_app_v1(app)
        deps.route_mounts["app_v1"] = True
        logger.info("App BFF 已挂载 (/api/app/v1)")
    except Exception:
        deps.route_mounts["app_v1"] = False
        logger.exception("App BFF 挂载失败 —— App 客户端将完全不可用")

    # ── 插件内核（Cordis 风格万物皆插件；懒装配，单插件失败不阻塞启动）──
    try:
        from plugin_kernel.bootstrap import bootstrap as pk_bootstrap

        pk_bootstrap()
        deps.route_mounts["plugin_kernel"] = True
        logger.info("插件内核已挂载")
    except Exception:
        deps.route_mounts["plugin_kernel"] = False
        logger.exception("插件内核挂载失败")

    # ASR 启动预热：后台把常驻 worker / in-process 单例模型先加载好，
    # 首通电话的 ASR 不再承担 30s+ 模型加载；失败只记日志，不阻塞端口就绪。
    # FastAPI 0.136 的 lifespan 模式不跑 on_startup 事件，这里直接起守护线程（进程内只跑一次）。
    def _prewarm_asr() -> None:
        try:
            from api.app_v1.routes_chat import _asr_config
            from multimodal.multimodal_processor import warm_asr

            cfg = _asr_config()
            if str(cfg.get("engine") or "").lower() != "local" or not cfg.get("enabled"):
                return
            ok = warm_asr(cfg)
            logger.info(
                "ASR 预热完成 ok=%s subprocess=%s",
                ok,
                os.environ.get("AGF_ASR_SUBPROCESS", "0"),
            )
        except Exception as exc:  # noqa: BLE001
            logger.warning("ASR 预热失败（不影响启动）: %s", exc)

    with _asr_prewarm_lock:
        if not _asr_prewarm_done[0]:
            _asr_prewarm_done[0] = True
            threading.Thread(target=_prewarm_asr, name="asr-prewarm", daemon=True).start()


    # ═══════════════════════════════════════════════════
    # shisi（十四）模块挂载
    # ═══════════════════════════════════════════════════

    shisi_reg = None
    try:
        from shisi.api.registry import setup_shisi
        # 从 orchestrator 获取 memory_service，复用其 favorite/forward 管理器
        _mem_service = None
        if orchestrator is not None:
            _mem_service = getattr(orchestrator, "components", {}).get("memory") if hasattr(orchestrator, "components") else getattr(orchestrator, "_memory", None)
        shisi_reg = setup_shisi(app, run_migrate=True, memory_service=_mem_service)
        if orchestrator is not None and hasattr(orchestrator, "components"):
            orchestrator.components["character_manager"] = shisi_reg.character_manager
        deps.shisi_reg = shisi_reg
        logger.info("十四模块已挂载到REST API")

        # 2026-09-18 裁决：纳入认证。本端点暴露内部模块的初始化状态（架构侦察
        # 信息），属控制面而非探活面——探活职责由无认证的 /api/health 承担（含
        # version/environment，且有测试契约保护）。前端与测试对本端点零消费。
        @app.get("/api/shisi/status", dependencies=[Security(verify_api_key_dep)])
        async def shisi_status():
            modules = {}
            for attr in (
                "character_manager", "affinity_enhancer", "affinity_mapper", "stage_engine",
                "favorite_manager", "forward_manager", "vital_engine",
            ):
                modules[attr] = getattr(shisi_reg, attr, None) is not None
            return {"available": True, "modules": modules}
    except Exception:
        logger.exception("十四模块挂载失败")

        # 失败分支同样纳入认证（理由同上，保持两条注册路径口径一致）
        @app.get("/api/shisi/status", dependencies=[Security(verify_api_key_dep)])
        async def shisi_status():
            return {"available": False, "error": "module_load_failed"}

    # ═══════════════════════════════════════════════════
    # 其他子路由挂载
    # ═══════════════════════════════════════════════════

    # ── 微信二维码 API（admin 兼容）──
    try:
        from api.qrcode_store import router as qrcode_router
        app.include_router(qrcode_router)
    except Exception as e:
        logger.warning("二维码API挂载失败: %s", e)

    # ── 每人独立微信通道 API（2026-09-19）──
    try:
        from api.routers.wechat_channel_routes import (
            admin_router as wechat_admin_router,
        )
        from api.routers.wechat_channel_routes import (
            router as wechat_channel_router,
        )
        app.include_router(wechat_channel_router)
        app.include_router(wechat_admin_router)
        deps.route_mounts["wechat_channel"] = True
        logger.info("每人独立微信通道 API已挂载")
    except Exception as e:
        deps.route_mounts["wechat_channel"] = False
        logger.warning("微信通道API挂载失败: %s", e)

    def _mount_required_router(name: str, router) -> None:
        """挂载控制端关键路由，并记录到 readiness 能力矩阵。"""
        app.include_router(router)
        deps.route_mounts[name] = True
        logger.info("%s API已挂载", name)

    # ── 统一角色管理 API ──
    try:
        from api.routers.character_routes import router as character_router
        _mount_required_router("characters", character_router)
    except Exception as e:
        deps.route_mounts["characters"] = False
        logger.warning("统一角色管理API挂载失败: %s", e)

    # ── 角色模板面（W12 阶段1：无主卡只读暴露 + 服务端克隆）──
    try:
        from api.routers.character_template_routes import router as character_template_router
        _mount_required_router("character_templates", character_template_router)
    except Exception as e:
        deps.route_mounts["character_templates"] = False
        logger.warning("角色模板面API挂载失败: %s", e)

    # ── 「我 × 这个角色」设置（2026-11-07 P1：用户自管，无管理员代设）──
    try:
        from api.routers.character_settings_routes import router as character_settings_router
        _mount_required_router("character_settings", character_settings_router)
    except Exception as e:
        deps.route_mounts["character_settings"] = False
        logger.warning("角色级设置API挂载失败: %s", e)

    # ── 角色音色绑定 API ──
    try:
        from api.routers.voice_routes import router as voice_router
        _mount_required_router("character_voice", voice_router)
    except Exception as e:
        deps.route_mounts["character_voice"] = False
        logger.warning("角色音色绑定API挂载失败: %s", e)

    # ── MiMo TTS API ──
    try:
        from api.routers.mimo_voice_routes import router as mimo_voice_router
        app.include_router(mimo_voice_router)
        logger.info("MiMo TTS API已挂载")
    except Exception as e:
        logger.warning("MiMo TTS API挂载失败: %s", e)

    # ── 统一记忆 API（桥接 shisi FavoriteManager/ForwardManager） ──
    try:
        from api.routers.memory_routes import router as memory_bridge_router
        _mount_required_router("character_memory", memory_bridge_router)
    except Exception as e:
        deps.route_mounts["character_memory"] = False
        logger.warning("统一记忆API挂载失败: %s", e)

    # ── 统一角色卡 API（桥接 shisi CharacterManager） ──
    try:
        from api.routers.persona_card_routes import router as persona_card_router
        _mount_required_router("persona_card", persona_card_router)
    except Exception as e:
        deps.route_mounts["persona_card"] = False
        logger.warning("统一角色卡API挂载失败: %s", e)

    # ── 剧情线 API ──
    try:
        from api.routers.storyline_routes import router as storyline_router
        _mount_required_router("storyline", storyline_router)

        from api.routers.knowledge_routes import router as knowledge_router
        _mount_required_router("knowledge", knowledge_router)
    except Exception as e:
        deps.route_mounts.setdefault("storyline", False)
        deps.route_mounts.setdefault("knowledge", False)
        logger.warning("剧情线API挂载失败: %s", e)

    # ── 情绪参数编辑 API ──
    try:
        from api.routers.emotion_routes import router as emotion_params_router
        _mount_required_router("emotion_params", emotion_params_router)
    except Exception as e:
        deps.route_mounts["emotion_params"] = False
        logger.warning("情绪参数编辑API挂载失败: %s", e)

    # ── 管理员用户管理 API ──
    try:
        from api.routers.admin_routes import router as admin_router
        app.include_router(admin_router)
        logger.info("管理员用户管理API已挂载")
    except Exception as e:
        logger.warning("管理员用户管理API挂载失败: %s", e)

    # ── 邀请码 API（注册 + 管理） ──
    try:
        from api.routers.invite_routes import router as invite_router
        app.include_router(invite_router)
        logger.info("邀请码API已挂载 (/api/auth/register-invite + /api/admin/invites)")
    except Exception as e:
        logger.warning("邀请码API挂载失败: %s", e)

    # ── LLM 供应商管理 API（含申请教程） ──
    try:
        from api.routers.llm_providers_routes import router as llm_providers_router
        app.include_router(llm_providers_router)
        logger.info("LLM供应商管理API已挂载 (/api/llm-providers)")
    except Exception as e:
        logger.warning("LLM供应商管理API挂载失败: %s", e)

    return app


# ── 回退速率限制器（无 slowapi 时使用） ────────────────


def _setup_fallback_rate_limiter(app: FastAPI, max_requests: int = 60) -> None:
    from collections import defaultdict

    _rate_limit_store: dict[str, list[float]] = defaultdict(list)
    # 每个 key 的最近一次请求时间。用于把清理从 O(键数 × 窗口内记录数) 降到 O(键数)：
    # 旧实现每次清理都要遍历并重建所有 key 的时间戳列表，而清理持有 _rate_limit_lock，
    # 该锁在**每个请求**的中间件里都会被获取 —— 高基数（扫描/爬虫）下会形成一次
    # 全站请求停顿。改为按 last_seen 直接判定空闲 key，不再重建列表。
    _rate_limit_last_seen: dict[str, float] = {}
    _rate_limit_lock = threading.Lock()
    _rate_limit_last_cleanup: list[float] = [time.time()]
    _max_requests = max_requests
    # 硬上限：清理间隔内 key 数超过此值时立即触发一次清理，防止内存被高基数 key 撑爆
    _max_keys = 50_000

    def _cleanup_expired_records(now: float, window_seconds: int):
        idle_keys = [
            key for key, seen in _rate_limit_last_seen.items()
            if now - seen >= window_seconds
        ]
        for key in idle_keys:
            _rate_limit_last_seen.pop(key, None)
            _rate_limit_store.pop(key, None)

    def _client_key(request: Request) -> str:
        """限流键里的客户端标识：本机反代（nginx）后取 X-Real-IP，避免全站共用一个桶。"""
        peer = request.client.host if request.client else "unknown"
        if peer in ("127.0.0.1", "::1", "localhost"):
            real = (request.headers.get("x-real-ip") or "").strip()
            if real:
                return real
            forwarded = (request.headers.get("x-forwarded-for") or "").split(",")[0].strip()
            if forwarded:
                return forwarded
        return peer

    def _simple_rate_limit(request: Request, window_seconds: int = 60) -> bool:
        client_ip = _client_key(request)
        key = f"{client_ip}:{request.url.path}"
        now = time.time()

        with _rate_limit_lock:
            if (now - _rate_limit_last_cleanup[0] > 300
                    or len(_rate_limit_last_seen) > _max_keys):
                _cleanup_expired_records(now, window_seconds)
                _rate_limit_last_cleanup[0] = now

            _rate_limit_last_seen[key] = now
            _rate_limit_store[key] = [t for t in _rate_limit_store[key] if now - t < window_seconds]

            if len(_rate_limit_store[key]) >= _max_requests:
                return False
            _rate_limit_store[key].append(now)
            return True

    @app.middleware("http")
    async def fallback_rate_limiter(request: Request, call_next):
        if not _simple_rate_limit(request):
            return JSONResponse(
                status_code=429,
                content={"detail": "操作太频繁，请稍后再试", "error_code": "RATE_LIMIT"},
            )
        return await call_next(request)
