"""模型网关桩。

真实网关由 S5-GW 提供，本桩只做两件事：
1. 提供与网关一致的调用契约（rewrite(request) -> RewriteResult）；
2. 在测试与演示里可控地复现「丢失事实」与「重试成功」。

MOCK_MODEL_MODE 控制行为：
- ok            正常改写，保留全部事实
- drop_time     每次返回都丢失时间（用于验证重试后仍失败 → FACT_MISMATCH）
- drop_time_once 第一次丢时间，第二次正常（用于验证重试一次即恢复）
- drop_venue    丢失场地
- fail          抛 ModelGatewayError（网关不可用）
"""

from __future__ import annotations

import os
import re
from dataclasses import dataclass, field
from typing import Protocol


class ModelGatewayError(RuntimeError):
    """网关调用失败。真实实现应映射为 502 MODEL_GATEWAY_ERROR。"""


@dataclass
class RewriteRequest:
    operation: str
    source_text: str
    target_path: str | None
    target_length: int | None
    feature_code: str
    template_version: str
    attempt: int = 1


@dataclass
class RewriteResult:
    text: str
    provider: str = "stub"
    model: str = "stub-model"
    tokens: int = 0
    raw: dict = field(default_factory=dict)


class ModelGateway(Protocol):
    def rewrite(self, request: RewriteRequest) -> RewriteResult: ...


class StubModelGateway:
    """可预测的改写桩。同一实例内按调用次序切换行为。"""

    def __init__(self, mode: str | None = None) -> None:
        self.mode = (mode or os.environ.get("MOCK_MODEL_MODE") or "ok").strip() or "ok"
        self.calls: list[RewriteRequest] = []

    @property
    def call_count(self) -> int:
        return len(self.calls)

    def rewrite(self, request: RewriteRequest) -> RewriteResult:
        self.calls.append(request)
        mode = self.mode
        # drop_time_once 只在第一次调用时生效
        if mode == "drop_time_once" and request.attempt > 1:
            mode = "ok"

        if mode == "fail":
            raise ModelGatewayError("模型网关不可用（桩模拟）")

        text = _transform(request.source_text, request.operation)

        if mode == "drop_time":
            text = _strip_times(text)
        elif mode == "drop_time_once":
            text = _strip_times(text)
        elif mode == "drop_venue":
            text = _strip_venue(text)

        if request.target_length is not None:
            text = _fit_length(text, request.target_length, request.operation)

        return RewriteResult(text=text, raw={"mode": mode, "attempt": request.attempt})


# ---------------------------------------------------------------- 文本变换

_TIME_PATTERNS = [
    re.compile(r"\d{1,2}\s*[:：]\s*\d{2}\s*[-~～至到]\s*\d{1,2}\s*[:：]\s*\d{2}"),
    re.compile(r"(?:上午|下午|晚上|中午|傍晚)?\s*\d{1,2}\s*[点时](?:\s*\d{1,2}\s*分)?"),
    re.compile(r"(?:上午|下午|晚上|中午|傍晚)\s*[一二三四五六七八九十两]{1,3}\s*[点时]"),
    re.compile(r"(?<!\d)\d{1,2}\s*[:：]\s*\d{2}(?!\d)"),
]
_VENUE_LABEL = re.compile(r"(?:场地|地点|会场|地址)\s*[:：]\s*[^\n，。；;,]{2,60}")
_VENUE_IN = re.compile(r"在\s*[^\n，。；;,]{2,40}?\s*(?:举办|举行|开展|召开)")
_FEE_LABEL = re.compile(r"(?:费用|价格|票价|报名费)\s*[:：]\s*[^\n。；;]{1,60}")
_SENT_SPLIT = re.compile(r"(?<=[。！？\n])")


def _strip_times(text: str) -> str:
    out = text
    for pattern in _TIME_PATTERNS:
        out = pattern.sub("", out)
    return re.sub(r"[ \t]{2,}", " ", out)


def _strip_venue(text: str) -> str:
    out = _VENUE_LABEL.sub("", text)
    return _VENUE_IN.sub("在指定场地举办", out)


def _transform(text: str, operation: str) -> str:
    if operation == "formalize":
        return _formalize(text)
    if operation == "casualize":
        return _casualize(text)
    if operation == "shorten":
        return _shorten(text)
    if operation == "expand":
        return _expand(text)
    raise ValueError(f"未知 operation: {operation}")


_FORMAL_MAP = [
    ("咱们", "我们"),
    ("大家", "各位"),
    ("挺好的", "较为理想"),
    ("快来", "欢迎"),
    ("报名吧", "报名参加"),
    ("聊聊", "交流"),
    ("搞", "开展"),
    ("超级", "十分"),
]

_CASUAL_MAP = [
    ("我们诚挚邀请", "喊你来"),
    ("敬请", "记得"),
    ("届时", "到时候"),
    ("举行", "搞"),
    ("较为", "挺"),
    ("各位", "大家"),
]


def _formalize(text: str) -> str:
    out = text
    for src, dst in _FORMAL_MAP:
        out = out.replace(src, dst)
    return out


def _casualize(text: str) -> str:
    out = text
    for src, dst in _CASUAL_MAP:
        out = out.replace(src, dst)
    return out


def _shorten(text: str) -> str:
    """保留含事实的句子，删掉其余句子，模拟「压缩但不能丢事实」。"""
    sentences = [s for s in _SENT_SPLIT.split(text) if s.strip()]
    if len(sentences) <= 1:
        return text.strip()
    keep: list[str] = []
    for sentence in sentences:
        if _has_fact(sentence):
            keep.append(sentence.strip())
    return "".join(keep) if keep else sentences[0].strip()


def _has_fact(sentence: str) -> bool:
    if "{{signup_link}}" in sentence:
        return True
    if any(p.search(sentence) for p in _TIME_PATTERNS):
        return True
    if _VENUE_LABEL.search(sentence) or _VENUE_IN.search(sentence):
        return True
    if _FEE_LABEL.search(sentence):
        return True
    if re.search(r"\d{4}\s*[-/年]\s*\d{1,2}\s*[-/月]\s*\d{1,2}", sentence):
        return True
    if re.search(r"\d{1,2}\s*月\s*\d{1,2}\s*日", sentence):
        return True
    if re.search(r"(?:嘉宾|主讲|分享人|讲师)\s*[:：]", sentence):
        return True
    return False


def _expand(text: str) -> str:
    additions = (
        "\n\n本场活动面向会员企业开放，席位有限，建议尽早确认参会人员。"
        "如需协助，可在报名后联系运营同学。"
    )
    return text.rstrip() + additions


def _fit_length(text: str, limit: int, operation: str) -> str:
    """超限时截断到上限，尽量在句末断开。"""
    if len(text) <= limit:
        return text
    clipped = text[:limit]
    cut = max(clipped.rfind("。"), clipped.rfind("！"), clipped.rfind("\n"))
    if cut > limit * 0.6:
        return clipped[: cut + 1]
    return clipped
