"""Turn a notice's local text and OCR evidence into a reviewable checklist."""

from __future__ import annotations

import json
import logging
import re
from collections import OrderedDict, defaultdict
from time import monotonic
from threading import Lock
from dataclasses import replace
from textwrap import wrap
from typing import BinaryIO, Iterator, Literal

from anyio import CancelScope
from starlette.concurrency import iterate_in_threadpool, run_in_threadpool

from apps.deskpet.backend import clock, notice_rules
from apps.deskpet.backend.models import ChecklistItem, NoticeParseResult
from apps.deskpet.backend.notice_actions import cancellation_identity, cancellation_keys
from apps.deskpet.backend.notice_records import collect_records
from apps.deskpet.backend.notice_document_agent import (
    DocumentCandidate,
    ReviewedCandidate,
    _text_key,
    adjacent_requests,
    contiguous_text,
    document_references,
    extract_document_tasks,
    merge_document_locally,
    reconcile_tasks,
)
from apps.deskpet.backend.notice_layout import read_layout
from apps.deskpet.backend.notice_projection import project
from apps.deskpet.backend.notice_documents import DocumentPage, DocumentReadError, PixelCache, read_document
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
        time_hint=item.time_hint, action_evidence=item.candidate.evidence[:240],
    ) for item in items]
    summary = "、".join(item.text for item in checklist[:3])
    if len(checklist) > 3:
        summary += f" 等 {len(checklist)} 条"
    return NoticeParseResult(items=checklist, summary=summary)


def _link_neighbors(blocks, candidates):
    """Attach only adjacent, object-specific continuations. Preserve both citations."""
    absorbed = set()
    by_source = defaultdict(list)
    for index, item in enumerate(candidates):
        by_source[item.source].append(index)
    for left, right in zip(blocks, blocks[1:]):
        left_ids, right_ids = by_source[left.source], by_source[right.source]
        if len(left_ids) == 1 and not right_ids and left_ids[0] not in absorbed and not (left.ocr or right.ocr):
            # A bare date can cross one physical PDF page boundary only. Empty pages
            # are not in blocks, so list adjacency alone is insufficient.
            page = re.fullmatch(r"第 (\d+) 页", left.source)
            item = candidates[left_ids[0]]
            if (page and right.source == f"第 {int(page[1]) + 1} 页"
                    and not item.deadline and not item.time_hint and not item.needs_review
                    and item.evidence.rstrip("。.") == left.text.strip().rstrip("。.")
                    and re.fullmatch(r"(?:deadline|due(?: on)?|截止(?:时间)?)\s*[:：]\s*\d{4}-\d{2}-\d{2} \d{2}:\d{2}[。.]?",
                                     right.text.strip(), re.I)):
                when = notice_rules.extract_item_deadline(right.text)
                if when:
                    item = replace(item, deadline=when)
                    candidates[left_ids[0]] = item
                    candidates.append(replace(item, id=right.id + ".cutoff", source=right.source))
                    continue
        prefix = re.fullmatch(r"(只适用[^，,。]+)[，,](.+前)[。]?", left.text)
        if prefix and right.ocr and len(right_ids) == 1 and not left_ids:
            index = right_ids[0]
            item = candidates[index]
            when = notice_rules.extract_item_deadline(prefix[2])
            if when and not item.deadline and not item.time_hint:
                item = replace(item, text=f"{prefix[1]}，{item.text}", deadline=when)
                candidates[index] = item
                candidates.append(replace(item, id=left.id + ".scope", source=left.source))
        if len(left_ids) == 1 and len(right_ids) <= 1 and left_ids[0] not in absorbed:
            index = left_ids[0]
            item = candidates[index]
            if item.deadline or item.time_hint:
                continue
            obj = re.sub(r"^请?(?:提交|上传|交回)", "", item.text).strip(" |")
            joined = right.text.replace("\n", "")
            if len(obj) < 2 or not joined.startswith(obj) or re.search(r"[。；].+", joined):
                continue
            detail = joined[len(obj):]
            if not re.match(r"^(?:请于|截止)", detail) or re.search(r"取消|作废|不用|无需|不必", detail):
                continue
            when = notice_rules.extract_item_deadline(detail)
            date_only = re.fullmatch(r"截止[:：]\s*(\d{4}-\d\d-\d\d)。?", detail)
            if not when and not date_only:
                continue
            dest = re.search(r"前(交[^。；，]+)", detail)
            title = item.text.strip(" |") + ("，" + dest[1] if dest else "")
            item = replace(item, text=title, deadline=when, time_hint=date_only[1] if date_only else None)
            candidates[index] = item
            absorbed.update(right_ids)
            candidates.append(replace(item, id=right.id + ".detail", source=right.source))
        # Explicit revision plus a compact schedule in an accompanying screenshot.
        change = re.fullmatch(r"仅(.{2,20})改到\s*(\d{4}-\d\d-\d\d \d\d:\d\d)。?", left.text)
        if change and right.ocr and not left_ids and not right_ids:
            lines = right.text.splitlines()
            rows = [re.fullmatch(r"([^\d\s]{2,20})\s*(\d\d-\d\d(?: \d\d:\d\d)?)", line) for line in lines]
            if not all(rows) or not any(row[1] == change[1] for row in rows):
                continue
            for i, row in enumerate(rows):
                revised = row[1] == change[1]
                stamp = change[2] if revised else change[2][:5] + row[2]
                when = notice_rules.extract_item_deadline("截止 " + stamp)
                entry = DocumentCandidate(f"{right.id}.row{i}", row[1], "other", right.source,
                                          row[0], when, True, None if when else stamp, True)
                candidates.append(entry)
                if revised:
                    candidates.append(replace(entry, id=left.id+".revision", source=left.source))

    if absorbed:
        candidates[:] = [item for i, item in enumerate(candidates) if i not in absorbed]


