from __future__ import annotations

import asyncio
import atexit
import logging
import os
import sys
import threading
from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager, suppress
from pathlib import Path

_project_root = Path(__file__).parent.parent.absolute()
if str(_project_root) not in sys.path:
    sys.path.insert(0, str(_project_root))
_env_file = _project_root / ".env"
if _env_file.exists():
    try:
        from dotenv import load_dotenv
        load_dotenv(_env_file, override=False)
    except ImportError:
        pass
    except Exception:
        pass
os.environ.setdefault("ORT_LOGGING_LEVEL", "3")
from sqlalchemy import select  # noqa: E402

from api.app_factory import create_api_app  # noqa: E402
from api.database import User, WechatBinding, _async_session, init_db  # noqa: E402
from api.session_manager import SessionManager  # noqa: E402
from api.websocket_server import HAS_WEBSOCKETS, WebSocketServer  # noqa: E402
from main import (  # noqa: E402
    OptimizedOrchestrator,
    UserManager,
    direct_send_proactive,
)
from observability.graceful_shutdown import graceful_shutdown  # noqa: E402
from observability.health import health_checker  # noqa: E402
from observability.logging_setup import setup_logging  # noqa: E402
from utils import session_key as session_key_mod  # noqa: E402

logger = logging.getLogger("run_api")
def _ensure_time_caliber_migrated() -> None:
    from utils.time_caliber import ensure_time_caliber_migrated
    ensure_time_caliber_migrated()
_ensure_time_caliber_migrated()
orchestrator = OptimizedOrchestrator()
if not orchestrator.initialize(config_dir="config"):
    logger.critical("编排器初始化失败，检查 config/system.yaml 是否存在")
    sys.exit(1)
atexit.register(orchestrator.shutdown)
cfg = orchestrator.components["config"].config
setup_logging(cfg.observability.log_level, cfg.observability.log_format)
graceful_shutdown.setup_signal_handlers()
health = orchestrator.health_check()
if not health.get("healthy", False):
    failing = {}
    for k, v in health.get("components", {}).items():
        if isinstance(v, dict):
            false_keys = [kk for kk, vv in v.items() if isinstance(vv, bool) and not vv]
            if false_keys:
                failing[k] = {kk: False for kk in false_keys}
    logger.warning("部分组件健康检查未通过（不影响启动）: %s", failing or health)
def _register_component_health() -> None:
    for _name, _comp in (
        ("emotion_engine", orchestrator.components.get("emotion")),
        ("vector_memory", orchestrator.components.get("vector_memory")),
        ("structured_memory", orchestrator.components.get("structured_memory")),
        ("llm_gateway", orchestrator.components.get("llm")),
        ("ase_engine", orchestrator.components.get("ase")),
        ("scheduler", orchestrator.components.get("scheduler")),
    ):
        if _comp is not None and callable(getattr(_comp, "health_check", None)):
            health_checker.register(_name, _comp.health_check)
_register_component_health()
user_mgr = UserManager(orchestrator)
_ws_holder: dict[str, object] = {}
_RECEIPT_TIMEOUT_SECONDS = 45.0
_WS_OUTBOX_INTERVAL_SECONDS = 3.0
_WS_OUTBOX_BATCH = 4
def _plane():
    try:
        from proactive import runtime_plane
        return runtime_plane
    except Exception as e:  # noqa: BLE001
        logger.debug("控制面不可用，退回本地直发: %s", e)
        return None
def _character_id_for_session(session_key: str) -> str:
    try:
        from utils import character_resolver
        return str(character_resolver.resolve_character_id(session_key, user_mgr) or "")
    except Exception as e:  # noqa: BLE001
        logger.debug("出站角色快照解析失败 session=%s: %s", session_key, e)
        return ""
async def _ws_outbox_drain(
    ws_server: WebSocketServer, *, interval: float = _WS_OUTBOX_INTERVAL_SECONDS,
) -> None:
    rp = _plane()
    if rp is None:
        return
    while True:
        try:
            session_keys = ws_server.active_session_keys()
            if session_keys:
                await asyncio.to_thread(rp.session_touch_many, session_keys)
            if ws_server.client_count > 0:
                await rp.drain_once_async(
                    channel="websocket",
                    send_async=ws_server.send_proactive_to_session,
                    batch=_WS_OUTBOX_BATCH,
                )
        except asyncio.CancelledError:
            raise
        except Exception as e:  # noqa: BLE001
            logger.warning("websocket outbox 消费异常（下轮重试）: %s", e)
        await asyncio.sleep(interval)
