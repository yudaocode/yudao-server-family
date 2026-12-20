"""app.main 的装配（不连库：引擎与 Redis 客户端都是惰性连接）与 app.lifecycle 的停机顺序。"""

import asyncio

from app.config import load_config
from app.framework import redis as redis_support
from app.framework.db import Database
from app.lifecycle import Resources
from app.main import create_app

BASE = {"YUDAO_DATABASE_URL": "mysql://u:p@127.0.0.1:1/db", "YUDAO_REDIS_URL": "redis://127.0.0.1:1/0"}


async def test_create_app_disables_slash_redirect_and_drains_before_close() -> None:
    config = load_config(BASE)
    events: list[str] = []

    class TrackedResources(Resources):
        async def close(self) -> None:
            events.append("close")
            await super().close()

    resources = TrackedResources(
        Database.connect_mysql(config.database_url, config.time_zone, 1), redis_support.connect(config.redis_url)
    )
    app = create_app(config, resources)
    assert app.router.redirect_slashes is False
    assert app.state.route_group.router.redirect_slashes is False

    async def side_effect() -> None:
        await asyncio.sleep(0.05)
        events.append("post-commit")

    tokens = app.state.security_backend._tokens
    runner = asyncio.create_task(tokens.post_commit.run(side_effect()))
    await asyncio.sleep(0)
    runner.cancel()  # 请求被取消，提交后的任务照常执行
    await app.state.shutdown()
    assert events == ["post-commit", "close"]
    assert tokens.post_commit.pending_count == 0
