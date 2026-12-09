"""AI 复核队列桩。

真实队列由 S5-GW 提供。本桩把入队 payload 原样记录下来，供测试与演示断言：
改写结果只进队列，不直接对外发送。替换契约见 README「对接点」。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any


@dataclass
class QueueItem:
    source_draft_id: str
    parent_job_id: str | None
    new_draft_id: str
    org_id: str
    channel: str
    status: str
    operation: str
    error_codes: list[str] = field(default_factory=list)
    missing_facts: dict[str, Any] = field(default_factory=dict)
    enqueued_at: str = ""
    payload_version: str = "v1"


class ReviewQueueStub:
    """内存队列。items 保留全部入队快照，便于复核与断言。"""

    def __init__(self) -> None:
        self.items: list[QueueItem] = []

    @property
    def call_count(self) -> int:
        return len(self.items)

    def enqueue(self, item: QueueItem) -> QueueItem:
        if not item.enqueued_at:
            item.enqueued_at = datetime.now(timezone.utc).isoformat()
        self.items.append(item)
        return item

    def last(self) -> QueueItem | None:
        return self.items[-1] if self.items else None

    def clear(self) -> None:
        self.items.clear()


class OutboundSenderStub:
    """对外发送通道桩。本单禁止直接发送，桩被调用即视为缺陷。

    测试用它断言「零发送」：只要 send 被调用过，用例失败。
    """

    def __init__(self) -> None:
        self.calls: list[dict] = []

    @property
    def call_count(self) -> int:
        return len(self.calls)

    def send(self, **kwargs) -> None:  # pragma: no cover - 正常路径不应触达
        self.calls.append(dict(kwargs))
        raise AssertionError("本接口不得直接对外发送，只允许进入复核队列")