if HAS_WEBSOCKETS:
    _ws_port = getattr(cfg.api, "websocket_port", 8765)
    def _run_ws_server(holder: dict[str, object] = _ws_holder, port: int = _ws_port) -> None:
        ws_server = WebSocketServer(orchestrator=orchestrator, port=port)
        holder["ws"] = ws_server
        loop = asyncio.new_event_loop()
        holder["loop"] = loop
        asyncio.set_event_loop(loop)
        async def _serve() -> None:
            drain = asyncio.create_task(_ws_outbox_drain(ws_server))
            try:
                await ws_server.start()
            finally:
                drain.cancel()
                with suppress(asyncio.CancelledError):
                    await drain
        try:
            loop.run_until_complete(_serve())
        finally:
            try:
                loop.run_until_complete(ws_server.stop())
            except Exception as e:  # noqa: BLE001
                logger.debug("WebSocket 服务器关闭时异常: %s", e)
            try:
                loop.close()
            except Exception as e:  # noqa: BLE001
                logger.debug("WebSocket 事件循环关闭时异常: %s", e)
    _ws_thread = threading.Thread(target=_run_ws_server, daemon=True)
    _ws_thread.start()
    logger.info("WebSocket 服务器线程已启动，端口 %d", _ws_port)
    @atexit.register
    def _stop_ws_server() -> None:
        ws_server = _ws_holder.get("ws")
        loop = _ws_holder.get("loop")
        if not isinstance(ws_server, WebSocketServer) or not isinstance(loop, asyncio.AbstractEventLoop):
            return
        if loop.is_closed():
            return
        try:
            future = asyncio.run_coroutine_threadsafe(ws_server.stop(), loop)
            future.result(timeout=5)
        except Exception as e:  # noqa: BLE001
            logger.debug("WebSocket 服务器关闭时异常: %s", e)
def _ensure_scheduler_singleton() -> None:
    scheduler = orchestrator.components.get("scheduler")
    if scheduler is None:
        return
    if os.environ.get("DISABLE_SCHEDULER", "").lower() in ("1", "true", "yes"):
        if hasattr(scheduler, "stop"):
            scheduler.stop()
        orchestrator.components["scheduler"] = None
        logger.info("调度器已禁用 (DISABLE_SCHEDULER=1)")
        return
    try:
        import fcntl  # type: ignore[import-not-found,attr-defined]  # POSIX-only（Windows 分支见 except）
        lock_path = "/tmp/ai-girlfriend-scheduler.lock"
        lock_fd = os.open(lock_path, os.O_CREAT | os.O_RDWR, 0o644)
        try:
            fcntl.flock(lock_fd, fcntl.LOCK_EX | fcntl.LOCK_NB)  # type: ignore[attr-defined,union-attr]
        except OSError:
            if hasattr(scheduler, "stop"):
                scheduler.stop()
            orchestrator.components["scheduler"] = None
            os.close(lock_fd)
            logger.info("其他 worker 已持有调度器锁，本 worker 停止调度器")
            return
        logger.info("本 worker 持有调度器锁（master worker）")
    except ImportError:
        logger.debug("fcntl 不可用（Windows 开发模式），跳过调度器单例保护")
    except Exception as e:  # noqa: BLE001
        logger.warning("调度器单例保护检查失败: %s", e)
