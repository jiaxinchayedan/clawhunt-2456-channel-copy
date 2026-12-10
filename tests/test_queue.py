"""硬要求：输出只进复核队列、不对外发送、AI 不计算金额。"""

from __future__ import annotations

import json

from sqlalchemy import select

from app.models import Draft, RewriteAudit

URL = "/api/ops/channel-copy/{draft_id}/rewrite"
HEADERS = {"X-Agent-Id": "1001"}


def test_only_queue_and_no_send(make_client, make_draft, queue, sender):
    source = make_draft()
    client = make_client("ok")

    response = client.post(
        URL.format(draft_id=source.id),
        json={"operation": "formalize"},
        headers=HEADERS,
    )

    assert response.status_code == 200, response.text
    # 入队恰好 1 次
    assert queue.call_count == 1
    # 对外发送通道零调用
    assert sender.call_count == 0, "本接口不得直接对外发送"


def test_response_has_no_amount_fields(make_client, make_draft):
    """响应不含金额字段；AI 不计算金额。"""
    source = make_draft()
    client = make_client("ok")

    response = client.post(
        URL.format(draft_id=source.id),
        json={"operation": "expand"},
        headers=HEADERS,
    )

    payload = response.json()
    assert not any("amount" in key or "price" in key or "fee" in key for key in payload)
    dumped = json.dumps(payload, ensure_ascii=False)
    assert "元" not in dumped


def test_audit_recorded(make_client, make_draft, db_session):
    source = make_draft()
    client = make_client("ok")

    response = client.post(
        URL.format(draft_id=source.id),
        json={"operation": "shorten", "target_length": 300},
        headers=HEADERS,
    )

    audits = db_session.execute(select(RewriteAudit)).scalars().all()
    assert len(audits) == 1
    audit = audits[0]
    assert audit.source_draft_id == source.id
    assert audit.new_draft_id == response.json()["draft_id"]
    assert audit.operation == "shorten"
    assert audit.target_length == 300
    assert audit.attempts >= 1


def test_fee_text_quoted_not_computed(make_client, make_draft, db_session):
    """fee_text 只原样引用：源稿「费用：￥199/人」，改写后不得出现换算结果。"""
    content = "活动时间：2026-03-18 14:30。地点：会展中心。费用：￥199/人。"
    source = make_draft(content=content, content_json={})
    client = make_client("ok")

    response = client.post(
        URL.format(draft_id=source.id),
        json={"operation": "formalize"},
        headers=HEADERS,
    )

    assert response.status_code == 200, response.text
    child = db_session.get(Draft, response.json()["draft_id"])
    assert "￥199/人" in child.content
    # 不允许出现推断出来的总额或折扣
    for forbidden in ("共计", "合计", "折后", "优惠价"):
        assert forbidden not in child.content


def test_gateway_failure_maps_to_502(make_client, make_draft, queue):
    """网关不可用应 502，且不产生草稿、不入队、不泄漏内部堆栈。"""
    from sqlalchemy import select

    from app.models import Draft

    source = make_draft()
    client = make_client("fail")

    response = client.post(
        URL.format(draft_id=source.id),
        json={"operation": "formalize"},
        headers=HEADERS,
    )

    assert response.status_code == 502, response.text
    body = response.json()
    assert body["code"] == "MODEL_GATEWAY_ERROR"
    # 不泄漏堆栈/内部路径
    assert "Traceback" not in body["message"]
    assert "/app/" not in body["message"]
    # 不产生草稿、不入队
    assert queue.call_count == 0
