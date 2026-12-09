"""POST /api/ops/channel-copy/{draft_id}/rewrite

身份：`X-Agent-Id` 请求头映射到 org_id（见 app/config.py 的 AGENT_ORG_MAP）。
跨 org 访问一律按 404 处理，不暴露其他组织草稿是否存在。
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, Header, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.orm import Session

from app.config import org_for_agent
from app.db import get_db
from app.models import Draft
from app.services.rewrite import RewriteError, RewriteService

router = APIRouter(prefix="/api/ops/channel-copy", tags=["ops"])


class RewriteRequestBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    operation: str = Field(..., description="formalize / casualize / shorten / expand")
    target_path: str | None = Field(None, description="JSON Pointer，如 /variants/medium")
    target_length: int | None = Field(None, description="改写后字符上限，须 ≤ 渠道上限")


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


def _agent_org(x_agent_id: str | None) -> str:
    org = org_for_agent(x_agent_id)
    if not org:
        raise RewriteError(401, "UNAUTHORIZED_AGENT", "缺少或未登记 X-Agent-Id")
    return org


@router.post("/{draft_id}/rewrite", response_model=RewriteResponseBody)
def rewrite_channel_copy(
    draft_id: str,
    body: RewriteRequestBody,
    request: Request,
    session: Session = Depends(get_db),
    x_agent_id: str | None = Header(default=None, alias="X-Agent-Id"),
) -> RewriteResponseBody:
    org_id = _agent_org(x_agent_id)
    service = _get_service(request, session)
    outcome = service.rewrite(
        org_id=org_id,
        draft_id=draft_id,
        operation=body.operation,
        target_path=body.target_path,
        target_length=body.target_length,
        actor=f"agent:{x_agent_id}",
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
