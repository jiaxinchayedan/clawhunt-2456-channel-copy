"""标准 4：源草稿为 rejected 状态时返回 409。"""

from __future__ import annotations

from sqlalchemy import select

from app.models import Draft

URL = "/api/ops/channel-copy/{draft_id}/rewrite"
HEADERS = {"X-Agent-Id": "1001"}


def test_rejected_409(make_client, make_draft, db_session, queue):
    source = make_draft(status="rejected")
    before = len(db_session.execute(select(Draft)).scalars().all())
    client = make_client("ok")

    response = client.post(
        URL.format(draft_id=source.id),
        json={"operation": "formalize"},
        headers=HEADERS,
    )

    assert response.status_code == 409, response.text
    assert response.json()["code"] == "DRAFT_NOT_REWRITABLE"

    after = len(db_session.execute(select(Draft)).scalars().all())
    assert after == before, "409 不应产生新草稿"
    assert client.app.state.gateway.call_count == 0, "409 不应调用模型"
    assert queue.call_count == 0


def test_pending_and_effective_200(make_client, make_draft):
    """边界 d：pending_review 与 effective 两种合法状态均返回 200。"""
    client = make_client("ok")
    for status in ("pending_review", "effective"):
        source = make_draft(status=status)
        response = client.post(
            URL.format(draft_id=source.id),
            json={"operation": "expand"},
            headers=HEADERS,
        )
        assert response.status_code == 200, f"{status} 应可改写：{response.text}"


def test_unknown_draft_404(make_client):
    client = make_client("ok")
    response = client.post(
        URL.format(draft_id="00000000-0000-0000-0000-0000000000ff"),
        json={"operation": "formalize"},
        headers=HEADERS,
    )
    assert response.status_code == 404
    assert response.json()["code"] == "DRAFT_NOT_FOUND"


def test_cross_org_404(make_client, make_draft):
    """跨组织访问按 404 处理，不暴露存在性。"""
    source = make_draft(org_id="org-b")
    client = make_client("ok")
    response = client.post(
        URL.format(draft_id=source.id),
        json={"operation": "formalize"},
        headers=HEADERS,
    )
    assert response.status_code == 404


def test_invalid_operation_422(make_client, make_draft):
    source = make_draft()
    client = make_client("ok")
    response = client.post(
        URL.format(draft_id=source.id),
        json={"operation": "translate"},
        headers=HEADERS,
    )
    assert response.status_code == 422
    assert response.json()["code"] == "INVALID_OPERATION"
