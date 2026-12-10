"""组织映射的配置来源与安全默认。

生产环境不允许依赖仓库内置映射：未配置 AGENT_ORG_MAP 时所有 agent 一律 401。
"""

from __future__ import annotations

import importlib

import pytest

import app.config as config


def _reload_config(monkeypatch, **env):
    for key in ("AGENT_ORG_MAP", "APP_ENV"):
        monkeypatch.delenv(key, raising=False)
    for key, value in env.items():
        monkeypatch.setenv(key, value)
    config.agent_org_map.cache_clear()
    importlib.reload(config)
    config.agent_org_map.cache_clear()
    return config


def test_explicit_mapping_wins(monkeypatch):
    cfg = _reload_config(monkeypatch, AGENT_ORG_MAP='{"2002": "org-z"}', APP_ENV="production")
    assert cfg.agent_org_map() == {"2002": "org-z"}
    assert cfg.org_for_agent("2002") == "org-z"
    assert cfg.org_for_agent("1001") is None


def test_dev_env_falls_back_to_dev_map(monkeypatch):
    cfg = _reload_config(monkeypatch, APP_ENV="local")
    assert cfg.agent_org_map() == {"1001": "org-a"}


def test_production_without_mapping_denies_all(monkeypatch):
    """生产未配映射时不给任何兜底 —— 宁可不可用，也不误放行。"""
    cfg = _reload_config(monkeypatch, APP_ENV="production")
    assert cfg.agent_org_map() == {}
    assert cfg.org_for_agent("1001") is None


def test_empty_mapping_treated_as_unset(monkeypatch):
    cfg = _reload_config(monkeypatch, AGENT_ORG_MAP="", APP_ENV="production")
    assert cfg.agent_org_map() == {}


def test_invalid_mapping_rejected(monkeypatch):
    cfg = _reload_config(monkeypatch, AGENT_ORG_MAP="[1,2]", APP_ENV="production")
    with pytest.raises(RuntimeError, match="JSON 对象"):
        cfg.agent_org_map()


def test_malformed_json_gives_actionable_error(monkeypatch):
    """配置写错时应给出能直接定位的报错，而不是裸 JSONDecodeError。"""
    cfg = _reload_config(monkeypatch, AGENT_ORG_MAP="not-json", APP_ENV="production")
    with pytest.raises(RuntimeError, match="不是合法 JSON"):
        cfg.agent_org_map()


def test_empty_key_or_value_rejected(monkeypatch):
    cfg = _reload_config(monkeypatch, AGENT_ORG_MAP='{"1001": ""}', APP_ENV="production")
    with pytest.raises(RuntimeError, match="空键或空值"):
        cfg.agent_org_map()


def test_whitespace_trimmed(monkeypatch):
    cfg = _reload_config(monkeypatch, AGENT_ORG_MAP='{" 1001 ": " org-a "}', APP_ENV="production")
    assert cfg.agent_org_map() == {"1001": "org-a"}
