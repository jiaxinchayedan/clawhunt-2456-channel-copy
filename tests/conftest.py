"""测试夹具。

关键约定：
- 数据库用临时文件 sqlite（NullPool 每条会话独立连接），不依赖外部 PostgreSQL；
- 网关与队列用桩，注入到 app.state；
- socket 守卫：拦截非 loopback 外连，证明测试零出站；
- freeze_clock 可在用例中途固定时钟，用来证明源稿 updated_at 未被改写。
"""

from __future__ import annotations

import socket
from datetime import datetime, timezone
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.pool import NullPool

from app import db, models
from app.contract import load_channels
from app.db import Base
from app.main import create_app
from app.models import Draft
from app.services.prompt_loader import load_template
from stubs.model_gateway import StubModelGateway
from stubs.review_queue import OutboundSenderStub, ReviewQueueStub

REPO_ROOT = Path(__file__).resolve().parent.parent
ORG_A = "org-a"
AGENT_A = "1001"

SOURCE_CONTENT = (
    "各位会员：我们诚挚邀请您参加本次资源对接会。"
    "活动时间：2026-03-18 14:30-17:00。"
    "地点：厦门国际会展中心 3 层 A 厅。"
    "嘉宾：林晓峰。"
    "费用：免费。"
    "报名请点击 {{signup_link}}。"
)

SOURCE_JSON = {
    "title": "资源对接会邀请",
    "variants": {
        "short": "资源对接会邀请",
        "medium": "诚邀参加资源对接会，2026-03-18 14:30-17:00",
    },
}


@pytest.fixture()
def db_session(tmp_path):
    db_file = tmp_path / "test.db"
    db.configure(
        f"sqlite+pysqlite:///{db_file.as_posix()}",
        connect_args={"check_same_thread": False},
        poolclass=NullPool,
    )
    Base.metadata.create_all(db.get_engine())
    session = db.get_session_factory()()
    try:
        yield session
    finally:
        session.close()
        db.get_engine().dispose()


@pytest.fixture()
def channels() -> dict[str, int]:
    return load_channels(REPO_ROOT / "config" / "channels.yaml")


@pytest.fixture()
def template():
    return load_template(
        REPO_ROOT / "prompts" / "ops" / "copy_rewrite" / "v1.md", "ops.copy.rewrite"
    )


@pytest.fixture()
def queue() -> ReviewQueueStub:
    return ReviewQueueStub()


@pytest.fixture()
def sender() -> OutboundSenderStub:
    return OutboundSenderStub()


@pytest.fixture()
def make_draft(db_session):
    def _make(
        *,
        status: str = "pending_review",
        channel: str = "wechat_article",
        content: str = SOURCE_CONTENT,
        content_json: dict | None = None,
        org_id: str = ORG_A,
        job_id: str = "job-source-0007",
    ) -> Draft:
        draft = Draft(
            org_id=org_id,
            channel=channel,
            job_id=job_id,
            status=status,
            content=content,
            content_json=content_json if content_json is not None else dict(SOURCE_JSON),
            created_by="seed",
        )
        db_session.add(draft)
        db_session.commit()
        db_session.refresh(draft)
        return draft

    return _make


@pytest.fixture()
def make_client(queue, sender):
    """构造 TestClient。gateway_mode 控制模型桩行为；传 None 时读 MOCK_MODEL_MODE。"""
    clients: list[TestClient] = []

    def _factory(gateway_mode: str | None = None) -> TestClient:
        gateway = StubModelGateway(mode=gateway_mode)
        app = create_app(gateway=gateway, queue=queue, create_tables=False)
        app.state.sender = sender
        client = TestClient(app)
        client.__enter__()
        clients.append(client)
        return client

    yield _factory

    for client in clients:
        try:
            client.__exit__(None, None, None)
        except Exception:
            pass


@pytest.fixture()
def freeze_clock(monkeypatch):
    """把 app.models._now 固定到指定时刻，用于证明源稿时间戳未被改写。"""

    class Clock:
        def at(self, when: datetime) -> datetime:
            monkeypatch.setattr(models, "_now", lambda: when)
            return when

    return Clock()


@pytest.fixture(autouse=True)
def _no_outbound(monkeypatch):
    """socket 守卫：只允许 loopback，其余外连一律失败。

    真实网关路径未配置时应 fail-closed；桩模式本身不发网络请求，
    所以这条守卫同时也是「零出站」的证明。
    """
    real_connect = socket.socket.connect
    real_connect_ex = socket.socket.connect_ex

    def _is_local(address) -> bool:
        if not isinstance(address, tuple):
            return True
        return str(address[0]) in ("127.0.0.1", "::1", "localhost", "0.0.0.0")

    def guarded_connect(self, address, *args, **kwargs):
        if not _is_local(address):
            raise RuntimeError(f"测试禁止出站连接：{address}")
        return real_connect(self, address, *args, **kwargs)

    def guarded_connect_ex(self, address, *args, **kwargs):
        if not _is_local(address):
            raise RuntimeError(f"测试禁止出站连接：{address}")
        return real_connect_ex(self, address, *args, **kwargs)

    monkeypatch.setattr(socket.socket, "connect", guarded_connect)
    monkeypatch.setattr(socket.socket, "connect_ex", guarded_connect_ex)


@pytest.fixture()
def frozen_now() -> datetime:
    return datetime(2030, 1, 1, 0, 0, tzinfo=timezone.utc)
