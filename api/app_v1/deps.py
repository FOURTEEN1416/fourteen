"""App BFF 共享依赖（冻结）。

路由只从这里取认证、错误、服务单例，禁止各自 import 内核内部符号，
这样内核换实现时只改这一处。
"""

from __future__ import annotations

import logging
import time
import uuid
from collections.abc import Callable
from pathlib import Path
from typing import Any, TypeVar

from fastapi import Depends, HTTPException, Request
from sqlalchemy.ext.asyncio import AsyncSession

from api.app_v1 import store
from api.app_v1.contracts import (
    ERR_AUTH,
    ERR_CHARACTER,
    ERR_CONSENT,
    ERR_OFFLINE,
    AppError,
)
from api.auth_jwt import resolve_principal_from_request
from api.database import User, get_db

logger = logging.getLogger("api.app_v1.deps")

T = TypeVar("T")

# ── 角色卡 / 可见列表缓存（v190 性能优化）──────────────────────────────────
# 运行期角色卡基本不变：卡按「文件 mtime+size」失效，未变直接复用解析结果；
# 可见列表按 owner 隔离，TTL 10s。缓存对象按只读口径使用，调用方不得改写。
_CARD_CACHE: dict[str, tuple[int, int, Any]] = {}
_VISIBLE_CACHE: dict[str, tuple[float, list[str]]] = {}
_VISIBLE_TTL_SEC = 10.0


def app_error(code: str, detail: str = "", **kwargs: Any) -> AppError:
    return AppError(code, detail, **kwargs)


async def auth_user(request: Request, db: AsyncSession = Depends(get_db)) -> User:
    """BFF 的认证入口：把内核 401 翻译成 `APP_AUTH_REQUIRED` 信封。

    内核 `get_current_user` 抛的是 FastAPI HTTPException，会被 app_factory 统一映射成
    `AUTH_ERROR`；App 契约要的是 `APP_AUTH_REQUIRED`，所以这里自己解析令牌并就地翻译。
    未登录、令牌过期、令牌被吊销三种情况对外文案完全一致，不泄露账号是否存在。
    """
    try:
        principal = await resolve_principal_from_request(request, db)
    except HTTPException:
        raise app_error(ERR_AUTH) from None
    if principal is None:
        raise app_error(ERR_AUTH)
    request.state.auth_principal = principal
    return principal.user


def current_user(user: User = Depends(auth_user)) -> User:
    """所有 `/api/app/v1/*` 的认证入口（consent 由 bootstrap 自己报，不在这里拦）。"""
    return user


def uid(user: User = Depends(current_user)) -> int:
    return int(user.id)


async def require_consent(
    user: User = Depends(current_user),
    db: AsyncSession = Depends(get_db),
) -> User:
    """会写数据的路由用它：未同意协议时返回 403 信封，App 弹协议页。

    真值来源是 `api.consent.has_consented`（DB 里的协议记录），不是 User 上的属性。
    协议模块自身不可用时放行：协议表坏掉不该让聊天整体瘫掉。
    """
    try:
        from api.consent import has_consented
    except Exception:  # noqa: BLE001 —— 协议模块不可用时不阻塞核心聊天
        return user
    try:
        ok = await has_consented(db, int(user.id))
    except Exception:  # noqa: BLE001 —— 读协议表失败按放行处理，避免误伤登录用户
        logger.warning("协议状态读取失败，写路径按放行处理: user=%s", user.id)
        return user
    if not ok:
        raise app_error(ERR_CONSENT, retryable=False)
    return user


def idem_scope(kind: str, ident: str) -> str:
    return f"{kind}:{ident}"


def idem_lookup(user_id: int, scope: str, client_msg_id: str) -> dict | None:
    return store.idem_get(user_id, scope, client_msg_id)


def idem_store(user_id: int, scope: str, client_msg_id: str, result: dict) -> None:
    store.idem_put(user_id, scope, client_msg_id, result)


# ── 服务单例（懒加载，失败即 503 APP_OFFLINE，不静默降级）──────────

_SERVICES: dict[str, Any] = {}


def _load(name: str, factory: Callable[[], T]) -> T:
    if name not in _SERVICES:
        try:
            _SERVICES[name] = factory()
        except Exception as exc:  # noqa: BLE001
            logger.exception("App BFF 服务加载失败: %s", name)
            raise app_error(ERR_OFFLINE, "她这边暂时连不上", retryable=True, retry_after_sec=5) from exc
    return _SERVICES[name]


def world_service() -> Any:
    def _f() -> Any:
        from world import service as ws

        return ws

    return _load("world", _f)


def group_service() -> Any:
    def _f() -> Any:
        from group_runtime import service as gs

        return gs

    return _load("group", _f)


def orchestrator() -> Any:
    from api.deps import deps

    orch = deps.orch
    if orch is None:
        raise app_error(ERR_OFFLINE, "她还没醒", retryable=True, retry_after_sec=5)
    return orch


def llm_of(orch: Any) -> Any:
    llm = orch.components.get("llm") if hasattr(orch, "components") else None
    if llm is None:
        raise app_error(ERR_OFFLINE, "模型还没接上", retryable=True, retry_after_sec=5)
    return llm


def get_tts_manager_soft() -> Any:
    """TTS 管理器可能未装配（未配 MiMo 凭证）：返回 None 由调用方决定降级语义。"""
    try:
        from api.deps import get_tts_manager

        return get_tts_manager()
    except Exception:  # noqa: BLE001
        logger.debug("TTS 管理器不可用")
        return None


