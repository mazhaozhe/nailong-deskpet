"""Turn a notice's local text and OCR evidence into a reviewable checklist."""

from __future__ import annotations

import json
from io import BytesIO
import logging
import re
from collections import OrderedDict, defaultdict
from time import monotonic
from threading import Lock
from dataclasses import replace
from typing import BinaryIO, Iterator, Literal

from anyio import CancelScope
from starlette.concurrency import iterate_in_threadpool, run_in_threadpool

from apps.deskpet.backend import clock, cost, notice_rules
from apps.deskpet.backend.models import ChecklistItem, NoticeParseResult
from apps.deskpet.backend.notice_actions import _sentences, cancellation_identity, cancellation_keys
from apps.deskpet.backend.notice_records import collect_records
from apps.deskpet.backend.notice_contracts_v3 import DocumentCandidate, ReviewedCandidate
from apps.deskpet.backend.notice_document_agent import (
    _text_key,
    adjacent_requests,
    contiguous_text,
    document_references,
    merge_document_locally,
)
from apps.deskpet.backend.notice_layout import read_layout
from apps.deskpet.backend import notice_model
from apps.deskpet.backend.notice_projection import project
from apps.deskpet.backend.notice_documents import DocumentPage, DocumentReadError, PixelCache, read_document, reader_column
from apps.deskpet.backend.schemas import NoticeParseResponse

logger = logging.getLogger(__name__)

DocumentMode = Literal["standard", "agent"]


def _append_block(items: list[DocumentCandidate], text: str, source: str, *, ocr: bool = False, page=None) -> None:
    if not text.strip() or (ocr and sum(c.isalnum() for c in text) < 2):
        return
    key = str(len(items) + 1)
    items.append(DocumentCandidate(key, text, "other", source, text, ocr=ocr, parent=key,
                                   cells=page.cells if page else (), original=page.original if page else ""))


def _append_evidence(items: list[DocumentCandidate], text: str, source: str, *, ocr: bool = False, block=None) -> None:
    offset = 0
    while offset < len(text):
        end = min(offset + 4000, len(text))
        if end < len(text):
            boundary = max(text.rfind(mark, offset, end) for mark in ("\n", "。", "；"))
            if boundary >= offset:
                end = boundary + 1
        passage = text[offset:end]
        items.append(DocumentCandidate(
            id=str(len(items) + 1), text=passage, category="other", source=source,
            evidence=passage, ocr=ocr, offset=offset,
            parent=block.id if block else "", cells=block.cells if block else (),
            original=block.original if block else "",
        ))
        offset = end


