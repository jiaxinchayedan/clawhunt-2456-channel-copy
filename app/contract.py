"""对外契约：错误码、渠道上限、事实类别。

错误码集中在本文件，标「待 S5-GW 确认」的条目在联调时以网关侧枚举为准。
"""

from __future__ import annotations

from enum import Enum
from pathlib import Path

import yaml


class ErrorCode(str, Enum):
    """接口错误码。code 字段对客可见，message 给人看。"""

    # 404
    DRAFT_NOT_FOUND = "DRAFT_NOT_FOUND"
    # 409
    DRAFT_NOT_REWRITABLE = "DRAFT_NOT_REWRITABLE"
    # 422
    INVALID_OPERATION = "INVALID_OPERATION"
    INVALID_TARGET_PATH = "INVALID_TARGET_PATH"
    TARGET_LENGTH_EXCEEDED = "TARGET_LENGTH_EXCEEDED"
    INVALID_TARGET_LENGTH = "INVALID_TARGET_LENGTH"
    CHANNEL_NOT_CONFIGURED = "CHANNEL_NOT_CONFIGURED"  # 待 S5-GW 确认
    # 502 —— 模型网关失败（桩模式不产生）
    MODEL_GATEWAY_ERROR = "MODEL_GATEWAY_ERROR"  # 待 S5-GW 确认


#: 检查问题码。FACT_MISMATCH 固定为 error 级。
ISSUE_FACT_MISMATCH = "FACT_MISMATCH"
ISSUE_TARGET_LENGTH_EXCEEDED = "TARGET_LENGTH_EXCEEDED"
ISSUE_LEVEL_ERROR = "error"
ISSUE_LEVEL_WARNING = "warning"

#: 事实类别（顺序即 README 与 meta.facts 的展示顺序）。
FACT_KEYS = ("date", "time", "venue", "fee_text", "signup_link", "guests")

#: 场地定位（楼层/厅室）。与 venue 分开比对，避免「同一场馆换厅」被漏掉。
VENUE_DETAIL_KEY = "venue_detail"

#: shorten 时必须保留的最小事实集合。
SHORTEN_REQUIRED_FACTS = ("date", "time", "signup_link")

#: operation 合法取值。
OPERATIONS = ("formalize", "casualize", "shorten", "expand")

#: 提示词模板标识。
FEATURE_CODE = "ops.copy.rewrite"
TEMPLATE_VERSION = "v1"
TEMPLATE_RELATIVE_PATH = "ops/copy_rewrite/v1.md"


class ChannelConfigError(RuntimeError):
    """渠道配置缺失或结构不合法。"""


def load_channels(path: str | Path) -> dict[str, int]:
    """读取渠道字数上限配置，返回 {channel: limit}。

    配置缺失或结构不合法时抛 ChannelConfigError —— 宁可启动失败，也不要在
    长度校验上悄悄放宽。
    """
    file = Path(path)
    if not file.exists():
        raise ChannelConfigError(f"渠道配置不存在：{file}")
    raw = yaml.safe_load(file.read_text(encoding="utf-8")) or {}
    channels = raw.get("channels")
    if not isinstance(channels, dict) or not channels:
        raise ChannelConfigError("渠道配置缺少 channels 节点或为空")

    limits: dict[str, int] = {}
    for name, spec in channels.items():
        if not isinstance(spec, dict):
            raise ChannelConfigError(f"渠道 {name} 的配置必须是对象")
        limit = spec.get("limit")
        if not isinstance(limit, int) or limit <= 0:
            raise ChannelConfigError(f"渠道 {name} 的 limit 必须是正整数，实际为 {limit!r}")
        limits[str(name)] = limit
    return limits
