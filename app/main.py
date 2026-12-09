"""FastAPI 应用装配。

依赖注入走 app.state，测试可整体替换网关与队列桩。
"""

from __future__ import annotations

import os
from contextlib import asynccontextmanager

from fastapi import FastAPI

from app import config
from app.contract import load_channels
from app.db import create_all
from app.services.rewrite import build_service, load_template_checked
from stubs.model_gateway import StubModelGateway
from stubs.review_queue import ReviewQueueStub


def create_app(
    *,
    gateway=None,
    queue: ReviewQueueStub | None = None,
    create_tables: bool = True,
) -> FastAPI:
    @asynccontextmanager
    async def lifespan(app: FastAPI):
        if create_tables and config.auto_create_tables():
            create_all()
        # 启动即校验提示词与渠道配置，配置坏了不要带病上线
        app.state.channel_limits = load_channels(config.channels_config_path())
        app.state.template = load_template_checked(
            config.prompts_dir(), "ops.copy.rewrite"
        )
        yield

    app = FastAPI(
        title="渠道文案改写接口",
        version="1.0.0",
        description="L2 草稿改写：语气切换、长度伸缩与事实保持校验",
        lifespan=lifespan,
    )
    app.state.gateway = gateway or StubModelGateway()
    app.state.queue = queue or ReviewQueueStub()

    from app.api.errors import install_handlers
    from app.api.ops.channel_copy import router

    app.include_router(router)
    install_handlers(app)

    @app.get("/healthz", tags=["ops"])
    def healthz() -> dict:
        return {
            "status": "ok",
            "service": "channel-copy-rewrite",
            "version": app.version,
            "template_version": app.state.template.version if hasattr(app.state, "template") else None,
            "mock_model_mode": config.mock_model_mode(),
            "env": os.environ.get("APP_ENV", "local"),
        }

    return app


app = create_app()