def character_card(character_id: str) -> dict[str, Any]:
    from utils.character_resolver import is_builtin

    if is_builtin(character_id):
        from api.routers.character_routes import _builtin_default_card

        cached = _CARD_CACHE.get(character_id)
        if cached and cached[2] is not None:
            return cached[2]
        builtin = _builtin_default_card()
        _CARD_CACHE[character_id] = (0, 0, builtin)
        return builtin
    from api.routers.character_routes import _load_character

    cached = _CARD_CACHE.get(character_id)
    stat_key: tuple[int, int] | None = None
    try:
        from api.routers.character_routes import _character_path

        path: Path = _character_path(character_id)
        if path.exists():
            st = path.stat()
            stat_key = (st.st_mtime_ns, st.st_size)
            if cached and stat_key and cached[0] == stat_key[0] and cached[1] == stat_key[1]:
                return cached[2]
    except Exception:  # noqa: BLE001 —— 路径解析失败回落兜底加载
        stat_key = None
    data = _load_character(character_id)
    if data is None:
        raise app_error(ERR_CHARACTER, retryable=False)
    if stat_key is not None:
        _CARD_CACHE[character_id] = (stat_key[0], stat_key[1], data)
    return data


def _principal_of(user: User) -> Any:
    try:
        from api.auth_jwt import AuthPrincipal

        return AuthPrincipal(
            user_id=int(user.id),
            role=str(user.role),
            token_version=int(getattr(user, "token_version", 0) or 0),
            user=user,
        )
    except Exception:  # noqa: BLE001
        return None


def visible_character_ids(user: User) -> list[str]:
    """该用户可见的角色 id 列表（与 /api/characters 同口径，同步实现便于在异步路由里调用）。

    App 是产品，不是后台角色库：默认只给「内置十四 + 本账号自建角色」。
    平台历史卡（user_id=default 的公共模板）不再全量灌进 App。
    ``APP_CAST_ONLY`` 可显式锁定产品阵容（逗号分隔），用于内测/发行版只露出
    十四、阿岚、小满这组固定班底；未配置时才回落到账号自建角色。
    """
    import json
    import os

    from api.routers.character_routes import _get_characters_dir
    from utils.character_resolver import BUILTIN_CHARACTER_ID

    owner = str(user.id)
    forced = [
        item.strip()
        for item in os.environ.get("APP_CAST_ONLY", "").split(",")
        if item.strip()
    ]
    if forced:
        return list(dict.fromkeys(forced))

    cached = _VISIBLE_CACHE.get(owner)
    if cached and time.monotonic() - cached[0] < _VISIBLE_TTL_SEC:
        return list(cached[1])

    # 内置「十四」恒可见：没有角色卡时 App 也不能开成空世界
    out: list[str] = [BUILTIN_CHARACTER_ID]
    try:
        files = sorted(_get_characters_dir().glob("*.json"))
    except OSError:
        _VISIBLE_CACHE[owner] = (time.monotonic(), out)
        return out
    for f in files:
        try:
            with open(f, encoding="utf-8") as fh:
                card = json.load(fh)
        except (json.JSONDecodeError, OSError):
            continue
        cid = str(card.get("id") or card.get("character_id") or f.stem)
        # 只保留系统班底（user_id=system）与当前账号自己创建的角色。
        # 注意不能直接用 card_owner_key：它把 system 归一成空串（权限口径），
        # 会把阿岚/小满这类种子卡误过滤掉（APP_CAST_ONLY 一撤就露馅）。
        raw_owner = str(card.get("user_id") or "").strip()
        if raw_owner not in {owner, "system"}:
            continue
        out.append(cid)
    ids = list(dict.fromkeys(out))
    _VISIBLE_CACHE[owner] = (time.monotonic(), ids)
    return ids



def active_character_id() -> str:
    from api.routers.character_routes import get_active_character_id

    try:
        return str(get_active_character_id())
    except Exception:  # noqa: BLE001
        return "default"


def new_session(user_id: int, channel: str = "app") -> str:
    """新建一个属于该用户的 session（`{uid}:{channel}:{hex8}`）。"""
    from api.deps import deps as _deps

    sessions = _deps.sessions
    if sessions is not None:
        try:
            return str(sessions.create_session(str(user_id), channel))
        except Exception:  # noqa: BLE001
            pass
    return f"{int(user_id)}:{channel}:{uuid.uuid4().hex[:8]}"


def ensure_session(
    user_id: int,
    session_id: str,
    character_id: str,
    *,
    kind: str = "direct",
) -> str:
    """拿一个**稳定**的会话。

    语义（P0-1 修法）：
    1. 客户端带了合法 session 且归属本人 → 用它；
    2. 没带 → 按 `(user_id, kind, target)` 查 `threads` 的长期绑定，用它；
    3. 绑定不存在才新建，并落库，之后所有请求都复用同一个。

    1.2.0 的老实现是「空 session 就新建」，导致每轮都换 session、每轮都失忆。
    """
    from api.app_v1 import threads
    from api.session_manager import resolve_owned_session

    sid = str(session_id or "").strip()
    if sid:
        try:
            resolved = resolve_owned_session(sid, user_id)
        except (PermissionError, ValueError):
            raise app_error(ERR_CHARACTER, retryable=False) from None
        # 手填的 session 也纳入绑定，保证下次不带时能拿到同一个
        if threads.get_session(user_id, kind, character_id) != resolved:
            threads.get_or_create(user_id, kind, character_id)
        return resolved
    return threads.get_or_create(user_id, kind, character_id)


def http_raise(exc: AppError) -> HTTPException:
    """把 AppError 转成 FastAPI 异常（保留信封字段到 headers 以外的 body 由 handler 处理）。"""
    return HTTPException(status_code=exc.status_code, detail=exc.envelope())