_ensure_scheduler_singleton()
_scheduler = orchestrator.components.get("scheduler")
if _scheduler is not None:
    def _websocket_sender_factory(holder: dict[str, object] = _ws_holder):
        ws_server = holder.get("ws")
        if not isinstance(ws_server, WebSocketServer):
            return None
        async def _send(msg: str, session_key: str | None = None) -> None:
            if session_key:
                rp = _plane()
                if rp is not None:
                    ok, reason, _cid = await asyncio.to_thread(
                        rp.enqueue_and_wait,
                        kind="proactive", channel="websocket",
                        session_key=session_key, message=msg,
                        timeout=_RECEIPT_TIMEOUT_SECONDS,
                    )
                    if not ok:
                        raise RuntimeError(
                            f"websocket 定向投递未获受理（session={session_key}）: {reason}"
                        )
                    logger.info("websocket 定向投递已受理 session=%s %s", session_key, reason)
                    return
                delivered = await ws_server.send_proactive_to_session(session_key, msg)
                if delivered == 0:
                    raise RuntimeError(
                        f"websocket 定向投递未送达任何归属连接（session={session_key}）"
                    )
                return
            await ws_server.broadcast_proactive(msg)
        return _send
    _scheduler.register_channel("websocket", _websocket_sender_factory)
    if hasattr(_scheduler, "set_delivery_loop"):
        _scheduler.set_delivery_loop(lambda: _ws_holder.get("loop"))
    try:
        _llm = orchestrator.components.get("llm")
        if _llm is not None and hasattr(_scheduler, "set_llm_provider"):
            _scheduler.set_llm_provider(_llm)
            logger.info("主动消息 LLM 决策已注入调度器")
    except Exception as e:  # noqa: BLE001
        logger.warning("set_llm_provider failed: %s", e)
    def _wechat_sender_factory():
        try:
            from wechat_direct.connector_registry import get_registry
        except Exception:  # noqa: BLE001
            return None
        registry = get_registry()
        if registry.online_count() == 0:
            return None
        async def _send(msg: str, session_key: str | None = None) -> None:
            from wechat_direct.connector_registry import get_registry
            registry = get_registry()
            sent_any = False
            failures: list[str] = []
            def _peers_for_owner(owner_id: int) -> list[str]:
                peers: list[str] = []
                if not user_mgr:
                    return peers
                for key in user_mgr.get_bound_wxids():
                    parsed = session_key_mod.parse(key)
                    if parsed.owner is not None and parsed.owner == owner_id:
                        peers.append(parsed.peer)
                return peers
            targets: list[tuple[int, str]] = []
            sk = str(session_key or "")
            if sk and session_key_mod.is_wechat_key(sk):
                parsed = session_key_mod.parse(sk)
                if parsed.owner is not None and parsed.peer:
                    targets.append((parsed.owner, parsed.peer))
            if sk and not targets:
                raise RuntimeError(f"微信投递拒绝：session_key 无法解析为 owner:peer（{sk}）")
            if targets:
                rp = _plane()
                if rp is not None:
                    owner_id, peer = targets[0]
                    ok, reason, _cid = await asyncio.to_thread(
                        rp.enqueue_and_wait,
                        kind="proactive", channel="wechat", session_key=sk,
                        owner_id=owner_id, peer=peer,
                        character_id=_character_id_for_session(sk),
                        message=msg, timeout=_RECEIPT_TIMEOUT_SECONDS,
                    )
                    if not ok:
                        raise RuntimeError(
                            f"微信定向投递未获受理 session={sk}: {reason}"
                        )
                    logger.info("微信定向投递已受理 session=%s %s", sk, reason)
                    return
            if not targets:
                for owner_id, _slot, conn in registry.all():
                    if not getattr(conn, "token", ""):
                        continue
                    for peer in _peers_for_owner(int(owner_id)):
                        targets.append((int(owner_id), peer))
            for owner_id, peer in targets:
                delivered = False
                for uid, _slot, conn in registry.all():
                    if int(uid) != int(owner_id):
                        continue
                    if not getattr(conn, "token", ""):
                        continue
                    if direct_send_proactive(conn, peer, msg):
                        delivered = True
                        sent_any = True
                        break
                if not delivered:
                    failures.append(f"{owner_id}:{peer}")
            if not sent_any:
                raise RuntimeError(
                    f"微信投递失败：无任何用户通道送达 session={session_key} failures={failures[:5]}"
                )
            if failures:
                logger.warning("微信部分投递失败: %s", failures[:10])
        return _send
    _scheduler.register_channel("wechat", _wechat_sender_factory)
    logger.info("已向主动消息调度器注册 websocket/wechat 通道")
    def _install_reminder_delivery() -> None:
        from proactive.runtime_assembly import install_reminder_delivery, make_ws_sender
        registry_holder: dict[str, object] = {}
        def _wechat_send(owner_id: int, peer: str, text: str) -> bool:
            from proactive.reminder_delivery import ChannelNotReadyError
            from wechat_direct.connector_registry import get_registry
            registry = registry_holder.get("r") or get_registry()
            registry_holder["r"] = registry
            for uid, _slot, conn in registry.all():
                if (
                    uid == owner_id
                    and getattr(conn, "token", "")
                    and conn.send_text(text, to_user=peer)
                ):
                    return True
            snapshot = [
                (uid, slot, bool(getattr(conn, "token", "")))
                for uid, slot, conn in registry.all()
            ]
            logger.warning(
                "[reminder] 微信定向投递未命中可用通道 owner=%s registry=%s",
                owner_id, snapshot,
            )
            raise ChannelNotReadyError(
                f"本 worker 无 owner={owner_id} 的已登录微信通道 registry={snapshot}"
            )
        def _ws_getter():
            ws_server = _ws_holder.get("ws")
            return ws_server if isinstance(ws_server, WebSocketServer) else None
        _ws_send = make_ws_sender(_ws_getter, lambda: _ws_holder.get("loop"))
        install_reminder_delivery(
            _scheduler,
            orchestrator=orchestrator,
            user_mgr=user_mgr,
            wechat_sender=_wechat_send,
            ws_sender=_ws_send,
            plane=_plane(),
        )
    try:
        _install_reminder_delivery()
    except Exception as e:  # noqa: BLE001
        logger.warning("提醒投递装配失败（不影响其他通道）: %s", e)
