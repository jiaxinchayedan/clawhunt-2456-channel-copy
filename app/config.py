"""运行配置。所有密钥与连接串只从环境变量读取，不落盘。"""

from __future__ import annotations

import json
import os
from functools import lru_cache
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent

DEFAULT_DATABASE_URL = "sqlite+pysqlite:///./data/local.db"

#: 开发态兜底映射。仅在**未设置** AGENT_ORG_MAP 且 APP_ENV 明确为 local/dev 时启用；
#: 生产（APP_ENV 非 local/dev）若未配置 AGENT_ORG_MAP，所有 agent 一律 401。
DEV_AGENT_ORG_MAP = {"1001": "org-a"}


@lru_cache(maxsize=1)
def database_url() -> str:
    return os.environ.get("DATABASE_URL", DEFAULT_DATABASE_URL)


def is_dev_env() -> bool:
    """是否处于开发/演示环境。

    包含 `docker`：仓库自带的 compose 是本地演示栈，默认不配密钥，
    若不视为开发环境会 fail-closed 到所有请求 500，反而让 demo 跑不起来。
    生产部署请显式设 `APP_ENV=production`（或不设 APP_ENV 以外的任何值），
    此时必须配 `GATEWAY_SHARED_SECRET`。
    """
    value = (os.environ.get("APP_ENV") or "local").strip().lower()
    return value in ("local", "dev", "test", "docker", "demo")


@lru_cache(maxsize=1)
def agent_org_map() -> dict[str, str]:
    """agent_id → org_id 映射。

    - 配了 AGENT_ORG_MAP：以它为准（生产唯一正确用法）。
    - 没配且处于 local/dev/test：退回 DEV_AGENT_ORG_MAP，便于本地跑通。
    - 没配且处于其他环境：返回空映射 —— 所有 agent 401，宁可不可用也不误放行。
    """
    raw = os.environ.get("AGENT_ORG_MAP")
    if raw is not None and raw.strip():
        try:
            parsed = json.loads(raw)
        except json.JSONDecodeError as exc:
            # 给部署方一个能直接定位问题的报错，而不是裸 JSONDecodeError
            raise RuntimeError(
                f"AGENT_ORG_MAP 不是合法 JSON（{exc.msg}，位置 {exc.pos}）；"
                '期望形如 {"1001": "org-a"}'
            ) from exc
        if not isinstance(parsed, dict):
            raise RuntimeError('AGENT_ORG_MAP 必须是 JSON 对象，形如 {"1001": "org-a"}')
        cleaned: dict[str, str] = {}
        for key, value in parsed.items():
            if not str(key).strip() or not str(value).strip():
                raise RuntimeError(f"AGENT_ORG_MAP 存在空键或空值：{key!r} -> {value!r}")
            cleaned[str(key).strip()] = str(value).strip()
        return cleaned
    if is_dev_env():
        return dict(DEV_AGENT_ORG_MAP)
    return {}


def org_for_agent(agent_id: str | None) -> str | None:
    if not agent_id:
        return None
    return agent_org_map().get(str(agent_id).strip())


def mock_model_mode() -> str:
    return os.environ.get("MOCK_MODEL_MODE", "ok").strip() or "ok"


def auto_create_tables() -> bool:
    """是否在应用启动时自动建表。

    默认：sqlite（本地/测试）自动建表；PostgreSQL 交给 Alembic 迁移，
    避免「启动先建表」导致 alembic upgrade 撞表。
    可用 AUTO_CREATE_TABLES=1/0 显式覆盖。
    """
    raw = os.environ.get("AUTO_CREATE_TABLES")
    if raw is not None:
        return raw.strip() in ("1", "true", "True", "yes")
    return database_url().startswith("sqlite")


def channels_config_path() -> Path:
    return Path(os.environ.get("CHANNELS_CONFIG", BASE_DIR / "config" / "channels.yaml"))


def prompts_dir() -> Path:
    return Path(os.environ.get("PROMPTS_DIR", BASE_DIR / "prompts"))
