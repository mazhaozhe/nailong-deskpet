"""Closed assignment tables and uniquely numbered, revisable work records."""
from __future__ import annotations

from collections import Counter, defaultdict, deque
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


_FIELDS = {name: kind for kind, names in {
    "owner": "执行人 经手人 经办 经办人 负责人 办理人",
    "action": "动作 工作内容 条目 事项 任务 操作",
    "id": "编号 序号 组 组别 工单号",
    "when": "安排 时间 时段 执行时段 生效时段 执行时间",
    "due": "截止 截止时间 截止日期",
    "where": "地点 位置",
    "note": "说明 限制 注意事项 备注",
    "state": "状态",
    "meta": "来源 记录日期 制表人",
}.items() for name in names.split()}
_FORM_KEY = re.compile(r"^([\w·]{1,12})\s*[=:：＝]\s*(.+)$")
_INACTIVE = re.compile(r"取消|作废|撤销|已完成|已办理|无需|无须|不必|不需|不用|免交|示例|样例|参考|旧版|已转交|改由")
_ADDENDUM = re.compile(r"(?:补充|说明|限制)[：:]\s*([\w-]{1,16})\s+(.+)")


def _field_binding(values, evidence, ambiguous=False):
    action = values.get("action", "")
    main = re.split("[，,]", action, maxsplit=1)[0]
    if (values.get("owner") not in {"你", "您", "我方", "本人"} or not action
            or _INACTIVE.search(main + values.get("state", ""))
            or re.search(r"^(?:此项|该项|本项|任务)?已?(?:取消|作废|撤销|改由)", values.get("note", ""))
            or re.match(r"不要|别|禁止|勿|不再|是否|待定|无$|[-—]+$", action)):
        return None
    title = " ".join(filter(None, (values.get("id"), action)))
    for key in ("where", "note"):
        part = values.get(key)
        if part and part not in {"无", "-", "—"}:
            title += "，" + part
    when = values.get("when", "")
    if re.fullmatch(r"(?:无(?:指定)?时间|无|[-—]+)", when):
        when = ""
    return Binding(title, tuple(evidence), re.escape(_key(title)),
                   planned=when, timing=values.get("due", ""), needs_review=ambiguous)


def assignment_fields(text: str) -> dict[str, deque[Binding | None]]:
    """Bind explicit owner/action fields locally, without guessing a verb or the next row."""
    if not any(k in text for k, kind in _FIELDS.items() if kind == "owner"):
        return {}
    lines = [line.strip().rstrip("。；;") for line in text.splitlines()]
    if any(re.match(r"^(?:以下.{0,5})?(?:示例|样例|演示|旧通知|原表|模板)", line) for line in lines):
        return {}
    edits = {}
    for line in lines:
        if match := _ADDENDUM.fullmatch(line):
            edits.setdefault(match[1], []).append((line, match[2]))
    rows = defaultdict(deque)
    pending = []
    ids = Counter()
    i = 0
    while i < len(lines):
        line = lines[i]
        i += 1
        if _FORM_KEY.fullmatch(line):
            values, evidence = {}, {}
            start = i - 1
            while start < len(lines) and (pair := _FORM_KEY.fullmatch(lines[start])):
                kind = _FIELDS.get(pair[1])
                if kind in values or not kind:
                    break
                values[kind], evidence[kind] = pair[2], lines[start]
                start += 1
            i = max(i, start)
            if "owner" in values and "action" in values:
                anchor = evidence.pop("action")
                for part in evidence.values():
                    rows[part].append(None)
                rows[anchor].append(_field_binding(values, [anchor, *evidence.values()]))
            continue
        sep = "\t" if "\t" in line else "|" if "|" in line else None
        header = [cell.strip() for cell in line.split(sep)]
        if not sep and header:
            # PDF text extraction may place a title before the first column.
            # Only cut a caption at a date boundary or explicit punctuation.
            line = re.split(r"[。；，,]|(?<=\d)\s*日(?=\s*\w+ )", line)[-1].strip()
            header = line.split()
        keys = [_FIELDS.get(cell) for cell in header]
        if (None in keys or len(set(keys)) != len(keys) or
                not {"owner", "action"} <= set(keys)):
            continue
        rows[lines[i-1]].append(None)
        while i < len(lines):
            body = lines[i]
            cells = [cell.strip() for cell in body.split(sep)]
            if (not sep and keys[-1] in ("when", "due") and len(cells) == len(keys)+1
                    and re.fullmatch(r"\d{1,2}:\d\d", cells[-1])):
                cells[-2:] = [" ".join(cells[-2:])]
            if len(cells) != len(keys) or cells == header:
                break
            values = dict(zip(keys, cells))
            if not re.fullmatch(r"[\w·-]{1,16}", values["owner"]):
                break
            pending.append((body, values))
            ids[values.get("id")] += 1
            i += 1
    for key, notes in edits.items():
        if key in ids:
            for note, _ in notes:
                rows[note].append(None)
    for body, values in pending:
        evidence = [body]
        key = values.get("id")
        amendments = edits.get(key, ())
        ambiguous = bool(amendments and ids[key] > 1)
        if amendments and not ambiguous:
            evidence.extend(note for note, _ in amendments)
            clauses = [clause for _, clause in amendments]
            values["note"] = "，".join(filter(None, (values.get("note"), *clauses)))
        rows[body].append(_field_binding(values, evidence, ambiguous))
    return rows