def _autostart_wechat_connector():
    try:
        from wechat_direct import channel_paths
        from wechat_direct.connector_registry import get_registry
        try:
            from scripts.migrate_legacy_wechat_channel import migrate_legacy_if_needed
        except ImportError:
            logger.debug("遗留微信凭证迁移脚本已归档，跳过")
        else:
            try:
                migrate_legacy_if_needed()
            except Exception as e:  # noqa: BLE001
                logger.warning("遗留微信凭证迁移检查失败（忽略）: %s", e)
        if channel_paths.count_sessions_with_credentials() == 0:
            logger.info("无用户微信通道凭证，跳过自动连接（需用户各自扫码）")
            return
        logger.info("检测到用户微信通道凭证，开始恢复...")
        restored = get_registry().restore_on_boot(user_manager=user_mgr)
        logger.info("微信通道自动恢复完成 count=%s", restored)
    except Exception as e:  # noqa: BLE001
        logger.warning("微信自动连接检查失败: %s", e)
_autostart_wechat_connector()
async def _init_and_preload():
    await init_db()
    async with _async_session() as session:
        result = await session.execute(select(WechatBinding))
        bindings = result.scalars().all()
        binding_dicts = [
            {
                "wxid": b.wxid,
                "user_id": b.user_id,
                "nickname": b.nickname,
                "character_card_id": b.character_card_id,
            }
            for b in bindings
        ]
        await user_mgr.load_bindings(binding_dicts)
        try:
            from scripts.migrate_legacy_wechat_channel import sync_disk_sessions_to_db
        except ImportError:
            logger.debug("微信通道会话同步脚本已归档，跳过")
        else:
            try:
                synced = await sync_disk_sessions_to_db()
                if synced:
                    logger.info("已同步 %d 条微信通道会话到数据库", synced)
            except Exception as e:  # noqa: BLE001
                logger.warning("同步微信通道会话到 DB 失败（忽略）: %s", e)
    logger.info("✅ 数据库就绪，已加载 %d 条微信绑定", len(binding_dicts))
    await _migrate_retired_providers()
async def _migrate_retired_providers():
    retired_providers = {"opencode_zen"}
    try:
        async with _async_session() as session:
            result = await session.execute(select(User))
            users = result.scalars().all()
            migrated = 0
            for user in users:
                cfg = user.llm_config
                if not isinstance(cfg, dict):
                    continue
                if cfg.get("provider") in retired_providers:
                    user.llm_config = None
                    migrated += 1
            if migrated > 0:
                await session.commit()
                logger.info("✅ 已迁移 %d 个用户的过期 LLM 配置（opencode_zen → 全局默认）", migrated)
    except Exception as e:  # noqa: BLE001
        logger.warning("用户 LLM 配置迁移失败（不影响启动）: %s", e)
@asynccontextmanager
async def _app_lifespan(_app) -> AsyncGenerator[None, None]:
    if cfg.observability.metrics_enabled:
        try:
            from observability.metrics import cleanup_multiproc_dir, setup_metrics_for_api
            cleanup_multiproc_dir()
            setup_metrics_for_api()
        except Exception as e:  # noqa: BLE001
            logger.warning("Prometheus 计量装配失败（不影响启动）: %s", e)
    await _init_and_preload()
    try:
        from api import lifecycle as _lifecycle
        repurged = await _lifecycle.reconcile_graveyard()
        if repurged:
            logger.warning("坟场对账：重新清除已删账号 uid=%s（疑似备份恢复）", repurged)
    except Exception as e:  # noqa: BLE001
        logger.warning("注销坟场对账失败（不影响启动）: %s", e)
    yield
    if cfg.observability.metrics_enabled:
        try:
            from prometheus_client import multiprocess as _mp_multiprocess
            _mp_multiprocess.mark_process_dead(os.getpid())
        except Exception as e:  # noqa: BLE001
            logger.debug("multiprocess 退出记账失败（忽略）: %s", e)
    logger.info("🛑 API 应用关闭")
session_mgr = SessionManager()
app = create_api_app(
    orchestrator=orchestrator,
    health_checker=health_checker,
    config_manager=orchestrator.components.get("config"),
    session_manager=session_mgr,
    user_manager=user_mgr,
    lifespan=_app_lifespan,
)
logger.info("✅ API 应用就绪 — %d 条路由", len(app.routes))
if __name__ == "__main__":
    import uvicorn
    uvicorn.run(app, host=cfg.api.host, port=cfg.api.port, log_level="info",
                reload=False, access_log=True)
    logger.info("服务器已停止，退出")
