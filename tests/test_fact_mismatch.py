"""标准 2：mock 丢失活动时间 → 重试 1 次；仍丢失则带 FACT_MISMATCH 入队。"""

from __future__ import annotations

from sqlalchemy import select

from app.models import Draft, LintIssue

URL = "/api/ops/channel-copy/{draft_id}/rewrite"
HEADERS = {"X-Agent-Id": "1001"}


def test_retry_then_enqueue(make_client, make_draft, db_session, queue):
    source = make_draft()
    client = make_client("drop_time")

    response = client.post(
        URL.format(draft_id=source.id),
        json={"operation": "formalize"},
        headers=HEADERS,
    )

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["attempts"] == 2, f"应重试 1 次（共 2 次调用），实际 {body['attempts']}"
    assert "FACT_MISMATCH" in body["error_codes"]
    assert body["missing_facts"].get("time"), "missing_facts 应列出 time"

    # 模型确实被调用两次
    assert client.app.state.gateway.call_count == 2

    # 草稿带 error 级 FACT_MISMATCH 检查问题
    issues = db_session.execute(select(LintIssue)).scalars().all()
    mismatch = [i for i in issues if i.code == "FACT_MISMATCH"]
    assert len(mismatch) == 1
    assert mismatch[0].level == "error"
    assert mismatch[0].detail["missing_facts"].get("time")

    # 入队 1 次，且 payload 带 error_codes
    assert queue.call_count == 1
    item = queue.last()
    assert item.error_codes == ["FACT_MISMATCH"]
    assert item.new_draft_id == body["draft_id"]
    assert item.parent_job_id == source.job_id

    # 打印入队快照，便于人工核对（-s 可见）
    print(
        "\nQUEUE_SNAPSHOT "
        f"attempts={body['attempts']} "
        f"error_codes={item.error_codes} "
        f"missing={sorted(item.missing_facts)} "
        f"status={item.status}"
    )


def test_second_try_ok(make_client, make_draft, db_session):
    """边界 b：第二次成功时无 error 级问题，attempts=2。"""
    source = make_draft()
    client = make_client("drop_time_once")

    response = client.post(
        URL.format(draft_id=source.id),
        json={"operation": "formalize"},
        headers=HEADERS,
    )

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["attempts"] == 2
    assert body["error_codes"] == []
    assert body["missing_facts"] == {}
    assert client.app.state.gateway.call_count == 2

    issues = db_session.execute(select(LintIssue)).scalars().all()
    assert [i for i in issues if i.code == "FACT_MISMATCH"] == []


def test_shorten_drop_venue_ok(make_client, make_draft, db_session):
    """shorten 允许丢场地，但日期/时间/占位符必须留；本例只丢场地应通过。"""
    source = make_draft()
    client = make_client("drop_venue")

    response = client.post(
        URL.format(draft_id=source.id),
        json={"operation": "shorten"},
        headers=HEADERS,
    )

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["error_codes"] == [], f"shorten 不应因丢场地报 FACT_MISMATCH：{body}"
    assert body["attempts"] == 1

    issues = db_session.execute(select(LintIssue)).scalars().all()
    assert [i for i in issues if i.code == "FACT_MISMATCH"] == []


def test_env_mode_drop_time(make_client, make_draft, monkeypatch):
    """MOCK_MODEL_MODE 环境变量同样能驱动桩行为（与容器/CI 的用法一致）。"""
    monkeypatch.setenv("MOCK_MODEL_MODE", "drop_time")
    source = make_draft()
    client = make_client(None)  # 不显式传 mode，交给环境变量

    assert client.app.state.gateway.mode == "drop_time"

    response = client.post(
        URL.format(draft_id=source.id),
        json={"operation": "formalize"},
        headers=HEADERS,
    )

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["attempts"] == 2
    assert body["error_codes"] == ["FACT_MISMATCH"]
    assert body["missing_facts"].get("time")
