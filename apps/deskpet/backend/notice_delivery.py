"""Field-scoped edits to an identified preparation and its delivery."""
from __future__ import annotations

import re
from collections import Counter
from dataclasses import dataclass

from .notice_bindings import Binding, _key

_DAY = r"(?:今天|明天|后天|(?:本|下)?周[一二三四五六日天])"
_STAMP = rf"{_DAY}\s*(?:[01]?\d|2[0-3])[:：][0-5]\d"
_WORD = r"[\w·-]{1,20}"
_EDIT = re.compile(rf"(?:(《[^《》\n]{{1,30}}》\w{{0,10}})[，,]\s*)?(?:麻烦你|请你?|你)(?:把|将)"
                   rf"第\s*(\d{{1,5}})\s*([行页列段条])的\s*({_WORD})\s*(?:改成|换成|改为|替换为)\s*({_WORD})")
_SEND = re.compile(rf"({_STAMP})\s*(?:之)?前(?:把|将)\s*((?:改好的)?\s*{_WORD})\s*(发|传|交|发送|递交|转交)给({_WORD})")
_WRONG = re.compile(r"^(?:再|刚才)?(?:更正|纠正|修正|看串[行页列段条]|看错|说错|写错)(?:了|一下)?[，,：:]?\s*")
_POSITION = re.compile(r"(?:是|改成|改为)?第\s*(\d{1,5})\s*([行页列段条])")
_VALUE = re.compile(rf"(?:替换(?:词|内容|文字)(?:改)?用|换成|替换为|改成)\s*({_WORD})")
_CUTOFF = re.compile(rf"(?:交稿|提交|交件|截止)(?:时间)?(?:改到|改为|改成|调整至)({_STAMP})\s*(?:截止|之前|前)?")
_CANCEL = re.compile(r"^(?:(?:任务|交稿|这项|这条|本次)(?:全部)?(?:取消|作废|撤销)|不用改了|无需修改)")
_UNSAFE = re.compile("不必|不用|无需|别再|不再|不要|改由|示例|样例|如果|要是|作废|取消|撤销|转述")


@dataclass(frozen=True)
class Delivery:
    preparation: str
    file: str
    verb: str
    recipient: str
    cutoff: str

    def bind(self, *spans: str) -> Binding:
        title = f"{self.preparation}，把{self.file}{self.verb}给{self.recipient}"
        return Binding(title, spans, re.escape(_key(title)), timing=self.cutoff)


def revisions(lines: list[str], changes: dict[str, Binding | None], counts: Counter) -> None:
    """Close at the first unrelated sentence. Never treat the edits as new assignments."""
    for start, line in enumerate(lines):
        parts = re.split("[，,]", line)
        if len(parts) < 2 or _UNSAFE.search(line):
            continue
        source = line[:-(len(parts[-1]) + 1)]
        edit, send = _EDIT.fullmatch(source), _SEND.fullmatch(parts[-1].strip())
        if not (edit and send):
            continue
        work, number, unit, old, new = edit.groups()
        stamp, file, verb, recipient = send.groups()
        cited = [line]
        cancelled = False
        for i in range(start + 1, len(lines)):
            raw = lines[i]
            part = _WRONG.sub("", raw)
            if _CANCEL.match(part):
                cancelled = True
                cited.append(raw)
                break
            explicit = part != raw
            fields = [s.strip() for s in re.split("[，,]", part)]
            if not explicit and not _CUTOFF.fullmatch(fields[0]):
                break
            if _UNSAFE.search(part):
                break
            for field in fields:
                if (pos := _POSITION.fullmatch(field)) and pos[2] == unit:
                    number = pos[1]
                elif value := _VALUE.fullmatch(field):
                    new = value[1]
                elif cutoff := _CUTOFF.fullmatch(field):
                    stamp = cutoff[1]
                else:
                    break
            else:
                cited.append(raw)
                continue
            break
        if any(counts[s] != 1 or s in changes for s in cited):
            continue
        changes.update(dict.fromkeys(cited))
        if not cancelled:
            prep = (work + "，" if work else "") + f"把第{number}{unit}的 {old} 改成 {new}"
            changes[line] = Delivery(prep, file, verb, recipient, stamp).bind(*cited)


# A distant amendment needs a unique, matching section, the exact step and the old recipient.
_SECTION = re.compile(r"([A-Za-z]{1,6}-?\d{1,6})\s+([\w·]{2,20})")
_STEP = re.compile(r"(?:请你|麻烦你|你)(把|将)([\w「」“”·]{1,24})的([\w·]{2,16})")
_ROUTE = re.compile(rf"({_WORD})(?:照办|照旧|不变)[，,]改(交|发|传|寄)给?({_WORD})[，,]不再(?:发|交|传|寄)给?({_WORD})")
_DELAY = re.compile(r"(?:交稿|提交|交件|截止)(?:时间)?顺延([一二两12])天[，,](?:钟点|时刻|时间)不变")


def section_deliveries(blocks, records) -> None:
    sections = {}
    pages = [[s.strip().rstrip("。；;") for s in block.splitlines()] for block in blocks]
    counts = Counter(line for page in pages for line in page)
    identities = Counter(match[1] for page in pages for line in page if (match := _SECTION.fullmatch(line)))
    for index, lines in enumerate(pages):
        if any(s.startswith(("示例", "样例", "旧通知", "转述")) for s in lines):
            continue
        for i, head in enumerate(lines):
            if match := _SECTION.fullmatch(head):
                key = match[1]
                sections[key] = (index, lines[i + 1:i + 3])
            if head not in sections or identities[head] != 1 or counts[head] != 1:
                continue
            origin, pair = sections[head]
            if len(pair) != 2 or index == origin or any(counts[s] != 1 for s in pair):
                continue
            step, send = _STEP.fullmatch(pair[0]), _SEND.fullmatch(pair[1])
            for j in range(i + 1, min(len(lines) - 1, i + 3)):
                route, delay = _ROUTE.fullmatch(lines[j]), _DELAY.fullmatch(lines[j + 1])
                if not (step and send and route and delay and route[1] == step[3] and route[4] == send[4]):
                    continue
                if _UNSAFE.search("".join(pair) + route[3]):
                    continue
                days = 1 if delay[1] in "一1" else 2
                # Keep a relative anchor relative until publication/receipt is known.
                labels = ("今天", "明天", "后天")
                day = send[1][:2]
                if day not in labels or labels.index(day) + days >= len(labels):
                    continue
                stamp = labels[labels.index(day) + days] + send[1][2:]
                revised = Delivery(f"{head} {pair[0].lstrip('请麻烦你')}", send[2], route[2], route[3], stamp)
                records.rows.update(dict.fromkeys(pair + lines[j:j + 2]))
                records.rows[pair[0]] = revised.bind(*pair, *lines[j:j + 2])
                records.origins[pair[0]] = (origin, index)
                break
