"""ORM 模型。

业务表统一列：id(UUID)、org_id、site_id、created_at、created_by、updated_at、deleted_at。
金额一律以「分」存整数（本单不计算金额，仅保留 fee_text 原文引用）。
"""

from __future__ import annotations

import uuid
from datetime import datetime, timezone

from sqlalchemy import DateTime, ForeignKey, Integer, JSON, String, Text
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db import Base

STATUS_PENDING_REVIEW = "pending_review"
STATUS_EFFECTIVE = "effective"
STATUS_REJECTED = "rejected"
REWRITABLE_STATUSES = frozenset({STATUS_PENDING_REVIEW, STATUS_EFFECTIVE})


def _uuid() -> str:
    return str(uuid.uuid4())


def _now() -> datetime:
    return datetime.now(timezone.utc)


class Draft(Base):
    """L2 渠道文案草稿。改写结果总是新建一行，源行不被修改。"""

    __tablename__ = "drafts"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    org_id: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    site_id: Mapped[str] = mapped_column(String(64), nullable=False, default="site-default")
    channel: Mapped[str] = mapped_column(String(64), nullable=False)

    # 源稿任务标识：parent_job_id 指向源任务，便于把改写链路串起来
    job_id: Mapped[str] = mapped_column(String(36), nullable=False, default=_uuid, index=True)
    parent_job_id: Mapped[str | None] = mapped_column(String(36), nullable=True, index=True)

    status: Mapped[str] = mapped_column(String(32), nullable=False, default=STATUS_PENDING_REVIEW)

    content: Mapped[str] = mapped_column(Text, nullable=False, default="")
    content_json: Mapped[dict | None] = mapped_column(JSON, nullable=True)

    # meta 记录事实提取结果、缺失项、重试次数等复核人需要的信息
    meta: Mapped[dict | None] = mapped_column(JSON, nullable=True)

    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now, nullable=False)
    created_by: Mapped[str] = mapped_column(String(64), nullable=False, default="system")
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now, nullable=False)
    deleted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    issues: Mapped[list["LintIssue"]] = relationship(
        back_populates="draft", cascade="all, delete-orphan", lazy="selectin"
    )


class LintIssue(Base):
    """检查问题。FACT_MISMATCH 为 error 级，随草稿入复核队列供人判断。"""

    __tablename__ = "lint_issues"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    org_id: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    site_id: Mapped[str] = mapped_column(String(64), nullable=False, default="site-default")
    draft_id: Mapped[str] = mapped_column(String(36), ForeignKey("drafts.id"), nullable=False, index=True)

    code: Mapped[str] = mapped_column(String(64), nullable=False)
    level: Mapped[str] = mapped_column(String(16), nullable=False, default="error")
    message: Mapped[str] = mapped_column(Text, nullable=False, default="")
    detail: Mapped[dict | None] = mapped_column(JSON, nullable=True)

    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now, nullable=False)
    created_by: Mapped[str] = mapped_column(String(64), nullable=False, default="system")
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now, nullable=False)
    deleted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    draft: Mapped[Draft] = relationship(back_populates="issues")


class RewriteAudit(Base):
    """一次改写尝试的留痕：调用次数、operation、事实比对结果，供复核追溯。"""

    __tablename__ = "rewrite_audits"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    org_id: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    site_id: Mapped[str] = mapped_column(String(64), nullable=False, default="site-default")

    source_draft_id: Mapped[str] = mapped_column(String(36), nullable=False, index=True)
    new_draft_id: Mapped[str | None] = mapped_column(String(36), nullable=True, index=True)
    operation: Mapped[str] = mapped_column(String(32), nullable=False)
    target_path: Mapped[str | None] = mapped_column(String(256), nullable=True)
    target_length: Mapped[int | None] = mapped_column(Integer, nullable=True)

    attempts: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    fact_ok: Mapped[bool] = mapped_column(nullable=False, default=False)
    missing_facts: Mapped[dict | None] = mapped_column(JSON, nullable=True)

    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now, nullable=False)
    created_by: Mapped[str] = mapped_column(String(64), nullable=False, default="system")
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now, nullable=False)
    deleted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
