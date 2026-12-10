"""请求体边界：布尔值、类型错误、以及校验错误响应必须可序列化。

这两处曾经是真缺陷：
1. `target_length: true` 被 Pydantic 当成 1 悄悄放行（返回 200）；
2. 校验失败时把 `exc.errors()` 原样塞进响应，其中 ctx.error 是异常对象，
   导致 JSON 序列化失败，最终返回 500 而不是 422。
"""

from __future__ import annotations

import pytest

URL = "/api/ops/channel-copy/{draft_id}/rewrite"
HEADERS = {"X-Agent-Id": "1001"}


@pytest.mark.parametrize("value", [True, False])
def test_bool_target_length_rejected(make_client, make_draft, value):
    """JSON 的 true/false 不能当成 1/0 通过。"""
    source = make_draft(channel="community")
    client = make_client("ok")

    response = client.post(
        URL.format(draft_id=source.id),
        json={"operation": "shorten", "target_length": value},
        headers=HEADERS,
    )

    assert response.status_code == 422, response.text
    assert response.json()["code"] == "INVALID_REQUEST"


@pytest.mark.parametrize("value", [0, -1, -999])
def test_non_positive_target_length_rejected(make_client, make_draft, value):
    source = make_draft(channel="community")
    client = make_client("ok")

    response = client.post(
        URL.format(draft_id=source.id),
        json={"operation": "shorten", "target_length": value},
        headers=HEADERS,
    )

    assert response.status_code == 422
    assert response.json()["code"] == "INVALID_TARGET_LENGTH"


def test_validation_error_response_is_serializable(make_client, make_draft):
    """校验错误必须返回可解析的 JSON，不能因为序列化失败变成 500。"""
    source = make_draft()
    client = make_client("ok")

    response = client.post(
        URL.format(draft_id=source.id),
        json={"operation": "shorten", "target_length": True},
        headers=HEADERS,
    )

    assert response.status_code == 422
    body = response.json()  # 不能抛异常
    assert body["code"] == "INVALID_REQUEST"
    assert isinstance(body["detail"], list) and body["detail"]
    for item in body["detail"]:
        assert set(item) == {"loc", "type", "msg"}
        assert all(isinstance(v, (str, list)) for v in item.values())


def test_extra_field_rejected(make_client, make_draft):
    """extra=forbid：多余字段应 422，而不是被静默忽略。"""
    source = make_draft()
    client = make_client("ok")

    response = client.post(
        URL.format(draft_id=source.id),
        json={"operation": "shorten", "unexpected": "x"},
        headers=HEADERS,
    )

    assert response.status_code == 422
    assert response.json()["code"] == "INVALID_REQUEST"


def test_missing_operation_rejected(make_client, make_draft):
    source = make_draft()
    client = make_client("ok")

    response = client.post(
        URL.format(draft_id=source.id),
        json={"target_length": 100},
        headers=HEADERS,
    )

    assert response.status_code == 422
    assert response.json()["code"] == "INVALID_REQUEST"
