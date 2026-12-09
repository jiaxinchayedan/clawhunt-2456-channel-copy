"""标准 1：改写后的草稿是新草稿，源草稿内容不变。"""

from __future__ import annotations

import hashlib

from sqlalchemy import select

from app.models import Draft

URL = "/api/ops/channel-copy/{draft_id}/rewrite"
HEADERS = {"X-Agent-Id": "1001"}


def _sha(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def test_source_unchanged(make_client, make_draft, db_session):
    source = make_draft()
    before_sha = _sha(source.content)
    before_updated = source.updated_at
    before_total = len(db_session.execute(select(Draft)).scalars().all())
    client = make_client("ok")

    response = client.post(
        URL.format(draft_id=source.id),
        json={"operation": "formalize"},
        headers=HEADERS,
    )

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["draft_id"] != source.id, "必须另起新草稿"
    assert body["parent_job_id"] == source.job_id
    assert body["status"] == "pending_review"

    drafts = db_session.execute(select(Draft)).scalars().all()
    assert len(drafts) == before_total + 1

    db_session.expire_all()
    reloaded = db_session.get(Draft, source.id)
    assert _sha(reloaded.content) == before_sha, "源稿内容被修改"
    assert reloaded.updated_at == before_updated, "源稿 updated_at 被修改"

    child = db_session.get(Draft, body["draft_id"])
    assert child is not None
    assert child.parent_job_id == source.job_id
    assert child.job_id != source.job_id


def test_effective_source_ok(make_client, make_draft):
    """边界 a：effective 源稿同样可以改写，且仍只新增草稿。"""
    source = make_draft(status="effective")
    client = make_client("ok")

    response = client.post(
        URL.format(draft_id=source.id),
        json={"operation": "casualize"},
        headers=HEADERS,
    )

    assert response.status_code == 200, response.text
    assert response.json()["status"] == "pending_review"


def test_target_path_keeps_source_text(make_client, make_draft, db_session):
    """按 target_path 改写时，新草稿正文沿用源稿全文，仅 content_json 对应节点变化。"""
    source = make_draft()
    client = make_client("ok")

    response = client.post(
        URL.format(draft_id=source.id),
        json={"operation": "expand", "target_path": "/variants/medium"},
        headers=HEADERS,
    )

    assert response.status_code == 200, response.text
    child = db_session.get(Draft, response.json()["draft_id"])
    assert child.content == source.content, "按节点改写不应改动全文正文"
    assert child.content_json["variants"]["medium"] != source.content_json["variants"]["medium"]
    assert child.content_json["variants"]["short"] == source.content_json["variants"]["short"]
    # 源稿 content_json 未被就地修改
    db_session.expire_all()
    assert db_session.get(Draft, source.id).content_json["variants"]["medium"] == (
        SOURCE_MEDIUM
    )


SOURCE_MEDIUM = "诚邀参加资源对接会，2026-03-18 14:30-17:00"
