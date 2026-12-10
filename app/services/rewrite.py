"""渠道文案改写服务。

一次改写 = 校验 → 取源稿 → 渲染提示词 → 调模型 → 事实校验 →（必要时重试一次）
→ 新建 L2 草稿 → 入复核队列。源草稿全程只读。

校验顺序固定为 404 → 409 → 422 → 调模型，避免把状态错误和参数错误混在一起，
也让调用方拿到稳定的错误码。
"""

from __future__ import annotations

import copy
import uuid
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.contract import (
    ISSUE_FACT_MISMATCH,
    ISSUE_LEVEL_ERROR,
    ISSUE_LEVEL_WARNING,
    ISSUE_TARGET_LENGTH_EXCEEDED,
    OPERATIONS,
    TEMPLATE_RELATIVE_PATH,
    ErrorCode,
)
from app.models import (
    STATUS_PENDING_REVIEW,
    REWRITABLE_STATUSES,
    Draft,
    LintIssue,
    RewriteAudit,
)
from app.services import json_pointer
from app.services.fact_check import check_facts, extract_facts
from app.services.prompt_loader import (
    PromptTemplate,
    length_hint,
    operation_hint,
)
from stubs.model_gateway import ModelGatewayError, ModelGateway, RewriteRequest
from stubs.review_queue import QueueItem, ReviewQueueStub


class RewriteError(Exception):
    """带 HTTP 语义的业务错误。"""

    def __init__(self, status_code: int, code: ErrorCode | str, message: str) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.code = code.value if isinstance(code, ErrorCode) else code
        self.message = message


@dataclass
class RewriteOutcome:
    draft: Draft
    audit: RewriteAudit
    queue_item: QueueItem
    attempts: int
    error_codes: list[str]


def _now() -> datetime:
    return datetime.now(timezone.utc)


