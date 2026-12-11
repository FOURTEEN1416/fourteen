from __future__ import annotations

import logging
import os
from typing import Any

try:
    import redis  # noqa: F401
    from redis.connection import ConnectionPool  # noqa: F401
    REDIS_AVAILABLE = True
except ImportError:
    REDIS_AVAILABLE = False
logger = logging.getLogger("cache.redis")
class RedisClient:
    _instance: RedisClient | None = None
    _pool: Any | None = None
    def __init__(
        self,
        host: str = "localhost",
        port: int = 6379,
        db: int = 0,
        password: str | None = None,
        max_connections: int = 50,
        socket_timeout: float = 5.0,
        socket_connect_timeout: float = 5.0,
        enabled: bool = True,
    ):
        self.enabled = enabled and REDIS_AVAILABLE
        self._host = host
        self._port = port
        self._db = db
        self._password = password
        self._max_connections = max_connections
        self._socket_timeout = socket_timeout
        self._socket_connect_timeout = socket_connect_timeout
        self._client: Any | None = None
        if not REDIS_AVAILABLE:
            logger.warning("Redis未安装，缓存功能将禁用。请执行: pip install redis")
            self.enabled = False
            return
        if not self.enabled:
            logger.info("Redis缓存已禁用")
            return
        try:
            self._connect()
            assert self._client is not None
            self._client.ping()
            logger.info("Redis连接成功: %s:%s/%s", host, port, db)
        except Exception as e:  # noqa: BLE001
            if os.environ.get("REDIS_URL") or os.environ.get("REDIS_HOST"):
                logger.error("Redis连接失败（已显式配置 REDIS_HOST/REDIS_URL）: %s", e)
            else:
                logger.warning(
                    "Redis 未配置（默认 %s:%s 不可达），缓存回落进程内 LRU: %s", host, port, e
                )
            self.enabled = False
    def _connect(self) -> None:
        if not REDIS_AVAILABLE:
            return
        self._pool = redis.ConnectionPool(
            host=self._host,
            port=self._port,
            db=self._db,
            password=self._password,
            max_connections=self._max_connections,
            socket_timeout=self._socket_timeout,
            socket_connect_timeout=self._socket_connect_timeout,
            decode_responses=True,
        )
        self._client = redis.Redis(connection_pool=self._pool)
    def get(self, key: str) -> str | None:
        if not self.enabled or not self._client:
            return None
        try:
            value = self._client.get(key)
            return value.decode('utf-8') if isinstance(value, bytes) else value
        except Exception as e:  # noqa: BLE001
            logger.debug("Redis get失败: %s", e)
            return None
    def set(
        self,
        key: str,
        value: str,
        expire: int | None = None,
    ) -> bool:
        if not self.enabled or not self._client:
            return False
        try:
            self._client.set(key, value, ex=expire)
            return True
        except Exception as e:  # noqa: BLE001
            logger.debug("Redis set失败: %s", e)
            return False
    def delete(self, key: str) -> bool:
        if not self.enabled or not self._client:
            return False
        try:
            self._client.delete(key)
            return True
        except Exception as e:  # noqa: BLE001
            logger.debug("Redis delete失败: %s", e)
            return False
    def exists(self, key: str) -> bool:
        if not self.enabled or not self._client:
            return False
        try:
            return bool(self._client.exists(key))
        except Exception as e:  # noqa: BLE001
            logger.debug("Redis exists失败: %s", e)
            return False
    def ttl(self, key: str) -> int:
        if not self.enabled or not self._client:
            return -2
        try:
            return self._client.ttl(key)  # type: ignore[no-any-return]
        except Exception as e:  # noqa: BLE001
            logger.debug("Redis ttl失败: %s", e)
            return -2
    def keys(self, pattern: str = "*") -> list[str]:
        if not self.enabled or not self._client:
            return []
        try:
            keys = self._client.keys(pattern)
            return [k.decode('utf-8') if isinstance(k, bytes) else k for k in keys]
        except Exception as e:  # noqa: BLE001
            logger.debug("Redis keys失败: %s", e)
            return []
    def flushdb(self) -> bool:
        if not self.enabled or not self._client:
            return False
        try:
            self._client.flushdb()
            logger.info("Redis数据库已清空")
            return True
        except Exception as e:  # noqa: BLE001
            logger.error("Redis flushdb失败: %s", e)
            return False
    def info(self) -> dict:
        if not self.enabled or not self._client:
            return {}
        try:
            info = self._client.info()
            return {k.decode('utf-8') if isinstance(k, bytes) else k:
                    v.decode('utf-8') if isinstance(v, bytes) else v
                    for k, v in info.items()}
        except Exception as e:  # noqa: BLE001
            logger.debug("Redis info失败: %s", e)
            return {}
    def health_check(self) -> dict:
        if not self.enabled:
            return {"available": False, "reason": "disabled"}
        if not self._client:
            return {"available": False, "reason": "not_connected"}
        try:
            start = __import__('time').time()
            self._client.ping()
            latency = (__import__('time').time() - start) * 1000
            return {
                "available": True,
                "latency_ms": round(latency, 2),
                "host": self._host,
                "port": self._port,
                "db": self._db,
            }
        except Exception:
            logger.exception("Redis健康检查异常")
            return {"available": False, "reason": "redis_check_failed"}
    def close(self) -> None:
        if self._pool:
            try:
                self._pool.disconnect()
                logger.info("Redis连接已关闭")
            except Exception as e:  # noqa: BLE001
                logger.debug("Redis关闭失败: %s", e)
    def __enter__(self):
        return self
    def __exit__(self, exc_type, exc_val, exc_tb):
        self.close()
def get_redis_client(
    host: str | None = None,
    port: int | None = None,
    db: int | None = None,
    password: str | None = None,
    enabled: bool | None = None,
) -> RedisClient:
    host = host or os.environ.get("REDIS_HOST", "localhost")
    port = port or int(os.environ.get("REDIS_PORT", "6379"))
    db = db or int(os.environ.get("REDIS_DB", "0"))
    password = password or os.environ.get("REDIS_PASSWORD")
    enabled = enabled if enabled is not None else os.environ.get("REDIS_ENABLED", "true").lower() == "true"
    return RedisClient(
        host=host,
        port=port,
        db=db,
        password=password,
        enabled=enabled,
    )
