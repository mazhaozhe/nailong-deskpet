"""Closed assignment tables and uniquely numbered, revisable work records."""
from __future__ import annotations

from dataclasses import dataclass, field
import re
from typing import Sequence

from .notice_bindings import Binding, _key
from .notice_delivery import section_deliveries

_WHEN = r"(?:今天|明天|后天|次日|(?:这|本|下)?周[一二三四五六日天])(?:清晨|早上|上午|中午|下午|傍晚|晚上)?|[今明][早晨晚]"
_CAPTION = re.compile(rf"({_WHEN})\s*[/／·]\s*[\w·-]{{1,18}}")
_COLUMNS = re.compile(r"(?:经手人|执行人|负责人|办理人|分工)\s*\|\s*([\w·]{1,12})\s*\|\s*(?:处理方式|动作|要求|操作|任务)")
_ROW = re.compile(r"([\w·]{1,12})\s*\|\s*([\w·-]+(?: +[\w·-]+){0,3})\s*\|\s*([\w·-]{2,24})")
_ID = r"([A-Za-z]{1,6}-\d{1,6})\s+"
_OPEN = re.compile(rf"{_ID}({_WHEN})(采集|录制|拍摄|记录|观察|测量|巡查|检查|监测)([\w·]{{1,20}}?)\s*(\d{{1,4}})\s*(分钟|小时|秒)")
_CHANGE = re.compile(rf"{_ID}([\w·]{{1,20}}?)(?:改到|改为|移到|调整至)({_WHEN})(?:[，,]\s*时长改为\s*(\d{{1,4}})\s*(分钟|小时|秒))?")
_CANCEL = re.compile(rf"{_ID}([\w·]{{1,20}}?)(?:已)?(?:取消|作废)(?:[，,](?:不用|不必|无需)[\w·]{{1,16}})?")
_READER = re.compile(r"(?:给(?:接班的|值班的)?你|你的(?:任务|安排)|你负责|请你完成下列任务)[:：]?")
_EXCLUDE = re.compile(r"不|别|无需|无须|已|取消|改由|作废|示例|样例|假设|转述|上次|之前|过去|以前|原定|完成了|不用|负责")
_SCHEDULE = re.compile(r"(?:时段|时间|日期)\s*\|\s*(?:经手人?|执行人|负责人)\s*\|\s*([\w·-]{0,12})(?:分工|任务|操作)")
_INSTRUCTIONS = re.compile(r"[\w·]{1,12}\s*\|\s*(?:执行说明|任务说明|具体要求)")
_ASSIGNED = re.compile(rf"({_WHEN})\s*(?:\|\s*你\s*\|\s*|请你|麻烦你)((?:把|将)[\w· -]{{3,36}})")


@dataclass
class Records:
    rows: dict[str, Binding | None] = field(default_factory=dict)
    origins: dict[str, tuple[int, ...]] = field(default_factory=dict)


def collect_records(blocks: Sequence[str]) -> Records:
    """A time header is block-local. Only a unique ID+object can join distant blocks."""
    result = Records()
    if len(blocks) > 1 and any("顺延" in b for b in blocks):
        section_deliveries(blocks, result)
    if not any("|" in b or ("-" in b and "你" in b) for b in blocks):
        return result
    opened = {}
    duplicate = set()
    for index, text in enumerate(blocks):
        lines = [s.strip().rstrip("。；;") for s in text.splitlines()]
        if any(re.match(r"^(?:示例|样例|旧通知|演示|上次通知|转述)", s) for s in lines):
            continue
        reader = False
        columns = None
        table = None
        when = ""
        for i, line in enumerate(lines):
            if header := _SCHEDULE.fullmatch(line) or _INSTRUCTIONS.fullmatch(line):
                table = header
                continue
            if table and "|" in line:
                result.rows[line] = None
                is_schedule = table.re is _SCHEDULE
                scope, _, body = line.partition("|")
                if not is_schedule and not re.fullmatch(r"[\w·-]{1,12}", scope.strip()):
                    continue
                if row := _ASSIGNED.fullmatch(line if is_schedule else body.strip()):
                    prefix = table[1] if is_schedule else scope.strip()
                    if not _EXCLUDE.search(prefix + row[2]):
                        title = (prefix + " " if prefix and prefix not in row[2] else "") + row[2]
                        result.rows[line] = Binding(title, (line,), re.escape(_key(title)), planned=row[1])
                continue
            table = None
            if columns and (row := _ROW.fullmatch(line)):
                who, subject, action = row.groups()
                result.rows[line] = None
                if who == "你" and not _EXCLUDE.search(subject + action):
                    kind = columns[1]
                    pattern = rf"(?:{when})?(?:把|将)?{re.escape(_key(subject))}(?:{kind})?{action}"
                    result.rows[line] = Binding(f"把{subject}{kind}{action}", (line,), pattern, planned=when)
                continue
            columns = _COLUMNS.fullmatch(line)
            if columns:
                caption = _CAPTION.fullmatch(lines[i-1]) if i else None
                when = caption[1] if caption else ""
                reader = False
                continue
            if _READER.fullmatch(line):
                reader = True
                continue
            if reader and (match := _OPEN.fullmatch(line)):
                key, when, verb, obj, amount, unit = match.groups()
                result.rows[line] = None
                if key in opened:
                    duplicate.add(key)
                elif not _EXCLUDE.search(obj) and int(amount):
                    opened[key] = (verb, obj, when, amount, unit, [line], [index])
                continue
            reader = False
            change = _CHANGE.fullmatch(line)
            edit = change or _CANCEL.fullmatch(line)
            if not edit or edit[1] not in opened:
                continue
            key = edit[1]
            verb, obj, when, amount, unit, spans, pages = opened[key]
            if edit[2] != obj:
                continue
            result.rows[line] = None
            if not change:
                # A later time edit alone cannot bring a cancelled assignment back.
                duplicate.add(key)
                continue
            spans.append(line)
            pages.append(index)
            opened[key] = (verb, obj, change[3], change[4] or amount, change[5] or unit, spans, pages)
    for key, (verb, obj, when, amount, unit, spans, pages) in opened.items():
        if key in duplicate:
            continue
        title = f"{key} {verb}{obj} {amount} {unit}"
        pattern = rf"(?:{re.escape(key)})?(?:{when})?{verb}{obj}{amount}{unit}"
        result.rows[spans[-1]] = Binding(title, tuple(reversed(spans)), pattern, planned=when)
        result.origins[spans[-1]] = tuple(dict.fromkeys(pages))
    return result
