"""认证与跨租户隔离测试。

这些用例证明：客户端无法通过伪造请求头读别的组织的草稿。
"""

from __future__ import annotations

import time

import pytest

from app.auth import sign

URL = "/api/ops/channel-copy/{draft_id}/rewrite"
SECRET = "test-shared-secret-do-not-use-in-prod"


@pytest.fixture()
def signed_headers(monkeypatch):
    """开启网关签名模式，返回生成合法签名头的工厂。"""
    monkeypatch.setenv("GATEWAY_SHARED_SECRET", SECRET)

    def _make(agent_id: str = "1001", *, ts: int | None = None, sig: str | None = None) -> dict:
        stamp = int(time.time()) if ts is None else ts
        signature = sign(SECRET, agent_id, stamp) if sig is None else sig
        return {
            "X-Agent-Id": agent_id,
            "X-Gateway-Auth": f"{agent_id}:{stamp}:{signature}",
        }

    return _make


def test_client_cannot_specify_org(make_client, make_draft):
    """客户端自带 X-Org-Id 一律 401，防止「传什么就信什么」。"""
    source = make_draft(org_id="org-b")
    client = make_client("ok")
    response = client.post(
        URL.format(draft_id=source.id),
        json={"operation": "formalize"},
        headers={"X-Agent-Id": "1001", "X-Org-Id": "org-b"},
    )
    assert response.status_code == 401
    assert response.json()["code"] == "CLIENT_ORG_FORBIDDEN"


def test_dev_mode_rejects_unknown_agent(make_client, make_draft):
    """未登记的 agent 不能借开发模式绕过。"""
    source = make_draft()
    client = make_client("ok")
    response = client.post(
        URL.format(draft_id=source.id),
        json={"operation": "formalize"},
        headers={"X-Agent-Id": "9999"},
    )
    assert response.status_code == 401
    assert response.json()["code"] == "UNAUTHORIZED_AGENT"


def test_dev_mode_requires_agent_header(make_client, make_draft):
    source = make_draft()
    client = make_client("ok")
    response = client.post(
        URL.format(draft_id=source.id),
        json={"operation": "formalize"},
    )
    assert response.status_code == 401


def test_signature_mode_requires_gateway_header(make_client, make_draft, monkeypatch):
    """开启签名模式后，只带 X-Agent-Id 不再被接受。"""
    monkeypatch.setenv("GATEWAY_SHARED_SECRET", SECRET)
    source = make_draft()
    client = make_client("ok")
    response = client.post(
        URL.format(draft_id=source.id),
        json={"operation": "formalize"},
        headers={"X-Agent-Id": "1001"},
    )
    assert response.status_code == 401
    assert response.json()["code"] == "MISSING_GATEWAY_AUTH"


def test_valid_signature_accepted(make_client, make_draft, signed_headers):
    source = make_draft()
    client = make_client("ok")
    response = client.post(
        URL.format(draft_id=source.id),
        json={"operation": "formalize"},
        headers=signed_headers(),
    )
    assert response.status_code == 200, response.text


def test_forged_signature_rejected(make_client, make_draft, signed_headers):
    """用错误密钥算出的签名必须被拒。"""
    source = make_draft()
    client = make_client("ok")
    headers = signed_headers()
    headers["X-Gateway-Auth"] = headers["X-Gateway-Auth"][:-8] + "deadbeef"
    response = client.post(
        URL.format(draft_id=source.id),
        json={"operation": "formalize"},
        headers=headers,
    )
    assert response.status_code == 401
    assert response.json()["code"] == "INVALID_GATEWAY_AUTH"


def test_stale_signature_rejected(make_client, make_draft, signed_headers):
    """超出时间窗的重放请求被拒。"""
    source = make_draft()
    client = make_client("ok")
    headers = signed_headers(ts=int(time.time()) - 3600)
    response = client.post(
        URL.format(draft_id=source.id),
        json={"operation": "formalize"},
        headers=headers,
    )
    assert response.status_code == 401
    assert response.json()["code"] == "STALE_GATEWAY_AUTH"


def test_agent_id_cannot_override_signed_identity(make_client, make_draft, signed_headers):
    """签名主体是 1001，但 X-Agent-Id 写成别人 —— 必须拒。"""
    source = make_draft()
    client = make_client("ok")
    headers = signed_headers("1001")
    headers["X-Agent-Id"] = "1002"
    response = client.post(
        URL.format(draft_id=source.id),
        json={"operation": "formalize"},
        headers=headers,
    )
    assert response.status_code == 401
    assert response.json()["code"] == "AGENT_ID_MISMATCH"


def test_cross_org_draft_still_404_with_valid_signature(make_client, make_draft, signed_headers):
    """即使认证通过，也拿不到别的组织的草稿（org 由映射得出，不由请求决定）。"""
    other = make_draft(org_id="org-b")
    client = make_client("ok")
    response = client.post(
        URL.format(draft_id=other.id),
        json={"operation": "formalize"},
        headers=signed_headers("1001"),
    )
    assert response.status_code == 404
    assert response.json()["code"] == "DRAFT_NOT_FOUND"
