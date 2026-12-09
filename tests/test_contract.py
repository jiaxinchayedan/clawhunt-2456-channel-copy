"""渠道配置加载与错误码契约。"""

from __future__ import annotations

from pathlib import Path

import pytest

from app.contract import ChannelConfigError, load_channels

REPO_ROOT = Path(__file__).resolve().parent.parent
CHANNELS = REPO_ROOT / "config" / "channels.yaml"


def test_load_channels():
    limits = load_channels(CHANNELS)
    assert set(limits) == {
        "wechat_article",
        "xiaohongshu",
        "community",
        "subscribe_message",
    }
    assert all(isinstance(v, int) and v > 0 for v in limits.values())


def test_missing_file():
    with pytest.raises(ChannelConfigError, match="不存在"):
        load_channels(REPO_ROOT / "config" / "nope.yaml")


def test_bad_limit(tmp_path):
    bad = tmp_path / "ch.yaml"
    bad.write_text("channels:\n  foo:\n    limit: 0\n", encoding="utf-8")
    with pytest.raises(ChannelConfigError, match="正整数"):
        load_channels(bad)


def test_missing_channels_node(tmp_path):
    bad = tmp_path / "ch2.yaml"
    bad.write_text("version: 1\n", encoding="utf-8")
    with pytest.raises(ChannelConfigError, match="channels"):
        load_channels(bad)
