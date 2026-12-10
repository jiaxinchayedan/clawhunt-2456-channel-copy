"""网关信任边界。

本接口的身份不能由调用方自己声明 —— 否则任何人伪造一个 Agent 标识
就能读别的组织的草稿。正确模型是：**网关认证后注入身份，接口只信任网关**。

两种部署形态：

1. `GATEWAY_SHARED_SECRET` 已配置（生产推荐）：
   网关与接口共享密钥，网关对每次请求下发
   `X-Gateway-Auth: <agent_id>:<unix_ts>:<hex_hmac_sha256(secret, agent_id:unix_ts)>`。
   接口校验签名与时间窗（默认 300 秒），任一不符返回 401。客户端即使伪造
   `X-Agent-Id` 也拿不到签名，无法越权。

2. 未配置密钥（仅本地开发 / 桩演示）：
   直接读 `X-Agent-Id`，但启动时打警告，且**必须**把服务放在不可信网络之外。
   `AGENT_ORG_MAP` 未登记的 agent 一律 401。

另外接口会拒绝携带 `X-Org-Id` 的请求：组织只能由服务端映射得出，
不允许客户端指定，避免出现「传什么就信什么」的通道。
"""

from __future__ import annotations

import hashlib
import hmac
import os
import time
from dataclasses import dataclass

from app.config import is_dev_env, org_for_agent

DEFAULT_MAX_SKEW_SECONDS = 300
TIMESTAMP_SKEW_ENV = "GATEWAY_MAX_SKEW_SECONDS"
SECRET_ENV = "GATEWAY_SHARED_SECRET"


class AuthError(Exception):
    """认证失败。调用方统一映射为 401。"""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


@dataclass(frozen=True)
class Principal:
    agent_id: str
    org_id: str
    authenticated_by: str  # "gateway_signature" | "dev_header"


def _secret() -> str | None:
    value = (os.environ.get(SECRET_ENV) or "").strip()
    return value or None


def _max_skew() -> int:
    raw = (os.environ.get(TIMESTAMP_SKEW_ENV) or "").strip()
    if not raw:
        return DEFAULT_MAX_SKEW_SECONDS
    try:
        value = int(raw)
    except ValueError as exc:
        raise AuthError("AUTH_MISCONFIGURED", f"{TIMESTAMP_SKEW_ENV} 必须是整数") from exc
    if value <= 0:
        raise AuthError("AUTH_MISCONFIGURED", f"{TIMESTAMP_SKEW_ENV} 必须为正数")
    return value


def sign(secret: str, agent_id: str, timestamp: int) -> str:
    """生成网关签名。测试与网关侧共用同一实现，避免两边算法漂移。"""
    message = f"{agent_id}:{timestamp}".encode("utf-8")
    return hmac.new(secret.encode("utf-8"), message, hashlib.sha256).hexdigest()


def _verify_signature(header: str, now: int | None = None) -> str:
    parts = (header or "").split(":")
    if len(parts) != 3:
        raise AuthError("INVALID_GATEWAY_AUTH", "X-Gateway-Auth 格式应为 <agent_id>:<ts>:<sig>")
    agent_id, raw_ts, provided_sig = parts
    if not agent_id:
        raise AuthError("INVALID_GATEWAY_AUTH", "X-Gateway-Auth 缺少 agent_id")
    try:
        timestamp = int(raw_ts)
    except ValueError as exc:
        raise AuthError("INVALID_GATEWAY_AUTH", "X-Gateway-Auth 时间戳必须是整数") from exc

    secret = _secret()
    if not secret:
        raise AuthError("AUTH_MISCONFIGURED", "未配置 GATEWAY_SHARED_SECRET，无法校验网关签名")

    current = int(time.time()) if now is None else now
    if abs(current - timestamp) > _max_skew():
        raise AuthError(
            "STALE_GATEWAY_AUTH",
            f"X-Gateway-Auth 时间戳超出允许窗口（±{_max_skew()} 秒）",
        )

    expected = sign(secret, agent_id, timestamp)
    # hmac.compare_digest 是常量时间比较，避免通过响应耗时逐字节猜测签名
    if not hmac.compare_digest(expected, provided_sig.strip().lower()):
        raise AuthError("INVALID_GATEWAY_AUTH", "X-Gateway-Auth 签名不匹配")
    return agent_id


def resolve_principal(
    *,
    agent_header: str | None,
    gateway_auth_header: str | None,
    org_header: str | None,
    now: int | None = None,
) -> Principal:
    """把请求头解析成可信主体。

    顺序：先拒绝客户端自带的 org 头，再按是否配置密钥决定走签名还是开发模式。
    """
    # 用 is not None 而非真值判断：空串同样是「客户端试图指定组织」，
    # 不能让 `X-Org-Id: ""` 悄悄绕过这条限制。
    if org_header is not None:
        # 组织只能由服务端映射，客户端不得指定
        raise AuthError(
            "CLIENT_ORG_FORBIDDEN",
            "不接受客户端指定组织；组织由网关注入的身份映射得出",
        )

    if _secret():
        if not gateway_auth_header:
            raise AuthError(
                "MISSING_GATEWAY_AUTH",
                "已启用网关签名校验，缺少 X-Gateway-Auth",
            )
        agent_id = _verify_signature(gateway_auth_header, now=now)
        if agent_header and agent_header.strip() != agent_id:
            # 签名里的身份与 X-Agent-Id 不一致，说明有人试图改写身份
            raise AuthError(
                "AGENT_ID_MISMATCH",
                "X-Agent-Id 与网关签名中的身份不一致",
            )
        authenticated_by = "gateway_signature"
    else:
        # 未配置密钥 = 明文信任 X-Agent-Id。生产环境必须 fail-closed，
        # 否则任何人带一个 agent 标识就能读写该组织的草稿。
        if not is_dev_env():
            raise AuthError(
                "AUTH_MISCONFIGURED",
                "非开发环境未配置 GATEWAY_SHARED_SECRET，拒绝明文身份；"
                "请配置密钥后由网关注入 X-Gateway-Auth",
            )
        if not agent_header or not agent_header.strip():
            raise AuthError("UNAUTHORIZED_AGENT", "缺少 X-Agent-Id")
        agent_id = agent_header.strip()
        authenticated_by = "dev_header"

    org_id = org_for_agent(agent_id)
    if not org_id:
        raise AuthError("UNAUTHORIZED_AGENT", f"未登记的 agent：{agent_id}")
    return Principal(agent_id=agent_id, org_id=org_id, authenticated_by=authenticated_by)