class RewriteService:
    def __init__(
        self,
        session: Session,
        gateway: ModelGateway,
        queue: ReviewQueueStub,
        template: PromptTemplate,
        channel_limits: dict[str, int],
    ) -> None:
        self.session = session
        self.gateway = gateway
        self.queue = queue
        self.template = template
        self.channel_limits = channel_limits

    # ------------------------------------------------------------ 主流程

    def rewrite(
        self,
        *,
        org_id: str,
        draft_id: str,
        operation: str,
        target_path: str | None,
        target_length: int | None,
        actor: str,
    ) -> RewriteOutcome:
        source = self._load_source(org_id, draft_id)
        self._ensure_rewritable(source)
        resolved_path, working_text, channel_limit = self._validate_request(
            source, operation, target_path, target_length
        )

        limit = channel_limit if target_length is None else min(target_length, channel_limit)
        # 按 target_path 局部改写时，只以被改写节点的文本为准取事实；
        # 否则整份 content_json 的结构化 date/time 会被当成「必须出现在节点里」，
        # 而节点本来就不含它们，导致 100% 误报 FACT_MISMATCH。
        facts_source = None if resolved_path else source.content_json
        facts = extract_facts(working_text, facts_source)

        attempts = 0
        fact_result = None
        rewritten = ""
        while attempts < 2:
            attempts += 1
            rewritten = self._call_model(
                operation=operation,
                text=working_text,
                facts=facts,
                target_length=limit,
                attempt=attempts,
            )
            fact_result = check_facts(facts, rewritten, None, operation)
            if fact_result.ok:
                break

        assert fact_result is not None
        # 长度兜底：桩会自己裁剪，但真实网关不保证遵守 target_length。
        # 超限则截断，并记一条 warning 级问题，避免把超长文案落库后才发现。
        length_issue = None
        if limit is not None and len(rewritten) > limit:
            length_issue = {
                "code": ISSUE_TARGET_LENGTH_EXCEEDED,
                "returned": len(rewritten),
                "limit": limit,
            }
            rewritten = rewritten[:limit]
        new_draft = self._create_draft(
            source=source,
            operation=operation,
            target_path=resolved_path,
            rewritten=rewritten,
            facts=facts,
            fact_ok=fact_result.ok,
            missing=fact_result.missing,
            attempts=attempts,
            actor=actor,
        )

        error_codes: list[str] = []
        if not fact_result.ok:
            error_codes.append(ISSUE_FACT_MISMATCH)
            self.session.add(
                LintIssue(
                    org_id=org_id,
                    site_id=source.site_id,
                    draft_id=new_draft.id,
                    code=ISSUE_FACT_MISMATCH,
                    level=ISSUE_LEVEL_ERROR,
                    message="改写结果未保留源稿事实，需人工复核",
                    detail={"missing_facts": fact_result.missing, "attempts": attempts},
                    created_by=actor,
                )
            )

        if length_issue is not None:
            self.session.add(
                LintIssue(
                    org_id=org_id,
                    site_id=source.site_id,
                    draft_id=new_draft.id,
                    code=ISSUE_TARGET_LENGTH_EXCEEDED,
                    level=ISSUE_LEVEL_WARNING,
                    message=(
                        f"模型返回 {length_issue['returned']} 字符，超过上限 "
                        f"{length_issue['limit']}，已截断"
                    ),
                    detail=length_issue,
                    created_by=actor,
                )
            )

        audit = RewriteAudit(
            org_id=org_id,
            site_id=source.site_id,
            source_draft_id=source.id,
            new_draft_id=new_draft.id,
            operation=operation,
            target_path=resolved_path,
            target_length=target_length,
            attempts=attempts,
            fact_ok=fact_result.ok,
            missing_facts=fact_result.missing,
            created_by=actor,
        )
        self.session.add(audit)

        # 先提交，再入队：队列里绝不能出现指向「未落库草稿」的任务。
        # 若提交失败，异常向上抛出，此时尚未入队，不会留下孤儿任务。
        self.session.commit()
        self.session.refresh(new_draft)

        queue_item = self.queue.enqueue(
            QueueItem(
                source_draft_id=source.id,
                parent_job_id=source.job_id,
                new_draft_id=new_draft.id,
                org_id=org_id,
                channel=source.channel,
                status=new_draft.status,
                operation=operation,
                error_codes=list(error_codes),
                missing_facts=fact_result.missing,
            )
        )

        return RewriteOutcome(
            draft=new_draft,
            audit=audit,
            queue_item=queue_item,
            attempts=attempts,
            error_codes=error_codes,
        )

    # ------------------------------------------------------------ 校验

    def _load_source(self, org_id: str, draft_id: str) -> Draft:
        stmt = select(Draft).where(
            Draft.id == draft_id,
            Draft.org_id == org_id,
            Draft.deleted_at.is_(None),
        )
        draft = self.session.execute(stmt).scalar_one_or_none()
        if draft is None:
            raise RewriteError(404, ErrorCode.DRAFT_NOT_FOUND, "草稿不存在或不属于当前组织")
        return draft

    def _ensure_rewritable(self, source: Draft) -> None:
        if source.status not in REWRITABLE_STATUSES:
            raise RewriteError(
                409,
                ErrorCode.DRAFT_NOT_REWRITABLE,
                f"源草稿状态为 {source.status}，仅 pending_review / effective 可改写",
            )

    def _validate_request(
        self,
        source: Draft,
        operation: str,
        target_path: str | None,
        target_length: int | None,
    ) -> tuple[str | None, str, int]:
        if operation not in OPERATIONS:
            raise RewriteError(
                422, ErrorCode.INVALID_OPERATION, f"operation 必须是 {list(OPERATIONS)} 之一"
            )

        limit = self.channel_limits.get(source.channel)
        if limit is None:
            raise RewriteError(
                422,
                ErrorCode.CHANNEL_NOT_CONFIGURED,
                f"渠道 {source.channel} 未配置字数上限",
            )

        if target_length is not None:
            # bool 是 int 的子类，True 会被当成 1 悄悄放行；必须显式排除
            if isinstance(target_length, bool) or not isinstance(target_length, int):
                raise RewriteError(
                    422, ErrorCode.INVALID_TARGET_LENGTH, "target_length 必须是正整数"
                )
            if target_length <= 0:
                raise RewriteError(
                    422, ErrorCode.INVALID_TARGET_LENGTH, "target_length 必须是正整数"
                )
            if target_length > limit:
                raise RewriteError(
                    422,
                    ErrorCode.TARGET_LENGTH_EXCEEDED,
                    f"target_length={target_length} 超过渠道 {source.channel} 上限 {limit}",
                )

        working_text = source.content
        resolved_path: str | None = None
        if target_path is not None:
            document = source.content_json
            if not isinstance(document, dict):
                raise RewriteError(
                    422,
                    ErrorCode.INVALID_TARGET_PATH,
                    "源草稿缺少 content_json，无法按 target_path 定位",
                )
            try:
                node = json_pointer.resolve(document, target_path)
            except json_pointer.PointerError as exc:
                raise RewriteError(422, ErrorCode.INVALID_TARGET_PATH, str(exc)) from exc
            if not isinstance(node, str):
                raise RewriteError(
                    422, ErrorCode.INVALID_TARGET_PATH, f"{target_path} 指向的不是文本节点"
                )
            # 在调用模型之前先试写一次，确认该路径真的可写。
            # 否则数组元素（如 /variants/list/0）能通过读取校验，
            # 却在落库阶段抛 PointerError，变成 500 且模型已被调用（有副作用）。
            probe = copy.deepcopy(document)
            try:
                json_pointer.set_value(probe, target_path, node)
            except json_pointer.PointerError as exc:
                raise RewriteError(
                    422,
                    ErrorCode.INVALID_TARGET_PATH,
                    f"{target_path} 不可写入（仅支持对象字段，不支持数组元素）：{exc}",
                ) from exc
            resolved_path = target_path
            working_text = node

        return resolved_path, working_text, limit

    # ------------------------------------------------------------ 模型与产物

    def _call_model(
        self,
        *,
        operation: str,
        text: str,
        facts: dict[str, list[str]],
        target_length: int,
        attempt: int,
    ) -> str:
        request = RewriteRequest(
            operation=operation,
            source_text=text,
            target_path=None,
            target_length=target_length,
            feature_code=self.template.feature_code,
            template_version=self.template.version,
            attempt=attempt,
        )
        # 渲染一次提示词，确保模板变量齐备；真实网关实现会把 prompt 一起发出
        self.template.render(
            {
                "operation": operation,
                "operation_hint": operation_hint(operation),
                "target_length_hint": length_hint(target_length),
                "source_text": text,
                "facts_block": _facts_block(facts),
            }
        )
        try:
            result = self.gateway.rewrite(request)
        except ModelGatewayError as exc:
            raise RewriteError(502, ErrorCode.MODEL_GATEWAY_ERROR, str(exc)) from exc
        return result.text

    def _create_draft(
        self,
        *,
        source: Draft,
        operation: str,
        target_path: str | None,
        rewritten: str,
        facts: dict[str, list[str]],
        fact_ok: bool,
        missing: dict[str, list[str]],
        attempts: int,
        actor: str,
    ) -> Draft:
        content_json = copy.deepcopy(source.content_json) if source.content_json else None
        if target_path and isinstance(content_json, dict):
            json_pointer.set_value(content_json, target_path, rewritten)

        meta: dict[str, Any] = {
            "source_draft_id": source.id,
            "operation": operation,
            "target_path": target_path,
            "attempts": attempts,
            "fact_ok": fact_ok,
            "facts": facts,
            "missing_facts": missing,
            "template": {
                "feature_code": self.template.feature_code,
                "version": self.template.version,
            },
        }

        draft = Draft(
            org_id=source.org_id,
            site_id=source.site_id,
            channel=source.channel,
            job_id=str(uuid.uuid4()),
            parent_job_id=source.job_id,
            status=STATUS_PENDING_REVIEW,
            content=rewritten if target_path is None else (source.content or ""),
            content_json=content_json,
            meta=meta,
            created_by=actor,
        )
        self.session.add(draft)
        self.session.flush()
        return draft


def _facts_block(facts: dict[str, list[str]]) -> str:
    lines: list[str] = []
    labels = {
        "date": "日期",
        "time": "时间",
        "venue": "场地",
        "fee_text": "费用原文",
        "signup_link": "报名占位符",
        "guests": "嘉宾",
    }
    for key, label in labels.items():
        values = facts.get(key) or []
        rendered = "、".join(values) if values else "（源稿未提供）"
        lines.append(f"- {label}：{rendered}")
    return "\n".join(lines)


def build_service(
    session: Session,
    gateway: ModelGateway,
    queue: ReviewQueueStub,
    *,
    prompts_dir: Path,
    channel_limits: dict[str, int],
) -> RewriteService:
    from app.contract import FEATURE_CODE

    template = load_template_checked(prompts_dir, FEATURE_CODE)
    return RewriteService(
        session=session,
        gateway=gateway,
        queue=queue,
        template=template,
        channel_limits=channel_limits,
    )


def load_template_checked(prompts_dir: Path, feature_code: str) -> PromptTemplate:
    from app.services.prompt_loader import load_template

    return load_template(Path(prompts_dir) / TEMPLATE_RELATIVE_PATH, feature_code)