def _checklist(items: list[ReviewedCandidate]) -> NoticeParseResult:
    checklist = [ChecklistItem(
        text=item.candidate.text, category=item.candidate.category, source=item.candidate.source,
        sources=list(dict.fromkeys(entry.source for entry in item.sources)),
        needs_review=item.needs_review, deadline_hint=item.deadline,
        time_hint=item.time_hint, action_evidence=item.candidate.evidence[:240],
        time_evidence=item.time_evidence,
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
        if notice_model.material_slot(left.source) != notice_model.material_slot(right.source):
            continue
        left_ids, right_ids = by_source[left.source], by_source[right.source]
        if len(left_ids) == 1 and not right_ids and left_ids[0] not in absorbed and not (left.ocr or right.ocr):
            # A bare date can cross one physical PDF page boundary only. Empty pages
            # are not in blocks, so list adjacency alone is insufficient.
            page = re.fullmatch(r"(.*)第 (\d+) 页", left.source)
            item = candidates[left_ids[0]]
            if (page and right.source == f"{page[1]}第 {int(page[2]) + 1} 页"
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


_SUPPLEMENT_GATE = re.compile(
    r"^(?:补充|更正|修正)[：:]\s*(?P<subject>[\w· -]{2,36}?)"
    r"(?P<condition>(?:只|仅)在[^，,。；;\n]{2,40}?(?:后|时)才)"
    r"(?P<verb>上传|提交|上交|归还|交回|领取|发送|寄出|打印)"
    r"(?P<limit>[，,](?:不用|不必|无需|不要|别|仅限)[^。；;\n]{1,48})?$")
_NAMED_CUTOFF = re.compile(
    r"^(?:(?:更正|更新|修正)[：:]\s*)?(?:仅|只将)?(?P<subject>[\w· -]{2,36}?)的?截止(?:时间|日期)?"
    r"(?:调整至|改为|改到|更正为|延至|提前至)\s*(?P<stamp>[^，,；。]{2,42})$")

_DELIVERY = re.compile(
    r"^(?:(?:把|将)?(?P<object>[^，,。；;]{1,48}?)(?:递交|提交|交|送)(?:到|至|给)(?P<to>[^，,。；;]{1,32})"
    r"|(?:向|给)(?P<target>[^，,。；;]{1,32}?)(?:提交|递交|送交)(?P<item>[^，,。；;]{1,48}))$")
_DISPOSITION = re.compile(
    r"^(?:(?:更正|修正|更新|补充)[：:]\s*)?(?P<state>取消|撤销|恢复)(?:原定|本次)?"
    r"(?P<body>[^，,。；;]{2,90}?)(?:[，,](?:不再需要|无需再交|照常办理))?$")


def _identity(text):
    """Normalize presentation only. Actor, place, qualifiers and object stay in the key."""
    text = re.sub(r"^(?:(?:请|麻烦|务必|记得)\s*)+", "", text.strip().rstrip("。；;"))
    if match := _DELIVERY.fullmatch(text):
        obj = match["object"] or match["item"]
        return ("delivery", obj.strip(), (match["to"] or match["target"]).strip())
    return ("literal", text)


def _needs_changes(text):
    return any(_DISPOSITION.fullmatch(line.strip()) or _NAMED_CUTOFF.fullmatch(line.strip())
               or _SUPPLEMENT_GATE.fullmatch(line.strip()) for line in _sentences(text))


def _bundle_changes(items, blocks, records, published, warnings):
    """Match explicit changes to exact identities after collecting all original rows."""
    by_subject = defaultdict(set)
    cancelled = defaultdict(set)
    revisions = defaultdict(list)
    gates = defaultdict(list)
    targets = defaultdict(set)
    changes_by_item = defaultdict(list)
    for i, row in enumerate(items):
        title = _identity(row.candidate.text)
        targets[title].add(i)
        title = title[1] if title[0] == "literal" else row.candidate.text
        by_subject[title].add(i)
        by_subject[re.sub(r"^(?:提交|上交|上传|交回|领取|归还)", "", title)].add(i)
    for block in blocks:
        for line in _sentences(block.text):
            if action := _DISPOSITION.fullmatch(line.strip()):
                matches = targets.get(_identity(action["body"]), ())
                if len(matches) == 1:
                    changes_by_item[next(iter(matches))].append((block, action["state"]))
                    continue
                if matches:
                    if warnings is not None:
                        warnings.append("变更涉及多个同名事项，请核对原文。")
                    for i in matches:
                        changes_by_item[i].append((block, None))
                    continue
            if gate := _SUPPLEMENT_GATE.fullmatch(line.strip()):
                matches = by_subject.get(gate["verb"] + gate["subject"].strip(), ())
                if len(matches) != 1:
                    if warnings is not None:
                        warnings.append("补充条件未能对应唯一事项，请核对原文。")
                    continue
                for i in matches:
                    gates[i].append((block, gate))
                continue
            for key in cancellation_keys(line.strip()):
                cancelled[key].add(notice_model.material_slot(block.source))
            change = _NAMED_CUTOFF.fullmatch(line.strip())
            if not change:
                continue
            matches = by_subject.get(change["subject"].strip(), ())
            for i in matches:
                stamp = change["stamp"]
                deadline = notice_rules.extract_item_deadline(
                    "截止 " + stamp, published=published[block.source]) if len(matches) == 1 else None
                revisions[i].append((block, deadline, line.strip()))
    final = []
    for i, row in enumerate(items):
        key = cancellation_identity(row.candidate.text)
        slot = notice_model.material_slot(row.candidate.source)
        if states := changes_by_item.get(i):
            slots = {notice_model.material_slot(block.source) for block, _ in states}
            status = {value for _, value in states}
            if None in status or (len(slots) > 1 and len(status) > 1):
                row = replace(row, deadline=None, needs_review=True, deadline_conflict=True)
                if warnings is not None:
                    warnings.append("事项状态有冲突，请核对原文。")
                final.append(row)
                continue
            if states[-1][1] != "恢复":
                continue
            row = replace(row, sources=(*row.sources, *(b for b, _ in states)), needs_review=True)
        elif cancelled.get(key, set()) - {slot}:
            continue
        if row.candidate.evidence in records.conflicts:
            row = replace(row, deadline=None, time_hint=None, needs_review=True, deadline_conflict=True)
        elif updates := records.timing_changes.get(row.candidate.evidence):
            hints = {notice_rules.linked_time(when, "", published[blocks[pos].source])[1]
                     for pos, _, when in updates.values()}
            hint = next(iter(hints)) if len(hints) == 1 else None
            evidence = next(iter(updates.values()))[1] if hint else None
            row = replace(row, deadline=None, time_hint=hint, time_evidence=evidence,
                          needs_review=row.needs_review or not hint, deadline_conflict=not hint)
        if changes := revisions.get(i):
            stamps = {deadline for _, deadline, _ in changes}
            due = next(iter(stamps)) if len(stamps) == 1 else None
            sources = row.sources + tuple(block for block, _, _ in changes)
            hint = None
            if due is None and len(changes) == 1:
                block, _, line = changes[0]
                stamp = _NAMED_CUTOFF.fullmatch(line)["stamp"]
                if len(by_subject[_NAMED_CUTOFF.fullmatch(line)["subject"].strip()]) == 1:
                    hint = notice_rules._timing("截止 " + stamp, published[block.source])[1]
            row = replace(row, sources=sources, deadline=due, time_hint=hint,
                          deadline_conflict=due is None and not hint,
                          time_evidence=changes[0][2] if due or hint else None,
                          needs_review=row.needs_review or due is None or any(b.ocr for b, _, _ in changes))
        if restrictions := gates.get(i):
            clauses = {m["condition"] + row.candidate.text + (m["limit"] or "")
                       for _, m in restrictions}
            title = next(iter(clauses)) if len(clauses) == 1 else row.candidate.text
            hint = row.time_hint
            if row.deadline:
                cutoff = clock.format_local_deadline(row.deadline) + " 之前"
                hint = "；".join(part for part in (hint, cutoff) if part)
            conflict = len(clauses) != 1 or len(hint or "") > 80
            row = replace(row, candidate=replace(row.candidate, text=title),
                          sources=row.sources + tuple(b for b, _ in restrictions),
                          deadline=None, time_hint=None if conflict else hint, needs_review=True,
                          deadline_conflict=row.deadline_conflict or conflict)
        final.append(row)
    return final


def _local_items(blocks: list[DocumentCandidate], timing_notes: dict[str, list[DocumentCandidate]], published, warnings=None):
    layout = _layout_candidates(blocks)
    candidates = []
    # Only identical text in this document shares parsing. Rebuild the source,
    # OCR flag and neighbouring evidence for every occurrence.
    parsed_blocks = {}
    slots = [notice_model.material_slot(block.source) for block in blocks]
    bundle = all(slots) and len(set(slots)) > 1
    fields = bundle or any(_needs_changes(block.text) for block in blocks)
    records = collect_records([block.text for block in blocks], materials=slots if bundle else None)
    if layout is not None:
        merged = merge_document_locally(layout)
        calendar = published if isinstance(published, dict) else {block.source: published for block in blocks}
        return _bundle_changes(merged, blocks, records, calendar, warnings) if fields else merged
    pairs = adjacent_requests(blocks)
    for block in blocks:
        # Preserve ordinary cancellations in the same material. Explicit state
        # changes are resolved once, after the complete set of candidates is known.
        cancelled = cancellation_keys("\n".join(
            line for line in _sentences(block.text) if not _DISPOSITION.fullmatch(line.strip())))
        if cancelled:
            candidates = [candidate for candidate in candidates
                          if cancellation_identity(candidate.text) not in cancelled or
                          (bundle and notice_model.material_slot(candidate.source) != notice_model.material_slot(block.source))]
        notes = timing_notes.get(block.source)
        text = "\n".join([block.text, *(note.text for note in notes)]) if notes else block.text
        context = None
        if not notes and block.id in pairs:
            context, text = pairs[block.id]
        if fields:
            # Field updates belong to the matching task, never to a second card.
            text = "".join(part for part in re.split(r"([。；;\n])", text)
                           if not (_SUPPLEMENT_GATE.fullmatch(part.strip()) or _NAMED_CUTOFF.fullmatch(part.strip())
                                   or _DISPOSITION.fullmatch(part.strip())))
        base = published[block.source] if isinstance(published, dict) else published
        parsed = parsed_blocks.get((text, base))
        if parsed is None:
            parsed = notice_rules.parse_notice_by_rules(text, reference_date=base, records=records)
            if len(parsed_blocks) < 512 and len(text) <= 4000:
                parsed_blocks[text, base] = parsed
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
    merged = merge_document_locally(candidates)
    if fields:
        calendar = published if isinstance(published, dict) else {block.source: published for block in blocks}
        return _bundle_changes(merged, blocks, records, calendar, warnings)
    return merged


def _single_source(block: DocumentCandidate, published) -> NoticeParseResult | None:
    """One source, no review, and a complete list with no competing versions."""
    items = notice_rules.direct_deliveries(block.text, reference_date=published)
    if not items or len({_text_key(row.text) for row in items}) != len(items):
        return None
    for row in items:
        row.source = block.source
        row.sources = [block.source]
    return NoticeParseResult(items=items)


def _publication_calendar(blocks):
    materials = notice_model.material_texts(blocks)
    if materials and len(blocks) > 1:
        calendars = notice_model.material_calendars(materials, clock.shanghai_date(clock.real_now()))
        return {source: value.day if value.kind == "published" else None for source, value in calendars.items()}
    days = set().union(*(notice_rules.publication_dates(block.text) for block in blocks))
    return next(iter(days)) if len(days) == 1 else None


def _complete_local_items(blocks, timing_notes, warnings):
    """Build the offline or failed-extraction fallback without access to model rows."""
    if any(block.ocr for block in blocks):
        scoped = []
        for block in blocks:
            text = reader_column(block.text) if block.ocr else block.text
            if block.ocr and text:
                glyphs = [line.strip() for line in text.splitlines() if line.strip()]
                if len(glyphs) >= 3 and all(len(s) == 1 for s in glyphs):
                    text = "".join(glyphs)
            if text is None:
                warnings.append(f"{block.source} 的分工栏无法确定归属，请核对原图。")
                continue
            scoped.append(block if text == block.text else replace(block, text=text, evidence=text))
        blocks = scoped
        if not blocks:
            return _checklist([]), None, False
    published = _publication_calendar(blocks)
    if (len(blocks) == 1 and not timing_notes and not blocks[0].ocr
            and "\n" in blocks[0].text and not _needs_changes(blocks[0].text)):
        if direct := _single_source(blocks[0], published):
            return direct, None, False
    items = _local_items(blocks, timing_notes, published, warnings)
    return (_checklist(items), [item.model_id for item in items],
            any(item.deadline_conflict for item in items))


async def _finish_notice(blocks: list[DocumentCandidate], mode: DocumentMode, agent_enabled: bool,
                         warnings: list[str], timing_notes: dict[str, list[DocumentCandidate]], *,
                         received_at=None, paste=False, manual=False) -> NoticeParseResponse:
    if not blocks:
        return NoticeParseResponse(data=_checklist([]), mode="rules", warnings=[*warnings, "没有读到可拆解的文字。"])

    now = received_at or clock.real_now()
    materials = notice_model.material_texts(blocks)
    if mode == "agent" and not agent_enabled:
        reason = "Agent 模式未开启，已使用本地规则"
        review = None
    else:
        evidence: list[DocumentCandidate] = []
        for block in blocks:
            _append_evidence(evidence, block.text, block.source, ocr=block.ocr, block=block)
        route = "notice/document/agent-review" if mode == "agent" else "notice/document/parse"
        now_iso = clock.to_iso(now)
        if paste and mode == "standard":
            route = "notice/parse"
        with cost.operation():
            review = await notice_model.extract(evidence, now_iso=now_iso, route=route,
                                                agent=mode == "agent", manual=manual)
        reason = review.degrade_reason
    used_model = bool(review and review.used_agent)
    if used_model:
        # A valid empty list is also a complete semantic decision.
        checklist, lineage, conflict = _checklist(review.items), [row.model_id for row in review.items], False
    elif paste and mode == "standard" and not _needs_changes(blocks[0].text):
        from .notice_actions import normalize_pasted_prose
        original = normalize_pasted_prose(blocks[0].text)
        return project(NoticeParseResponse(data=notice_rules.parse_notice_by_rules(original),
                       mode="rules", degraded=True, degrade_reason=reason,
                       extraction_trace=list(review.diagnostics) if review else []), now=now, source_text=original)
    elif len(blocks) >= 16 or any(len(block.text) >= 4000 for block in blocks):
        checklist, lineage, conflict = await run_in_threadpool(_complete_local_items, blocks, timing_notes, warnings)
    else:
        checklist, lineage, conflict = _complete_local_items(blocks, timing_notes, warnings)
    if conflict:
        warnings.append("有重复事项的截止时间不一致，请对照原文核对。")
    if review:
        warnings.extend(review.warnings)
    result_mode = ("agent" if mode == "agent" else "model") if used_model else "rules"
    count = len(checklist.items)
    stats = dict(review.stats or {}) if review else {}
    if warnings and stats.get("review_complete") and any(w not in review.warnings for w in warnings):
        stats["review_complete"] = 0
        reason = reason or "原文读取存在警告，无法确认复核完整"
    response = NoticeParseResponse(data=checklist, mode=result_mode,
                                   extraction_trace=list(review.diagnostics) if review else [],
                                   extraction_stats={**stats, "model_retained": count if used_model else 0,
                                                     "rules_added": 0 if used_model else count},
                                   degraded=bool(reason), degrade_reason=reason, warnings=warnings)
    return project(response, now=now, source_text="\n".join(block.text for block in blocks),
                   lineage=lineage, materials=materials,
                   validated=review.items if used_model else None,
                   model_calendars=[row.relative_calendar for row in review.items] if used_model else None)


async def review_pasted_notice(text: str, *, agent_enabled: bool, mode: DocumentMode = "agent",
                               manual: bool = False) -> NoticeParseResponse:
    blocks: list[DocumentCandidate] = []
    _append_block(blocks, text, "粘贴文本")
    return await _finish_notice(blocks, mode, agent_enabled, [], {}, paste=True, manual=manual)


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
        if sum(len(p.text) + len(p.ocr_text) + len(p.original) + 4 * len(p.cells)
               for p in pages) > self.max_chars:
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


async def bundle_events(text, parts, mode, enabled, *, received=None, digest=None):
    received = received or clock.real_now()
    blocks, notes, warnings = [], defaultdict(list), []
    _append_block(blocks, text, "补充文字")
    for i, (name, data) in enumerate(parts, 1):
        prefix = f"附件 {i} · {name} · "
        before = len(blocks)
        count = total = 0
        # API uploads are seekable spools. Component callers may still supply bytes.
        with (data if hasattr(data, "read") else BytesIO(data)) as stream:
            pages = _pages(stream, name)
            try:
                stream.seek(0, 2)
                size = stream.tell()
                stream.seek(0)
                if size:
                    async for total, page in iterate_in_threadpool(pages):
                        if page is None:
                            continue
                        count += 1
                        location = prefix + page.location
                        _append_block(blocks, page.text, location, page=page)
                        if page.timing_for and page.text.strip():
                            notes[prefix + page.timing_for].append(blocks[-1])
                        _append_block(blocks, page.ocr_text, location + " · 图片", ocr=True)
                        warnings.extend(f"{location}：{w}" for w in page.warnings)
                        yield _line("progress", stage="extract", processed=count, total=total, location=location)
            except (DocumentReadError, OSError, ValueError):
                warnings.append(f"附件 {i} 读取失败")
            finally:
                with CancelScope(shield=True):
                    await run_in_threadpool(pages.close)
        if count != total or before == len(blocks):
            warnings.append(f"附件 {i} 未完整读取")
    yield _line("progress", stage="review", processed=len(parts), total=len(parts))
    # Only extraction warnings imply missing material. Review errors keep valid first-pass dates.
    result = await _finish_notice(blocks, mode, enabled, list(warnings), notes, received_at=received)
    if warnings:
        result.degraded = True
        result.degrade_reason = "材料未读全，请对照原件。" + result.degrade_reason
        result.data.deadline_hint = None
        for item, meta in zip(result.data.items, result.item_meta):
            item.needs_review = True
            # An unread attachment might supersede a deadline. Preserve a
            # verified independent time as a visible note, never as an alarm.
            if item.deadline_hint and not item.time_hint:
                item.time_hint = clock.format_local_deadline(item.deadline_hint) + " 之前"
                meta.time_parts = []
            item.deadline_hint = None
            meta.review_codes.extend(["verify", "incomplete_material"])
            meta.time_facts = [fact for fact in meta.time_facts if fact.role != "deadline"]
    yield _line("result", material_context=f"v3.1/{clock.shanghai_date(received)}", notice_digest=digest,
                **result.model_dump(mode="json"))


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
            _append_block(blocks, page.text, page.location, page=page)
            if page.timing_for and page.text.strip():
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

        if cache and collected and len(collected) == total and not warning_locations:
            cache.put(cache_key, collected, total)
        warnings = [] if processed == total else ["页数不完整，请核对原件。"]
        for warning, locations in warning_locations.items():
            affected = "、".join(locations[:3])
            if len(locations) > 3:
                affected += f"等 {len(locations)} 处"
            warnings.append(f"{affected}：{warning}")

        yield _line("progress", stage="review", processed=processed, total=total)
        result = await _finish_notice(blocks, mode, agent_enabled, warnings, timing_notes, received_at=received_at)
        digest = (cache_key[-1].hex() if isinstance(cache_key, tuple) and cache_key
                  and isinstance(cache_key[-1], bytes) and len(cache_key[-1]) == 32 else None)
        yield _line("result", notice_digest=digest, **result.model_dump(mode="json"))
    except DocumentReadError as exc:
        yield _line("error", message=str(exc))
    except Exception:
        logger.exception("Notice document processing failed")
        yield _line("error", message="文档处理失败，请确认文件完整后重试。")
    finally:
        with CancelScope(shield=True):
            await run_in_threadpool(pages.close)
            file.close()
