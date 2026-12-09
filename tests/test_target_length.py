"""标准 3：target_length 超过渠道上限返回 422。"""

from __future__ import annotations

URL = "/api/ops/channel-copy/{draft_id}/rewrite"
HEADERS = {"X-Agent-Id": "1001"}


def test_over_limit_422(make_client, make_draft, channels):
    channel = "community"  # 上限 300
    limit = channels[channel]
    source = make_draft(channel=channel)
    client = make_client("ok")

    response = client.post(
        URL.format(draft_id=source.id),
        json={"operation": "shorten", "target_length": limit + 1},
        headers=HEADERS,
    )

    assert response.status_code == 422, response.text
    assert response.json()["code"] == "TARGET_LENGTH_EXCEEDED"


def test_equal_limit_ok(make_client, make_draft, channels):
    """边界 c：等于上限应通过。"""
    channel = "community"
    limit = channels[channel]
    source = make_draft(channel=channel)
    client = make_client("ok")

    response = client.post(
        URL.format(draft_id=source.id),
        json={"operation": "shorten", "target_length": limit},
        headers=HEADERS,
    )

    assert response.status_code == 200, response.text


def test_over_limit_no_side_effect(make_client, make_draft, db_session, queue):
    """超限请求不应产生新草稿、不应调用模型、不应入队。"""
    from sqlalchemy import select

    from app.models import Draft

    source = make_draft(channel="community")
    before = len(db_session.execute(select(Draft)).scalars().all())
    client = make_client("ok")

    client.post(
        URL.format(draft_id=source.id),
        json={"operation": "shorten", "target_length": 301},
        headers=HEADERS,
    )

    after = len(db_session.execute(select(Draft)).scalars().all())
    assert after == before
    assert client.app.state.gateway.call_count == 0
    assert queue.call_count == 0
