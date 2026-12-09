"""数据库会话。引擎延迟创建，测试可先用 configure() 覆盖连接串。"""

from __future__ import annotations

from contextlib import contextmanager
from typing import Iterator

from sqlalchemy import create_engine
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker

from app.config import database_url

_engine = None
_session_factory: sessionmaker[Session] | None = None


class Base(DeclarativeBase):
    pass


def configure(url: str | None = None, **engine_kwargs) -> None:
    """重建引擎。测试用 sqlite 内存库时传 poolclass=StaticPool。"""
    global _engine, _session_factory
    if _engine is not None:
        _engine.dispose()
    target = url or database_url()
    kwargs = {"future": True}
    kwargs.update(engine_kwargs)
    _engine = create_engine(target, **kwargs)
    _session_factory = sessionmaker(bind=_engine, expire_on_commit=False, future=True)


def get_engine():
    if _engine is None:
        configure()
    return _engine


def get_session_factory() -> sessionmaker[Session]:
    if _session_factory is None:
        configure()
    return _session_factory  # type: ignore[return-value]


def create_all() -> None:
    from app import models  # noqa: F401  确保模型已注册

    Base.metadata.create_all(get_engine())


def get_db() -> Iterator[Session]:
    session = get_session_factory()()
    try:
        yield session
    finally:
        session.close()


@contextmanager
def session_scope() -> Iterator[Session]:
    session = get_session_factory()()
    try:
        yield session
        session.commit()
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()
