"""落库与入队的顺序保证。

队列里绝不能出现指向「未落库草稿」的任务：如果数据库提交失败，
就不应该已经入队。这条用「让 commit 抛异常」来证明。
"""

from __future__ import annotations

import pytest
from sqlalchemy.exc import OperationalError

URL = "/api/ops/channel-copy/{draft_id}/rewrite"
HEADERS = {"X-Agent-Id": "1001"}


def test_commit_failure_does_not_enqueue(make_client, make_draft, queue, monkeypatch):
    source = make_draft()
    client = make_client("ok")

    # 让 Session.commit 抛异常，模拟数据库提交失败
    from sqlalchemy.orm import Session

    def boom(self):  # noqa: ANN001
        raise OperationalError("commit failed", None, Exception("simulated"))

    monkeypatch.setattr(Session, "commit", boom)

    with pytest.raises(OperationalError):
        client.post(
            URL.format(draft_id=source.id),
            json={"operation": "formalize"},
            headers=HEADERS,
        )

    assert queue.call_count == 0, "提交失败时不得入队（否则队列会有孤儿任务）"


def test_success_enqueues_exactly_once(make_client, make_draft, queue):
    source = make_draft()
    client = make_client("ok")

    response = client.post(
        URL.format(draft_id=source.id),
        json={"operation": "formalize"},
        headers=HEADERS,
    )

    assert response.status_code == 200, response.text
    assert queue.call_count == 1
    item = queue.last()
    assert item.new_draft_id == response.json()["draft_id"]
