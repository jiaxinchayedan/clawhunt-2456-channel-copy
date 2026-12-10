"""审核发现的两处 500 / 绕过缺陷的回归用例。"""

from __future__ import annotations

import pytest

from app.auth import AuthError, resolve_principal

URL = "/api/ops/channel-copy/{draft_id}/rewrite"
HEADERS = {"X-Agent-Id": "1001"}


# ---------------------------------------------------------------- B3 数组 target_path


def test_array_target_path_returns_422_not_500(make_client, make_draft):
    """target_path 指向数组元素应 422，不能 500。"""
    source = make_draft(
        content_json={"variants": {"list": ["活动时间：2026-03-18 14:30。报名 {{signup_link}}。"]}}
    )
    client = make_client("ok")

    response = client.post(
        URL.format(draft_id=source.id),
        json={"operation": "shorten", "target_path": "/variants/list/0"},
        headers=HEADERS,
    )

    assert response.status_code == 422, response.text
    assert response.json()["code"] == "INVALID_TARGET_PATH"


def test_array_target_path_has_no_model_side_effect(make_client, make_draft):
    """数组元素路径必须在调模型之前就被拒绝，不能先调模型再 500。"""
    source = make_draft(
        content_json={"variants": {"list": ["活动时间：2026-03-18 14:30。报名 {{signup_link}}。"]}}
    )
    client = make_client("ok")

    client.post(
        URL.format(draft_id=source.id),
        json={"operation": "shorten", "target_path": "/variants/list/0"},
        headers=HEADERS,
    )

    assert client.app.state.gateway.call_count == 0, "不得在失败路径上调用模型"


def test_writable_object_path_still_ok(make_client, make_draft):
    """对象字段路径仍应正常改写。"""
    source = make_draft(
        content_json={
            "variants": {"medium": "活动时间：2026-03-18 14:30。报名 {{signup_link}}。"}
        }
    )
    client = make_client("ok")

    response = client.post(
        URL.format(draft_id=source.id),
        json={"operation": "shorten", "target_path": "/variants/medium"},
        headers=HEADERS,
    )

    assert response.status_code == 200, response.text


# ---------------------------------------------------------------- I5 生产未配密钥


def test_production_without_secret_fails_closed(monkeypatch):
    """生产环境未配密钥必须拒绝明文身份，不能静默降级。"""
    monkeypatch.delenv("GATEWAY_SHARED_SECRET", raising=False)
    monkeypatch.setenv("APP_ENV", "production")

    with pytest.raises(AuthError) as exc:
        resolve_principal(agent_header="1001", gateway_auth_header=None, org_header=None)
    assert exc.value.code == "AUTH_MISCONFIGURED"


def test_dev_env_without_secret_allowed(monkeypatch):
    """本地/开发环境允许明文身份，便于跑通。"""
    monkeypatch.delenv("GATEWAY_SHARED_SECRET", raising=False)
    monkeypatch.setenv("APP_ENV", "local")

    principal = resolve_principal(
        agent_header="1001", gateway_auth_header=None, org_header=None
    )
    assert principal.authenticated_by == "dev_header"


# ---------------------------------------------------------------- I6 空 X-Org-Id


@pytest.mark.parametrize("org_header", ["", "org-b", " "])
def test_any_org_header_rejected(monkeypatch, org_header):
    """只要带了 X-Org-Id（含空串），一律拒绝。"""
    monkeypatch.delenv("GATEWAY_SHARED_SECRET", raising=False)
    monkeypatch.setenv("APP_ENV", "local")

    with pytest.raises(AuthError) as exc:
        resolve_principal(
            agent_header="1001", gateway_auth_header=None, org_header=org_header
        )
    assert exc.value.code == "CLIENT_ORG_FORBIDDEN"


def test_no_org_header_passes(monkeypatch):
    """完全不传 X-Org-Id 才放行。"""
    monkeypatch.delenv("GATEWAY_SHARED_SECRET", raising=False)
    monkeypatch.setenv("APP_ENV", "local")

    principal = resolve_principal(
        agent_header="1001", gateway_auth_header=None, org_header=None
    )
    assert principal.org_id == "org-a"


# ---------------------------------------------------------------- 环境判定边界


@pytest.mark.parametrize("env", ["local", "dev", "test", "docker", "demo"])
def test_dev_like_envs_allowed_without_secret(monkeypatch, env):
    """演示/开发类环境（含仓库自带的 docker compose）允许明文身份。"""
    monkeypatch.delenv("GATEWAY_SHARED_SECRET", raising=False)
    monkeypatch.setenv("APP_ENV", env)

    principal = resolve_principal(
        agent_header="1001", gateway_auth_header=None, org_header=None
    )
    assert principal.authenticated_by == "dev_header"


@pytest.mark.parametrize("env", ["production", "prod", "staging"])
def test_non_dev_envs_fail_closed(monkeypatch, env):
    """非开发环境未配密钥必须 fail-closed。"""
    monkeypatch.delenv("GATEWAY_SHARED_SECRET", raising=False)
    monkeypatch.setenv("APP_ENV", env)

    with pytest.raises(AuthError) as exc:
        resolve_principal(agent_header="1001", gateway_auth_header=None, org_header=None)
    assert exc.value.code == "AUTH_MISCONFIGURED"