def _layout_candidates(blocks: list[DocumentCandidate]) -> list[DocumentCandidate] | None:
    """Recover physical paragraphs/pages of one list, keeping citations for each field."""
    text = contiguous_text(blocks)
    if not text:
        return None
    if shared := document_references(text):
        tasks = notice_rules.parse_notice_by_rules(text).items
        if len(tasks) != len(shared.references):
            return None
        return [
            DocumentCandidate(f"{block.id}.{index}", task.text, task.category,
                              block.source, task.action_evidence or task.text, task.deadline_hint,
                              block.ocr, task.time_hint, task.needs_review)
            for index, task in enumerate(tasks) for block in blocks
        ]
    layout = read_layout(text)
    if not layout:
        return None
    tasks = notice_rules.parse_notice_by_rules(text).items
    if len(tasks) != len(layout):
        return None
    candidates = []
    for index, (row, task) in enumerate(zip(layout, tasks)):
        actions = [b for b in blocks if row.action in b.text]
        dates = [b for b in blocks if row.timing in b.text]
        if len(actions) != 1 or len(dates) != 1 or not task.deadline_hint:
            return None
        for src in dict.fromkeys([actions[0], dates[0], blocks[0]]):
            candidates.append(DocumentCandidate(f"{src.id}.{index}", task.text, task.category,
                                                src.source, row.action, task.deadline_hint, src.ocr,
                                                task.time_hint, task.needs_review))
    return candidates


