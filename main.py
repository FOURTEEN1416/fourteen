from __future__ import annotations

import argparse
import asyncio
import atexit
import logging
import os
import sys
import threading
import time
from logging.handlers import RotatingFileHandler
from pathlib import Path
from typing import Any

from sqlalchemy import select  # noqa: E402

from orchestrator.console_chat import run_console_chat
from orchestrator.optimized_orchestrator import OptimizedOrchestrator

project_root = Path(__file__).parent.absolute()
sys.path.insert(0, str(project_root))
_env_loaded = False
def _load_env() -> None:
    global _env_loaded
    if _env_loaded:
        return
    env_path = project_root / ".env"
    if env_path.exists():
        with open(env_path, encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if not line or line.startswith("#") or "=" not in line:
                    continue
                key, _, val = line.partition("=")
                key, val = key.strip(), val.strip().strip("\"'")
                if key not in os.environ:
                    os.environ[key] = val
    _env_loaded = True
_load_env()
from api.app_factory import create_api_app  # noqa: E402
from api.database import WechatBinding, _async_session  # noqa: E402
from api.runtime_config import (  # noqa: E402
    UNSAFE_API_KEYS,
    is_explicit_dev,
    is_production,
    resolve_api_key_enabled,
)
from api.session_manager import SessionManager  # noqa: E402
from api.websocket_server import WebSocketServer  # noqa: E402
from observability.graceful_shutdown import graceful_shutdown  # noqa: E402
from observability.health import health_checker  # noqa: E402
from observability.logging_setup import setup_logging  # noqa: E402
from proactive.runtime_assembly import (  # noqa: E402
    install_llm_decision,
    install_reminder_delivery,
    make_ws_sender,
)
from user_scheduler import UserManager  # noqa: E402
from utils import session_key as session_key_mod  # noqa: E402


def _setup_basic_logging(log_level: str = "INFO") -> logging.Logger:
    (project_root / "data").mkdir(parents=True, exist_ok=True)
    logging.basicConfig(
        level=getattr(logging, log_level.upper(), logging.INFO),
        format="%(asctime)s [%(name)s] %(levelname)s: %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
        handlers=[
            logging.StreamHandler(),
            RotatingFileHandler(
                str(project_root / "data" / "app.log"),
                maxBytes=10 * 1024 * 1024,
                backupCount=5,
                encoding="utf-8",
            ),
        ],
    )
    return logging.getLogger("main")
async def _init_user_bindings(user_mgr: UserManager) -> list[dict[str, Any]]:
    async with _async_session() as session:
        result = await session.execute(select(WechatBinding))
        bindings = [b.to_dict() for b in result.scalars().all()]
    await user_mgr.load_bindings(bindings)
    return bindings
logger = logging.getLogger("main")
def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="唯一的你 (融合统一版)",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
示例:
  %(prog)s                           # 完整启动
  %(prog)s --console                 # 控制台模式 (不启动微信)
  %(prog)s --no-api                  # 不启动API服务
  %(prog)s --no-scheduler            # 不启动主动消息调度器
  %(prog)s --log-level DEBUG         # 调试日志
  %(prog)s --init-only               # 仅初始化
        """,
    )
    parser.add_argument("--console", action="store_true",
                        help="控制台聊天模式 (不启动微信, V1 --no-wechat 映射)")
    parser.add_argument("--no-wechat", action="store_true",
                        help="同 --console (兼容V1/V2)")
    parser.add_argument("--no-api", action="store_true",
                        help="不启动REST/WebSocket API")
    parser.add_argument("--no-scheduler", action="store_true",
                        help="不启动主动消息调度器")
    parser.add_argument("--config", type=str, default="config",
                        help="配置文件目录 (默认: config)")
    parser.add_argument("--init-only", action="store_true",
                        help="仅初始化, 用于测试")
    parser.add_argument("--log-level", type=str, default="INFO",
                        choices=["DEBUG", "INFO", "WARNING", "ERROR"],
                        help="日志级别")
    return parser.parse_args()
def print_banner() -> None:
    banner = """
    ==================================================
             唯一的你 -- AI 系统
    ==================================================
        情感 . 记忆 . 主动交互 . 风格克隆
               融合统一版 v3.0
    ==================================================
    """
    try:
        print(banner)
    except UnicodeEncodeError:
        safe = banner.replace('\u2500', '-').replace('\u2502', '|').replace('\u250c', '+').replace('\u2510', '+').replace('\u2514', '+').replace('\u2518', '+')
        print(safe)
def load_fusion_config(config_dir: str) -> dict[str, Any]:
    import yaml
    system_yaml = project_root / config_dir / "system.yaml"
    if system_yaml.exists():
        with open(system_yaml, encoding="utf-8") as f:
            full_cfg = yaml.safe_load(f) or {}
        return full_cfg.get("fusion", {})  # type: ignore[no-any-return]
    logger.warning("未找到 %s, 使用默认 fusion 配置", system_yaml)
    return {}
def _resolve_console_wechat_owner() -> int | None:
    env_val = (os.environ.get("WECHAT_CONSOLE_OWNER_ID") or "").strip()
    if env_val:
        try:
            return int(env_val)
        except ValueError:
            logger.warning(
                "WECHAT_CONSOLE_OWNER_ID=%r 不是合法整数，回落为查询 users 表首个用户",
                env_val,
            )
    from api.database import User
    async def _first_user_id() -> int | None:
        async with _async_session() as session:
            result = await session.execute(select(User.id).order_by(User.id).limit(1))
            return result.scalar_one_or_none()
    try:
        return asyncio.run(_first_user_id())
    except Exception as e:  # noqa: BLE001
        logger.warning("查询 users 表首个用户失败: %s", e)
        return None
def run_wechat_mode(user_manager, wechat_connector_holder: dict | None = None) -> None:
    from wechat_direct import WeChatConnector, channel_paths
    print("\n📱 微信模式启动中（多用户版）...")
    print("   请用微信扫码登录，多个好友可与同一 bot 聊天")
    print("   每个用户有独立情感/记忆/角色")
    print("   或按 Ctrl+C 退出\n")
    owner_user_id = _resolve_console_wechat_owner()
    if owner_user_id is None:
        print("❌ 控制台微信模式需要至少一个注册用户作为通道归属人（D16：谁扫码谁聊）。")
        print("   请先在网页端注册账号，或设置环境变量 WECHAT_CONSOLE_OWNER_ID=<用户ID> 后重试。")
        logger.error("控制台微信模式启动失败：无可绑定用户（owner 未解析）")
        return
    slot = 0
    channel_paths.ensure_session_dir(owner_user_id, slot)
    connector = WeChatConnector(
        user_manager,
        owner_user_id=owner_user_id,
        slot=slot,
        session_dir=channel_paths.session_dir(owner_user_id, slot),
        credentials_path=str(channel_paths.credentials_path(owner_user_id, slot)),
        state_path=str(channel_paths.state_path(owner_user_id, slot)),
        qrcode_path=str(channel_paths.qrcode_path(owner_user_id, slot)),
        context_tokens_path=str(channel_paths.context_tokens_path(owner_user_id, slot)),
    )
    connector.allow_interactive_login = True
    print(f"   通道归属用户：{owner_user_id}（可用环境变量 WECHAT_CONSOLE_OWNER_ID 指定）")
    if wechat_connector_holder is not None:
        wechat_connector_holder["connector"] = connector
        logger.info("微信连接器已注入主动消息通道 holder")
    try:
        connector.run()
    except KeyboardInterrupt:
        print("\n👋 正在停止...")
        connector.stop()
_WS_LOOP_HOLDER: dict = {}
def _start_api_service(orchestrator_or_obj, cfg, config_mgr=None, user_manager=None):
    session_mgr = SessionManager()
    app_kwargs = dict(
        orchestrator=orchestrator_or_obj,
        health_checker=health_checker,
        session_manager=session_mgr,
        user_manager=user_manager,
    )
    if config_mgr is not None:
        app_kwargs["config_manager"] = config_mgr
    app = create_api_app(**app_kwargs)
    ws_server = WebSocketServer(
        orchestrator=orchestrator_or_obj,
        port=cfg.api.websocket_port,
    )
    def _run_api():
        import uvicorn
        uvicorn.run(app, host=cfg.api.host, port=cfg.api.port, log_level="info")
    def _run_ws():
        loop = asyncio.new_event_loop()
        _WS_LOOP_HOLDER["loop"] = loop
        asyncio.set_event_loop(loop)
        try:
            loop.run_until_complete(ws_server.start())
        finally:
            try:
                loop.run_until_complete(ws_server.stop())
            except Exception as e:  # noqa: BLE001
                logger.debug("ws 关闭异常: %s", e)
            try:
                loop.close()
            except Exception as e:  # noqa: BLE001
                logger.debug("ws 循环关闭异常: %s", e)
    api_thread = threading.Thread(target=_run_api, daemon=True)
    api_thread.start()
    logger.info("REST API: http://%s:%d", cfg.api.host, cfg.api.port)
    ws_thread = threading.Thread(target=_run_ws, daemon=True)
    ws_thread.start()
    logger.info("WebSocket: ws://%s:%d", cfg.api.host, cfg.api.websocket_port)
    return ws_server
from utils.humanize_delivery import (  # noqa: E402, F401
    direct_send_proactive,
    humanize_proactive_split_enabled,
    proactive_split_enabled,
    segment_sender,
    send_proactive_segmented,
)


def _wire_proactive_runtime(
    scheduler: Any,
    *,
    orchestrator: Any,
    user_mgr: Any,
    ws_holder: dict[str, Any],
    wechat_holder: dict[str, Any],
) -> None:
    def _ws_getter() -> WebSocketServer | None:
        ws_server = ws_holder.get("ws")
        return ws_server if isinstance(ws_server, WebSocketServer) else None
    def _wechat_send(owner_id: int, peer: str, text: str) -> bool:
        from proactive.reminder_delivery import ChannelNotReadyError
        connector = wechat_holder.get("connector")
        if connector is None:
            raise ChannelNotReadyError(
                f"微信连接器未注入（owner={owner_id} peer={peer}）"
            )
        if not getattr(connector, "token", ""):
            raise ChannelNotReadyError(f"微信未登录（owner={owner_id} peer={peer}）")
        if not peer:
            logger.warning("[reminder] 微信投递拒绝：peer 为空 owner=%s", owner_id)
            return False
        try:
            return bool(connector.send_text(text, to_user=peer))
        except Exception as e:  # noqa: BLE001
            logger.warning("[reminder] 微信定向投递异常 peer=%s: %s", peer, e)
            return False
    install_llm_decision(scheduler, orchestrator)
    install_reminder_delivery(
        scheduler,
        orchestrator=orchestrator,
        user_mgr=user_mgr,
        wechat_sender=_wechat_send,
        ws_sender=make_ws_sender(
            _ws_getter, lambda: _WS_LOOP_HOLDER.get("loop"),
        ),
        plane=None,
    )
    if isinstance(ws_holder.get("ws"), WebSocketServer):
        def _websocket_sender_factory(_holder=ws_holder):
            _ws = _holder.get("ws")
            if _ws is None:
                return None
            async def _send(msg: str, session_key: str | None = None) -> None:
                if session_key:
                    delivered = await _ws.send_proactive_to_session(session_key, msg)
                    if delivered == 0:
                        raise RuntimeError(
                            "websocket 定向投递未送达任何归属连接"
                            f"（session={session_key}）"
                        )
                    return
                await _ws.broadcast_proactive(msg)
            return _send
        scheduler.register_channel("websocket", _websocket_sender_factory)
    scheduler.register_channel(
        "console", lambda: lambda msg: logger.info("[主动消息] %s", msg)
    )
    if hasattr(scheduler, "set_delivery_loop"):
        scheduler.set_delivery_loop(lambda: _WS_LOOP_HOLDER.get("loop"))
    def _wechat_sender_factory(_holder=wechat_holder, _mgr=user_mgr):
        connector = _holder.get("connector")
        if connector is None:
            return None
        async def _send(msg: str, session_key: str | None = None) -> None:
            def _clean(target: str) -> str:
                return session_key_mod.peer_of(str(target or ""))
            if session_key:
                peer = _clean(session_key)
                if not peer:
                    raise RuntimeError(f"微信投递拒绝：session_key 解析不出 peer（{session_key}）")
                if direct_send_proactive(connector, peer, msg):
                    return
                if (
                    proactive_split_enabled(connector, peer)
                    and segment_sender(connector) is not None
                ):
                    raise RuntimeError(f"微信定向投递未完整受理 peer={peer}")
                raise RuntimeError(f"微信定向投递失败 peer={peer}")
            wxids = _mgr.get_bound_wxids() if _mgr else []
            if wxids:
                for wxid in wxids:
                    connector.send_text(msg, to_user=_clean(wxid))
            else:
                connector.send_text(msg)
        return _send
    scheduler.register_channel("wechat", _wechat_sender_factory)
    logger.info("主动消息调度器通道已注册（ws/console/wechat）")
def main() -> None:
    args = parse_args()
    _setup_basic_logging(args.log_level)
    _api_key_env = os.environ.get("API_KEY", "").strip()
    _prod = is_production()
    _explicit_dev = is_explicit_dev()
    _api_key_enabled = resolve_api_key_enabled()
    if _api_key_enabled and _api_key_env in UNSAFE_API_KEYS:
        if _explicit_dev:
            logger.warning(
                "⚠️ API_KEY 使用公开占位符/弱默认值（仅显式 dev 允许，不安全）。"
                "请在 .env 中替换为随机密钥：openssl rand -base64 32"
            )
        else:
            logger.critical(
                "启动失败：API Key 认证已启用，但 API_KEY 缺失或仍为公开占位符/弱默认值"
                "（含 CHANGE_ME_TO_STRONG_RANDOM_KEY_32_CHARS_MIN）。"
                " production=%s explicit_dev=%s。"
                "请设置强随机 API_KEY（openssl rand -base64 32），"
                "或在本地开发时显式设置 AI_GF_ENV=dev。",
                _prod,
                _explicit_dev,
            )
            sys.exit(1)
    use_console = args.console or args.no_wechat
    print_banner()
    fusion_cfg = load_fusion_config(args.config)
    orchestrator_mode = fusion_cfg.get("orchestrator_mode", "full")
    logger.info("编排器模式: %s", orchestrator_mode)
    _run_orchestrator(args, use_console, fusion_cfg, orchestrator_mode)
def _run_orchestrator(args: argparse.Namespace, use_console: bool,
                      fusion_cfg: dict[str, Any], mode: str) -> None:
    logger.info("=== %s 模式启动（多用户版） ===", mode)
    orchestrator = OptimizedOrchestrator()
    if not orchestrator.initialize(config_dir=args.config, fusion_cfg=fusion_cfg):
        logger.error("系统初始化失败, 退出")
        sys.exit(1)
    atexit.register(orchestrator.shutdown)
    cfg = orchestrator.components["config"].config
    setup_logging(cfg.observability.log_level, cfg.observability.log_format)
    if cfg.observability.metrics_enabled:
        from observability.metrics import setup_metrics
        setup_metrics(cfg.observability.metrics_port)
    graceful_shutdown.setup_signal_handlers()
    health = orchestrator.health_check()
    if not health["healthy"]:
        logger.warning("部分组件健康检查未通过, 继续启动...")
    user_mgr = UserManager(orchestrator)
    logger.info("用户调度器已创建")
    try:
        bindings = asyncio.run(_init_user_bindings(user_mgr))
        logger.info("已从数据库加载 %d 条微信绑定", len(bindings))
    except Exception as e:  # noqa: BLE001
        logger.warning("加载微信绑定失败: %s", e)
    _ws_holder: dict[str, Any] = {}
    _wechat_holder: dict[str, Any] = {}
    if not args.no_api:
        logger.info("启动API服务...")
        ws_server = _start_api_service(
            orchestrator, cfg,
            config_mgr=orchestrator.components.get("config"),
            user_manager=user_mgr,
        )
        _ws_holder["ws"] = ws_server
    else:
        logger.info("API服务已禁用 (--no-api)")
    scheduler = orchestrator.components.get("scheduler")
    if args.no_scheduler:
        os.environ["DISABLE_SCHEDULER"] = "1"
        if scheduler is not None and hasattr(scheduler, "stop"):
            scheduler.stop()
            orchestrator.components["scheduler"] = None
        logger.info("主动消息系统已禁用 (--no-scheduler)，已设置 DISABLE_SCHEDULER=1 供子进程继承")
    elif scheduler is not None:
        _wire_proactive_runtime(
            scheduler,
            orchestrator=orchestrator,
            user_mgr=user_mgr,
            ws_holder=_ws_holder,
            wechat_holder=_wechat_holder,
        )
    else:
        logger.warning("主动消息调度器未初始化（_init_mixin 启动失败），跳过通道注册")
    if args.init_only:
        logger.info("--init-only 模式, 初始化完成")
        return
    if use_console:
        try:
            run_console_chat(orchestrator, mode)
        finally:
            orchestrator.shutdown()
        if not args.no_api:
            logger.info("控制台聊天已退出, API服务继续保持运行中...")
            while True:
                time.sleep(3600)
    else:
        try:
            run_wechat_mode(user_mgr, wechat_connector_holder=_wechat_holder)
        finally:
            orchestrator.shutdown()
if __name__ == "__main__":
    main()
