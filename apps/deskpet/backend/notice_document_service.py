"""Turn a notice's local text and OCR evidence into a reviewable checklist."""

from __future__ import annotations

import json
import logging
import re
from collections import defaultdict
from dataclasses import replace
from textwrap import wrap
from typing import BinaryIO, Iterator, Literal

from anyio import CancelScope
from starlette.concurrency import iterate_in_threadpool, run_in_threadpool

from apps.deskpet.backend import clock, notice_rules
from apps.deskpet.backend.models import ChecklistItem, NoticeParseResult
from apps.deskpet.backend.notice_actions import cancellation_identity, cancellation_keys
from apps.deskpet.backend.notice_document_agent import (
    DocumentCandidate,
    ReviewedCandidate,
    extract_document_tasks,
    merge_document_locally,
    reconcile_tasks,
)
from apps.deskpet.backend.notice_documents import DocumentPage, DocumentReadError, read_document
from apps.deskpet.backend.schemas import NoticeParseResponse

logger = logging.getLogger(__name__)

DocumentMode = Literal["standard", "agent"]


def _append_block(items: list[DocumentCandidate], text: str, source: str, *, ocr: bool = False) -> None:
    if not text.strip() or (ocr and all(len(line.strip()) < 2 for line in text.splitlines())):
        return
    items.append(DocumentCandidate(str(len(items) + 1), text, "other", source, text, ocr=ocr))


def _append_evidence(items: list[DocumentCandidate], text: str, source: str, *, ocr: bool = False) -> None:
    for passage in wrap(text.strip(), width=4000, replace_whitespace=False, break_on_hyphens=False):
        items.append(DocumentCandidate(
            id=str(len(items) + 1), text=passage, category="other", source=source,
            evidence=passage, ocr=ocr,
        ))


def _checklist(items: list[ReviewedCandidate]) -> NoticeParseResult:
    checklist = [ChecklistItem(
        text=item.candidate.text, category=item.candidate.category, source=item.candidate.source,
        sources=list(dict.fromkeys(entry.source for entry in item.sources)),
        needs_review=item.needs_review, deadline_hint=item.deadline,
        time_hint=item.time_hint,
    ) for item in items]
    summary = "、".join(item.text for item in checklist[:3])
    if len(checklist) > 3:
        summary += f" 等 {len(checklist)} 条"
    return NoticeParseResult(items=checklist, summary=summary)


async def _finish_notice(blocks: list[DocumentCandidate], mode: DocumentMode, agent_enabled: bool,
                         warnings: list[str], timing_notes: dict[str, list[DocumentCandidate]]) -> NoticeParseResponse:
    if not blocks:
        return NoticeParseResponse(data=_checklist([]), mode="rules", warnings=[*warnings, "没有读到可拆解的文字。"])

    anchors = set().union(*(notice_rules.publication_dates(block.text) for block in blocks))
    published = next(iter(anchors)) if len(anchors) == 1 else None
    if mode == "agent" and not agent_enabled:
        reason = "Agent 模式未开启，已使用本地规则"
        review = None
    else:
        evidence: list[DocumentCandidate] = []
        for block in blocks:
            _append_evidence(evidence, block.text, block.source, ocr=block.ocr)
        route = "notice/document/agent-review" if mode == "agent" else "notice/document/parse"
        review = await extract_document_tasks(evidence, now_iso=clock.to_iso(clock.real_now()), route=route)
        reason = review.degrade_reason
    used_model = bool(review and review.used_agent)
    candidates = []
    for block in blocks:
        cancelled = cancellation_keys(block.text)
        if cancelled:
            candidates = [candidate for candidate in candidates if cancellation_identity(candidate.text) not in cancelled]
        notes = timing_notes.get(block.source)
        text = "\n".join([block.text, *(note.text for note in notes)]) if notes else block.text
        for index, item in enumerate(notice_rules.parse_notice_by_rules(text, reference_date=published).items, start=1):
            title = item.text
            if block.ocr:
                title = re.sub(r"^去.{1,8}乘生(火?车)$", r"乘\1（站点请核对原图）", title)
            candidates.append(DocumentCandidate(f"{block.id}.{index}", title, item.category,
                                                block.source, item.action_evidence or item.text, item.deadline_hint,
                                                block.ocr, item.time_hint, item.needs_review))
            if notes and item.action_evidence and item.action_evidence.endswith(notes[-1].text.rstrip("。；;")):
                action = candidates[-1]
                candidates.extend(replace(action, id=f"{note.id}.time", source=note.source) for note in notes)
    local_items = merge_document_locally(candidates)
    if used_model:
        items, restored = reconcile_tasks(review.items, local_items, blocks)
        if restored:
            warnings.append(f"规则补回 {restored} 项模型未覆盖的事项，请核对原文。")
    else:
        items = local_items
    if any(item.deadline_conflict for item in items):
        warnings.append("有重复事项的截止时间不一致，请对照原文核对。")
    if review:
        warnings.extend(review.warnings)
    result_mode = ("agent" if mode == "agent" else "model") if used_model else "rules"
    return NoticeParseResponse(data=_checklist(items), mode=result_mode,
                               degraded=bool(reason), degrade_reason=reason, warnings=warnings)


async def review_pasted_notice(text: str, *, agent_enabled: bool) -> NoticeParseResponse:
    blocks: list[DocumentCandidate] = []
    _append_block(blocks, text, "粘贴文本")
    return await _finish_notice(blocks, "agent", agent_enabled, [], {})


def _pages(file: BinaryIO, filename: str) -> Iterator[tuple[int, DocumentPage | None]]:
    with read_document(file, filename) as (total, entries):
        yield total, None
        for entry in entries:
            yield total, entry


def _line(event_type: str, **data) -> str:
    return json.dumps({"type": event_type, **data}, ensure_ascii=False) + "\n"


async def document_events(file: BinaryIO, filename: str, mode: DocumentMode, *, agent_enabled: bool):
    blocks: list[DocumentCandidate] = []
    timing_notes: dict[str, list[DocumentCandidate]] = defaultdict(list)
    warning_locations: dict[str, list[str]] = defaultdict(list)
    processed = total = 0
    pages = _pages(file, filename)
    try:
        async for total, page in iterate_in_threadpool(pages):
            if page is None:
                yield _line("progress", stage="extract", processed=0, total=total)
                continue
            _append_block(blocks, page.text, page.location)
            if page.timing_for:
                timing_notes[page.timing_for].append(blocks[-1])
            _append_block(blocks, page.ocr_text, f"{page.location} · 图片", ocr=True)
            for warning in set(page.warnings):
                warning_locations[warning].append(page.location)
            processed += 1
            yield _line("progress", stage="extract", processed=processed, total=total, location=page.location)

        warnings = []
        for warning, locations in warning_locations.items():
            affected = "、".join(locations[:3])
            if len(locations) > 3:
                affected += f"等 {len(locations)} 处"
            warnings.append(f"{affected}：{warning}")

        yield _line("progress", stage="review", processed=processed, total=total)
        result = await _finish_notice(blocks, mode, agent_enabled, warnings, timing_notes)
        yield _line("result", **result.model_dump(mode="json"))
    except DocumentReadError as exc:
        yield _line("error", message=str(exc))
    except Exception:
        logger.exception("Notice document processing failed")
        yield _line("error", message="文档处理失败，请确认文件完整后重试。")
    finally:
        with CancelScope(shield=True):
            await run_in_threadpool(pages.close)
            file.close()