def _local_items(blocks: list[DocumentCandidate], timing_notes: dict[str, list[DocumentCandidate]], published):
    layout = _layout_candidates(blocks)
    if layout is not None:
        return merge_document_locally(layout)
    candidates = []
    # Only identical text in this document shares parsing. Rebuild the source,
    # OCR flag and neighbouring evidence for every occurrence.
    parsed_blocks = {}
    records = collect_records([block.text for block in blocks])
    pairs = adjacent_requests(blocks)
    for block in blocks:
        cancelled = cancellation_keys(block.text)
        if cancelled:
            candidates = [candidate for candidate in candidates if cancellation_identity(candidate.text) not in cancelled]
        notes = timing_notes.get(block.source)
        text = "\n".join([block.text, *(note.text for note in notes)]) if notes else block.text
        context = None
        if not notes and block.id in pairs:
            context, text = pairs[block.id]
        parsed = parsed_blocks.get(text)
        if parsed is None:
            parsed = notice_rules.parse_notice_by_rules(text, reference_date=published, records=records)
            if len(parsed_blocks) < 512 and len(text) <= 4000:
                parsed_blocks[text] = parsed
        for index, item in enumerate(parsed.items, start=1):
            title = item.text
            if block.ocr:
                title = re.sub(r"^去.{1,8}乘生(火?车)$", r"乘\1（站点请核对原图）", title)
            candidates.append(DocumentCandidate(f"{block.id}.{index}", title, item.category,
                                                block.source, item.action_evidence or item.text, item.deadline_hint,
                                                block.ocr, item.time_hint, item.needs_review))
            for pos in records.origins.get(item.action_evidence, ()):
                origin = blocks[pos]
                if origin.id != block.id:
                    candidates.append(replace(candidates[-1], id=f"{block.id}.{index}.from{pos}",
                                              source=origin.source, ocr=origin.ocr))
            if context:
                candidates.append(replace(candidates[-1], id=f"{context.id}.context", source=context.source,
                                          ocr=context.ocr))
            if notes and item.action_evidence and item.action_evidence.endswith(notes[-1].text.rstrip("。；;")):
                action = candidates[-1]
                candidates.extend(replace(action, id=f"{note.id}.time", source=note.source) for note in notes)
    _link_neighbors(blocks, candidates)
    return merge_document_locally(candidates)


def _single_source(block: DocumentCandidate, published) -> NoticeParseResult | None:
    """One source, no review, and a complete list with no competing versions."""
    items = notice_rules.direct_deliveries(block.text, reference_date=published)
    if not items or len({_text_key(row.text) for row in items}) != len(items):
        return None
    for row in items:
        row.source = block.source
        row.sources = [block.source]
    return NoticeParseResult(items=items)


def _complete_items(blocks, timing_notes, published, review):
    # Run the join on the same worker as parsing. The event loop must stay
    # available to small requests while two large candidate sets are matched.
    used_model = bool(review and review.used_agent)
    if (not used_model and len(blocks) == 1 and not timing_notes and not blocks[0].ocr
            and "\n" in blocks[0].text):
        if direct := _single_source(blocks[0], published):
            return direct, 0, None, False
    items = _local_items(blocks, timing_notes, published)
    restored = 0
    if used_model:
        items, restored = reconcile_tasks(review.items, items, blocks)
    return (_checklist(items), restored, [item.model_id for item in items],
            any(item.deadline_conflict for item in items))


async def _finish_notice(blocks: list[DocumentCandidate], mode: DocumentMode, agent_enabled: bool,
                         warnings: list[str], timing_notes: dict[str, list[DocumentCandidate]], *,
                         received_at=None) -> NoticeParseResponse:
    if not blocks:
        return NoticeParseResponse(data=_checklist([]), mode="rules", warnings=[*warnings, "没有读到可拆解的文字。"])

    now = received_at or clock.real_now()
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
        now_iso = clock.to_iso(now)
        review = await extract_document_tasks(evidence, now_iso=now_iso, route=route)
        reason = review.degrade_reason
    used_model = bool(review and review.used_agent)
    if len(blocks) >= 16 or any(len(block.text) >= 4000 for block in blocks):
        result = await run_in_threadpool(_complete_items, blocks, timing_notes, published, review)
    else:
        result = _complete_items(blocks, timing_notes, published, review)
    checklist, restored, lineage, conflict = result
    if restored:
        warnings.append(f"规则补回 {restored} 项，请核对原文。")
    if conflict:
        warnings.append("有重复事项的截止时间不一致，请对照原文核对。")
    if review:
        warnings.extend(review.warnings)
    result_mode = ("agent" if mode == "agent" else "model") if used_model else "rules"
    count = len(checklist.items)
    response = NoticeParseResponse(data=checklist, mode=result_mode,
                                   extraction_stats={"model_retained": count - restored if used_model else 0,
                                                     "rules_added": restored if used_model else count},
                                   degraded=bool(reason), degrade_reason=reason, warnings=warnings)
    return project(response, now=now, source_text="\n".join(block.text for block in blocks),
                   lineage=lineage)


