"""Position and date proofs for model citations. No task selection."""
from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass
from datetime import datetime
from functools import cached_property
from typing import Literal

from pydantic import BaseModel, Field

from . import clock, notice_rules as dates


class Citation(BaseModel):
    id: str
    role: Literal["action", "object", "actor", "recipient", "condition", "relation", "time", "change"]
    quote: str = Field(min_length=1, max_length=240)
    # Optional disambiguation within this block, measured before normalization.
    start: int | None = Field(None, ge=0)


class EventLink(BaseModel):
    actor: str = Field(min_length=1, max_length=32)
    event: str = Field(min_length=1, max_length=48)
    relation: Literal["before", "schedule", "trigger", "activity"]


def _normalized(text):
    chars, offsets = [], []
    for i, c in enumerate(text):
        for token in unicodedata.normalize("NFKC", c):
            if not token.isspace():
                chars.append(token)
                offsets.append(i)
    return "".join(chars), offsets


@dataclass
class Layer:
    block: object

    @cached_property
    def normalized(self):
        return _normalized(self.block.text)

    @cached_property
    def original(self):
        return _normalized(self.block.original)

    def find(self, quote, role, start=None):
        needle = _normalized(quote)[0]
        if not needle or not re.search(r"\w", needle):
            return None
        text, offsets = self.normalized
        pos = text.find(needle)
        while pos >= 0 and start is not None and offsets[pos] < start:
            pos = text.find(needle, pos + 1)
        if pos < 0 or (start is not None and offsets[pos] != start):
            return None
        block = self.block
        left, right = offsets[pos], offsets[pos + len(needle) - 1] + 1
        lo, hi = block.offset + left, block.offset + right
        locations = [(r, c) for a, b, r, c in block.cells if lo < b and hi > a]
        if len({row for row, _ in locations}) > 1:
            return None
        result = dict(role=role, id=block.id, parent=block.parent or block.id, source=block.source,
                      layer="ocr" if block.ocr else "text", start=lo, end=hi,
                      ambiguous=start is None and text.find(needle, pos + 1) >= 0)
        if locations:
            result.update(row=locations[0][0], columns=[c for _, c in locations])
        if block.original:
            original, indices = self.original
            at = pos
            if block.offset:
                # A PDF layer can have additional soft line breaks before this chunk.
                at = original.find(text)
                if at < 0 or original.find(text, at + 1) >= 0:
                    return result
                at += pos
            if original.startswith(needle, at):
                result.update(raw_start=indices[at], raw_end=indices[at + len(needle) - 1] + 1)
        return result


def locate(parts, ids, layers):
    links, missing = [], set()
    for part in parts:
        hit = layers[part.id].find(part.quote, part.role, part.start) if part.id in ids else None
        if hit:
            links.append((part, hit))
        else:
            missing.add(part.role)
    # Header cells may qualify any row. Data cells from another row cannot.
    rows = {}
    for part, hit in links:
        if part.role in {"time", "relation", "change"}:
            continue
        row = hit.get("row", 1)
        if row > 1:
            rows.setdefault(hit["parent"], set()).add(row)
    if any(len(values) > 1 for values in rows.values()):
        missing.add("mixed_rows")
    return links, missing


def event_deadline(task, links, layers, calendar):
    """Check the supplied relation and its one clock. Never infer a relation from a date."""
    event = task.event_link
    if not event or event.relation != "before" or task.time_role in {"activity", "schedule", "trigger"}:
        return None
    by_role = {}
    for part, hit in links:
        if hit["ambiguous"]:
            return None
        by_role.setdefault(part.role, []).append(part)
    if len(by_role.get("time", ())) != 1 or len(by_role.get("relation", ())) != 1:
        return None
    stamp, relation = by_role["time"][0], by_role["relation"][0]
    if not all(word in stamp.quote for word in (event.actor, event.event)):
        return None
    reference = re.escape(event.actor) + r"(?:的)?" + re.escape(event.event) + r"(?:之|以)?前"
    explicit = re.search(reference, relation.quote)
    if not explicit:
        # An ordering cue alone is insufficient. Both cites must identify the same object/place.
        if not re.search(r"提前|先(?!生)", relation.quote):
            return None
        if not any(len(p.quote) >= 2 and p.quote in relation.quote and p.quote in stamp.quote
                   for p in by_role.get("object", ())):
            return None
    actions = [p.quote for p in by_role.get("action", ())] or [task.action_evidence or task.text]
    parent = layers[relation.id].block
    if not any(relation.quote.rstrip("。；;") in line and any(q.rstrip("。；;") in line for q in actions)
               for line in re.split(r"[。；;\n]", parent.text)):
        return None
    timed = layers[stamp.id].block
    if parent.source != timed.source and not any(
            p.quote in stamp.quote and p.quote in relation.quote for p in by_role.get("object", ())):
        return None
    # Ambiguous or superseded versions fail closed, even if only the old one was cited.
    matches = []
    for layer in layers.values():
        for line in re.split(r"[。；;\n]", layer.block.text):
            if event.event not in line:
                continue
            # A separate, explicitly attributed appointment is not a second
            # time for this actor. Unattributed corrections remain ambiguous.
            skeleton = dates._HUMAN_CLOCK.sub("", dates._WHEN.sub("", dates._expand_periods(line)))
            owner = re.fullmatch(r"(我|你|他|她|[\u4e00-\u9fff]{1,4}(?:老师|同学|主任))"
                                 + r"(?:将|会|定于|在|于)?" + re.escape(event.event),
                                 re.sub(r"[\s，,]", "", skeleton))
            if owner and owner[1] != event.actor:
                continue
            if re.search(r"取消|改为|改到|改期|作废|延期|推迟|提前到", line):
                return None
            if dates._HUMAN_CLOCK.search(line):
                matches.append(line)
    if len(matches) != 1 or stamp.quote.rstrip("。；;") not in matches[0]:
        return None
    literal = dates._expand_periods(stamp.quote)
    day = list(dates._WHEN.finditer(literal))
    value = dates.clock_from_quote(literal)
    if (not value or len(day) != 1 or not (calendar.day or day[0]["year"])
            or re.search(r"约|左右|前后|大概|待定|UTC|GMT|[+-]\d\d:", matches[0])
            or len(dates._HUMAN_CLOCK.findall(matches[0])) != 1):
        return None
    try:
        resolved = dates._matched_date(day[0].groupdict(), calendar.day,
                                       calendar.day or clock.shanghai_date(clock.real_now()))
    except (ValueError, OverflowError):
        return None
    if resolved:
        result = datetime.combine(resolved, value, tzinfo=clock.real_now().tzinfo)
        return result if not task.deadline or result == task.deadline else None
    return None
