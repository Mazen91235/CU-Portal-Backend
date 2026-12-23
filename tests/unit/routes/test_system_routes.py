"""The health check is polled every few seconds, so it must not depend on Redis."""

import httpx
from fastapi import FastAPI

from api.controllers.systemController import SystemController
from api.routes.customRoute import CustomRoute
from api.routes.systemRoutes import create_system_public_router
from core.utils.cachingHandler import caching_handler


async def test_health_check_never_touches_redis_or_logs(monkeypatch, mock_logger):
    redis_calls = []

    def broken_redis(name):
        async def _call(*args, **kwargs):
            redis_calls.append(name)
            raise ConnectionError("Redis is down")

        return _call

    for name in ("get", "get_raw", "set", "set_raw", "delete", "acquire_lock"):
        monkeypatch.setattr(caching_handler, name, broken_redis(name))

    app = FastAPI()
    app.router.route_class = CustomRoute  # same as create_app()
    app.include_router(
        create_system_public_router(lambda: SystemController(mock_logger))
    )
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        res = await client.get("/system/health")

    assert res.status_code == 200
    assert res.json()["message"] == "System is healthy"
    assert redis_calls == []
    mock_logger.log.assert_not_called()