async def review_pasted_notice(text: str, *, agent_enabled: bool) -> NoticeParseResponse:
    blocks: list[DocumentCandidate] = []
    _append_block(blocks, text, "粘贴文本")
    return await _finish_notice(blocks, "agent", agent_enabled, [], {})


class PageCache:
    """Application-local, bounded reuse of complete reads. Never cache decisions or dates."""
    ttl = 120
    max_pages = 512
    max_chars = 250_000

    def __init__(self):
        self.pixels = PixelCache()
        self._entries = OrderedDict()
        self._lock = Lock()

    def get(self, key):
        with self._lock:
            now = monotonic()
            while self._entries and now - next(iter(self._entries.values()))[0] >= self.ttl:
                self._entries.popitem(last=False)
            entry = self._entries.get(key)
            return entry[1] if entry else None

    def put(self, key, pages, total):
        if not pages or total != len(pages) or total > self.max_pages or any(p.warnings for p in pages):
            return
        if sum(len(p.text) + len(p.ocr_text) for p in pages) > self.max_chars:
            return
        with self._lock:
            self._entries.pop(key, None)
            self._entries[key] = monotonic(), tuple(pages)
            if len(self._entries) > 8:
                self._entries.popitem(last=False)


def _pages(file: BinaryIO, filename: str, *, pixels: PixelCache | None = None, owner: str = "") -> Iterator[tuple[int, DocumentPage | None]]:
    with read_document(file, filename, pixels=pixels, owner=owner) as (total, entries):
        yield total, None
        for entry in entries:
            yield total, entry


def _line(event_type: str, **data) -> str:
    return json.dumps({"type": event_type, **data}, ensure_ascii=False) + "\n"


async def document_events(file: BinaryIO, filename: str, mode: DocumentMode, *, agent_enabled: bool,
                          cache: PageCache | None = None, cache_key=None):
    received_at = clock.real_now()
    blocks: list[DocumentCandidate] = []
    timing_notes: dict[str, list[DocumentCandidate]] = defaultdict(list)
    warning_locations: dict[str, list[str]] = defaultdict(list)
    processed = total = 0
    cached = cache.get(cache_key) if cache else None
    collected = []
    pages = (_pages(file, filename, pixels=cache.pixels, owner=cache_key[0])
             if cache and cache_key else _pages(file, filename))
    try:
        async def read():
            if cached:
                yield len(cached), None
                for page in cached:
                    yield len(cached), page
            else:
                async for count, page in iterate_in_threadpool(pages):
                    yield count, page

        pending = []
        async for total, page in read():
            if page is None:
                yield _line("progress", stage="extract", processed=0, total=total)
                continue
            if cache and not cached and total <= cache.max_pages:
                collected.append(page)
            _append_block(blocks, page.text, page.location)
            if page.timing_for:
                timing_notes[page.timing_for].append(blocks[-1])
            _append_block(blocks, page.ocr_text, f"{page.location} · 图片", ocr=True)
            for warning in set(page.warnings):
                warning_locations[warning].append(page.location)
            processed += 1
            pending.append(_line("progress", stage="extract", processed=processed, total=total,
                                 location=page.location))
            # Cached pages are already in memory. Keep the full NDJSON sequence
            # but amortize the ASGI send and middleware handshake on that path.
            if not cached or len(pending) == 16 or processed == total:
                yield "".join(pending)
                pending.clear()

        if cache and collected:
            cache.put(cache_key, collected, total)
        warnings = []
        for warning, locations in warning_locations.items():
            affected = "、".join(locations[:3])
            if len(locations) > 3:
                affected += f"等 {len(locations)} 处"
            warnings.append(f"{affected}：{warning}")

        yield _line("progress", stage="review", processed=processed, total=total)
        result = await _finish_notice(blocks, mode, agent_enabled, warnings, timing_notes, received_at=received_at)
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
