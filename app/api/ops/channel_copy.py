"""POST /api/ops/channel-copy/{draft_id}/rewrite

身份边界见 app/auth.py：生产走网关签名，接口不接受客户端自带的组织头。
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, Header, Request
from pydantic import BaseModel, ConfigDict, Field, field_validator
from sqlalchemy.orm import Session

from app.auth import AuthError, resolve_principal
from app.db import get_db
from app.models import Draft
from app.services.rewrite import RewriteService

router = APIRouter(prefix="/api/ops/channel-copy", tags=["ops"])


class RewriteRequestBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    operation: str = Field(..., description="formalize / casualize / shorten / expand")
    target_path: str | None = Field(None, description="JSON Pointer，如 /variants/medium")
    target_length: int | None = Field(
        None,
        strict=True,
        description="改写后字符上限，须 ≤ 渠道上限；只接受整数，布尔值不接受",
    )

    @field_validator("target_length", mode="before")
    @classmethod
    def _reject_bool(cls, value):  # noqa: ANN001
        # JSON 的 true/false 是 bool，Pydantic 会把它当 1/0 放进 int 字段。
        # 这里在转换前拦掉，避免 target_length=true 被当成 1 悄悄通过。
        if isinstance(value, bool):
            raise ValueError("target_length 必须是整数，不接受布尔值")
        return value


class RewriteResponseBody(BaseModel):
    draft_id: str
    parent_job_id: str | None
    status: str
    channel: str
    attempts: int
    error_codes: list[str]
    missing_facts: dict[str, list[str]]
    enqueued: bool


def _get_service(request: Request, session: Session) -> RewriteService:
    return RewriteService(
        session=session,
        gateway=request.app.state.gateway,
        queue=request.app.state.queue,
        template=request.app.state.template,
        channel_limits=request.app.state.channel_limits,
    )


@router.post("/{draft_id}/rewrite", response_model=RewriteResponseBody)
def rewrite_channel_copy(
    draft_id: str,
    body: RewriteRequestBody,
    request: Request,
    session: Session = Depends(get_db),
    x_agent_id: str | None = Header(default=None, alias="X-Agent-Id"),
    x_gateway_auth: str | None = Header(default=None, alias="X-Gateway-Auth"),
    x_org_id: str | None = Header(default=None, alias="X-Org-Id"),
) -> RewriteResponseBody:
    principal = resolve_principal(
        agent_header=x_agent_id,
        gateway_auth_header=x_gateway_auth,
        org_header=x_org_id,
    )

    service = _get_service(request, session)
    outcome = service.rewrite(
        org_id=principal.org_id,
        draft_id=draft_id,
        operation=body.operation,
        target_path=body.target_path,
        target_length=body.target_length,
        actor=f"agent:{principal.agent_id}",
    )
    draft: Draft = outcome.draft
    return RewriteResponseBody(
        draft_id=draft.id,
        parent_job_id=draft.parent_job_id,
        status=draft.status,
        channel=draft.channel,
        attempts=outcome.attempts,
        error_codes=outcome.error_codes,
        missing_facts=(draft.meta or {}).get("missing_facts", {}),
        enqueued=True,
    )