@dataclass
class Records:
    rows: dict[str, Binding | None] = field(default_factory=dict)
    origins: dict[str, tuple[int, ...]] = field(default_factory=dict)
    conflicts: set[str] = field(default_factory=set)
    timing_changes: dict[str, dict[str, tuple[int, str, str]]] = field(default_factory=dict)


def collect_records(blocks: Sequence[str], *, materials: Sequence[str] | None = None) -> Records:
    """A time header is block-local. Only a unique ID+object can join distant blocks."""
    result = Records()
    if len(blocks) > 1 and any("顺延" in b for b in blocks):
        section_deliveries(blocks, result)
    if not any("|" in b or ("-" in b and "你" in b) for b in blocks):
        return result
    opened = {}
    duplicate = set()
    edits = []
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
            if not edit or (materials is None and edit[1] not in opened):
                continue
            edits.append((index, line, edit, edit[1] in opened))
    revisions = {}
    for index, line, edit, seen in edits:
        key = edit[1]
        if key not in opened:
            continue
        verb, obj, when, amount, unit, spans, pages = opened[key]
        if edit[2] != obj:
            continue
        source = materials[index] if materials else ""
        if not seen and materials and source == materials[pages[0]]:
            continue
        result.rows[line] = None
        if edit.re is _CANCEL:
            duplicate.add(key)
            continue
        # Only pages within one material are ordered. Independent edits must agree.
        versions = revisions.setdefault(key, {})
        _, prior_amount, prior_unit = versions.get(source, (when, amount, unit))
        versions[source] = edit[3], edit[4] or prior_amount, edit[5] or prior_unit
        if materials:
            result.timing_changes.setdefault(spans[0], {})[source] = (index, line, edit[3])
        spans.append(line)
        pages.append(index)
    for key, (verb, obj, when, amount, unit, spans, pages) in opened.items():
        if key in duplicate:
            continue
        versions = set(revisions.get(key, {}).values())
        if len(versions) == 1:
            when, amount, unit = versions.pop()
        elif versions:
            when = ""
            amount = unit = ""
            result.conflicts.add(spans[0])
        if materials:
            # Bind to the original so a repeated edit cannot create two tasks.
            spans = spans[1:] + spans[:1]
        title = f"{key} {verb}{obj} {amount} {unit}".rstrip()
        pattern = rf"(?:{re.escape(key)})?(?:{when})?{verb}{obj}{amount}{unit}"
        result.rows[spans[-1]] = Binding(title, tuple(reversed(spans)), pattern, planned=when)
        result.origins[spans[-1]] = tuple(dict.fromkeys(pages))
    return result
