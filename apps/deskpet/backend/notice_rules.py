"""apps.deskpet.backend.notice_rules —— 规则兜底（通知拆分 + 口语待办）

阶段 3 起是「降级链终点」：模型可用时 notice/parse 走 LlmGateway，
模型不可用 / 校验不过 / 超成本上限时回落到这里的规则版——
路由路径、请求体、响应 schema 都不动，只换 degraded/degrade_reason。

分类规则（验收标准写死，不画大饼）：
    支持 4 个类别：deliverable / format / deadline / other
    关键词表见 RULES。结果仍是契约里的 ChecklistItem 列表，字段类型不改。
"""

from __future__ import annotations

import re
import unicodedata
from datetime import date, datetime, time, timedelta

from apps.deskpet.backend import clock
from apps.deskpet.backend.models import ChecklistItem, NoticeParseResult, VoiceParseResult
from apps.deskpet.backend.notice_actions import CONDITION, explicit_request, find_actions, pending_cutoff
from apps.deskpet.backend.notice_records import Records
from apps.deskpet.backend.notice_decisions import COMPLEX_ROW, ISO_MINUTE, TRANSFER


# 关键词 → 类别（顺序敏感：先匹配的优先）
RULES: list[tuple[str, str]] = [
    ("提交|交|上传|发送|发布|上交", "deliverable"),
    ("模板|格式|排版|字数|页数|大小|pdf|docx|pptx|markdown", "format"),
    ("deadline|截止|截至|之前|前交|日内|号前|点前", "deadline"),
    ("合照|照片|风采|队员|团队|成员", "format"),   # 作业素材归 format
]

_CATEGORIES = [(re.compile(pattern), category) for pattern, category in RULES]

_CUTOFF_BEFORE = re.compile(r"(?:截止(?:时间)?(?:为|是|至|到)?|截至|最迟(?:别超过|不超过)?|最晚|不晚于|\bdeadline|\bdue(?:\s+on)?)\s*:?\s*$", re.I)
_CUTOFF_AFTER = re.compile(r"\s*(?:之前|以前|前(?![台往])|截止)")
_DATE_WITH_YEAR = r"(\d{4})\s*(?:年|[-/])\s*(\d{1,2})\s*(?:月|[-/])\s*(\d{1,2})(?!\d)"
_EXPLICIT_DATE = re.compile(r"(?<!\d)" + _DATE_WITH_YEAR)
_PUBLICATION_DATE = re.compile(
    r"(?:发消息是|消息日期|通知日期|发布日期|发布时间|发布于|发于)\s*[:：]?\s*" + _DATE_WITH_YEAR
)
_RELATIVE_LABEL = r"今天|明天|次日|后天|(?:本|这|下)?(?:周|凋|星期)[一二三四五六日天]"
_REVOKED = re.compile(r"(?:已(?:经)?|现已)(?:作废|取消|失效)")
_TIME_PART = (
    r"(?:T|(?P<period>下午|傍晚|晚上|中午|早上|上午|凌晨))?\s*(?P<hour>\d{1,2}):(?P<minute>\d{2})"
    r"(?::(?P<second>\d{2}))?(?:\s*(?P<zone>[Zz]|(?i:UTC|GMT)(?![A-Za-z])|[+-]\d{2}:?\d{2}))?"
    r"(?![\d:+Zz-]|\s*(?i:UTC|GMT)[+-])"
)
_ITEM_DATETIME = re.compile(
    r"(?<![\d/-])(?:(?P<year>\d{4})\s*[-/年]\s*)?(?P<month>\d{1,2})(?:[-/]|\s*月\s*)"
    r"(?P<day>\d{1,2})(?:\s*[日号])?\s*(?:\((?:周|星期)[一二三四五六日天]\)\s*)?"
    + _TIME_PART
)
_RELATIVE_DATETIME = re.compile(rf"(?P<label>{_RELATIVE_LABEL})\s*" + _TIME_PART)
_WHEN = re.compile(
    rf"(?P<label>{_RELATIVE_LABEL})(?!班|组|版|刊|档)|(?<![\d/-])(?:(?P<year>\d{{4}})\s*[-/年]\s*)?"
    r"(?P<month>\d{1,2})\s*(?:[-/]|月)\s*(?P<day>\d{1,2})(?!\d)\s*[日号]?"
    r"(?:\s*\((?:周|星期)[一二三四五六日天]\))?"
)
_HUMAN_CLOCK = re.compile(
    r"(凌晨|早上|上午|中午|下午|傍晚|晚上|晚间)?\s*(\d{1,2}|[一二两三四五六七八九十]{1,3})"
    r"\s*(?:[:：](\d{2})|(?:点|时(?!间))(?:钟)?(?:(\d{1,2}|[零〇一二三四五六七八九十]{1,3})(?!刻)分?|(半|[一三]刻))?)"
)
_HOURS = "零 一 二 三 四 五 六 七 八 九 十 十一 十二 十三 十四 十五 十六 十七 十八 十九 二十 二十一 二十二 二十三".split()
_PRIOR_EVENT = re.compile(r"(?P<person>我|他|她|你|自己)?(?P<event>下课|来取|取走)前|(?=.*(?:提前|先))(?=.*(?:放到|留在))")


def _calendar_dates(text: str, pattern: re.Pattern[str]) -> set[date]:
    dates = set()
    for match in pattern.finditer(text):
        try:
            dates.add(date(*(int(part) for part in match.groups())))
        except ValueError:
            continue
    return dates


def publication_dates(text: str) -> set[date]:
    dates = _calendar_dates(text, _PUBLICATION_DATE)
    if not dates and text[:1].isdigit():
        header = re.match(_DATE_WITH_YEAR + r"日?(?:[（(]周.[）)])?\s*(?:[\u4e00-\u9fff]{0,8}(?:通知|更新))?(?:[:：，,]|(?=今晚))", text)
        if header:
            dates.update(_calendar_dates(header[0], _EXPLICIT_DATE))
    return dates


def explicit_dates(text: str) -> set[date]:
    return _calendar_dates(text, _EXPLICIT_DATE)


def mentions_revocation(text: str) -> bool:
    return bool(_REVOKED.search(text))


def _relative_date(label: str, published: date) -> date:
    if label == "次日":
        return published + timedelta(days=1)
    if label in ("今天", "明天", "后天"):
        return published + timedelta(days=("今天", "明天", "后天").index(label))
    weekday = "一二三四五六日".index(label[-1].replace("天", "日"))
    offset = weekday - published.weekday()
    if label.startswith("下"):
        offset += 7
    elif not label.startswith(("本", "这")):
        offset %= 7
    return published + timedelta(days=offset)


def _minutes(token: str) -> int:
    if token.isdecimal():
        return int(token)
    digits = "零一二三四五六七八九"
    if token.startswith(("零", "〇")) and len(token) == 2:
        return digits.index(token[1])
    tens, sep, units = token.partition("十")
    if sep and len(tens) <= 1 and len(units) <= 1:
        return (digits.index(tens) if tens else 1) * 10 + (digits.index(units) if units else 0)
    if len(token) == 1:
        return digits.index(token)
    raise ValueError("invalid minute")


def clock_from_quote(quote: str) -> time | None:
    matches = list(_HUMAN_CLOCK.finditer(quote))
    if len(matches) != 1:
        return None
    period, hour_text, colon_minutes, minutes, fraction = matches[0].groups()
    following = quote[matches[0].end():]
    if following and following[0] in "零〇一二两三四五六七八九十半刻分多过左右镇村路街巷":
        return None
    try:
        hour = int(hour_text) if hour_text.isdecimal() else _HOURS.index(hour_text.replace("两", "二"))
        minute = _minutes(colon_minutes or minutes or "0") if fraction is None else {"半": 30, "一刻": 15, "三刻": 45}[fraction]
        if period in {"傍晚", "晚上", "晚间"} and hour == 12:
            return None
        if period in {"中午", "下午", "傍晚", "晚上", "晚间"} and 0 < hour < 12:
            hour += 12
        elif period == "凌晨" and hour == 12:
            hour = 0
        return time(hour, minute)
    except ValueError:
        return None


def _matched_date(fields: dict, published: date | None, today: date) -> date | None:
    label = fields.get("label")
    if label:
        return _relative_date(label, published) if published else None
    day = date(int(fields["year"] or (published or today).year), int(fields["month"]), int(fields["day"]))
    if not fields["year"] and day < (published or today):
        if (published or today).month == 12 and day.month == 1:
            return day.replace(year=day.year + 1)
        if published:
            return None
    return day


def extract_item_deadline(text: str, *, published: date | None = None) -> datetime | None:
    """Use an explicit cutoff only when this item contains one unambiguous date and time."""
    text = unicodedata.normalize("NFKC", text)
    if mentions_revocation(text):
        return None
    now = clock.real_now()
    deadlines = set()
    patterns = (_ITEM_DATETIME,) if published is None else (_ITEM_DATETIME, _RELATIVE_DATETIME)
    for pattern in patterns:
        for match in pattern.finditer(text):
            if not (_CUTOFF_BEFORE.search(text[:match.start()]) or _CUTOFF_AFTER.match(text, match.end())):
                continue
            fields = match.groupdict()
            hour = int(fields["hour"])
            if fields["period"] in {"傍晚", "晚上"} and hour == 12:
                return None
            if fields["period"] in {"下午", "傍晚", "晚上"} and 1 <= hour < 12:
                hour += 12
            if fields["period"] == "凌晨" and hour == 12:
                hour = 0
            zone = fields["zone"]
            offset = zone.upper() if zone else now.strftime("%z")
            if offset in {"UTC", "GMT"}:
                offset = "Z"
            time_part = f"{hour:02d}:{fields['minute']}:{fields['second'] or '00'}{offset}"
            try:
                day = _matched_date(fields, published, now.date())
                if day is not None:
                    deadlines.add(datetime.fromisoformat(f"{day.isoformat()}T{time_part}"))
            except ValueError:
                return None
    return next(iter(deadlines)) if len(deadlines) == 1 else None


def _expand_periods(text: str) -> str:
    return re.sub(r"([今明])([早晨晚])", lambda m: m[1] + ("天晚上" if m[2] == "晚" else "天早上"), text)


def _timing(text: str, published: date | None, *, preceding: str = "") -> tuple[datetime | None, str | None]:
    text = _expand_periods(text)
    conditional = bool(CONDITION.match(text))
    text = CONDITION.sub("", text, count=1)
    deadline = extract_item_deadline(text, published=published)
    if deadline is not None:
        return (None, f"{clock.format_local_deadline(deadline)} 之前") if conditional else (deadline, None)
    if mentions_revocation(text):
        return None, None
    followup = _PRIOR_EVENT.search(text) if preceding else None
    linked = bool(followup and (followup["event"] in preceding if followup["event"] else re.search(r"取走|来取|收走", preceding)))
    if linked and (followup["person"] in {"你", "自己"} or (followup["person"] == "我" and "我" not in preceding)):
        linked = False
    if linked and followup["event"] and not followup["person"]:
        owner = re.split(r"[，,。]|赶在|要在|请在|务必在|等到", text[:followup.start()])[-1]
        if owner and owner not in preceding:
            linked = False
    attendance = bool(preceding and re.search(r"会议(?:调整到|改到|定在|安排在)", preceding)
                      and re.search(r"参加|出席|到场", text) and not _WHEN.search(text))
    time_text = unicodedata.normalize("NFKC", preceding if linked or attendance else text)
    dates = [m for m in _WHEN.finditer(time_text)
             if not (time_text[m.end():].startswith("的") and
                     re.search(r"(?:进|入|给|到|用|看|写|在|于|查|交|发)$", time_text[:m.start()].rstrip()))]
    if not dates:
        event_hint = re.search(r"下班前|下班后|下课后|下课前|来取前|取走前", time_text)
        exact = clock_from_quote(time_text)
        return None, event_hint[0] if event_hint else (f"{exact:%H:%M}" if exact else None)
    if len(dates) != 1:
        return None, None
    match = dates[0]
    now = clock.real_now()
    try:
        day = _matched_date(match.groupdict(), published, now.date())
    except ValueError:
        return None, None
    tail = re.split(r"[，,|。；;]", time_text[match.end():], maxsplit=1)[0]
    exact = clock_from_quote(tail)
    clock_match = _HUMAN_CLOCK.search(tail)
    period = re.match(r"\s*(凌晨|清晨|早上|上午|中午|下午|傍晚|晚上|晚间|全天|晚(?!间|上))", tail)
    marker = clock_match or period
    after = tail[marker.end():] if marker else tail
    approximate = clock_match and re.match(r"\s*(左右|上下|前后)", after)
    if approximate:
        after = after[approximate.end():]
        exact = None
    cutoff = bool(linked or _CUTOFF_BEFORE.search(time_text[:match.start()]) or _CUTOFF_AFTER.match(after))
    if linked and not conditional:
        linked_deadline = extract_item_deadline(f"截止 {time_text[match.start():]}", published=published)
        if linked_deadline is not None:
            return linked_deadline, None
    if not cutoff and day and clock_match and re.match(r"交.{1,12}给", after):
        cutoff = True
    if not conditional and cutoff and day and exact and clock_match and not re.search(r"[:：]|左右|大约|差不多|(?:UTC|GMT)|[+-]\d", tail, re.I):
        return datetime.combine(day, exact, tzinfo=now.tzinfo), None
    date_label = day.isoformat() if day else match[0].strip().replace("凋", "周")
    if event := re.match(r"\s*((?:上班|下班|上课|开课|下课|开会|出发)[前后])", tail):
        return None, f"{date_label} {event[1]}"
    if exact and clock_match:
        date_label += f" {exact:%H:%M}"
    elif clock_match:
        date_label += f" {clock_match[0].strip()}" + (approximate[1] if approximate else "")
    elif period:
        date_label += " " + ("晚上" if period[1] == "晚" else period[1])
    return None, f"{date_label} 之前" if cutoff else date_label


_SHIFTED_CUTOFF = re.compile(r"(?:期限|截止(?:时间|日期)?)从[^，,。；]{4,42}?(?:挪到|改为|延至|推迟到)([^，,。；]+)")


def quoted_cutoff(text: str, *, contexts: list[str] | None = None) -> datetime | None:
    """A surrounding cutoff label may qualify only a fully cited replacement timestamp."""
    if mentions_revocation(text):
        return None
    if not re.search(r"期限|截止|最晚|最迟|不晚于", text) and not contexts:
        return None
    revisions = set()
    for context in contexts or [text]:
        for revision in _SHIFTED_CUTOFF.finditer(context):
            new = revision[1]
            day, hour = _WHEN.match(new), _HUMAN_CLOCK.search(new)
            if not day or not hour or hour.start() < day.end():
                return None
            stamp = new[:hour.end()]
            if stamp not in text or len(explicit_dates(stamp)) != 1:
                return None
            revisions.add(_timing("截止" + new, None)[0])
    if revisions:
        return revisions.pop() if len(revisions) == 1 else None
    if not re.search(r"期限|截止|最晚|最迟|不晚于", text):
        return None
    if len(explicit_dates(text)) != 1 or len(_HUMAN_CLOCK.findall(text)) != 1:
        return None
    return _timing(text, None)[0]


def _classify_line(line: str) -> str:
    for pattern, category in _CATEGORIES:
        if pattern.search(line):
            return category
    return "other"


def extract_deadline_hint(text: str, *, require_time: bool = False) -> datetime | None:
    """Legacy entry point. An unknown time is never an end-of-day alarm."""
    return extract_item_deadline(text)


# Single-line, unconditional deliveries with complete ISO times. Any unsupported
# row invalidates the shortcut for the whole notice (including later revisions).
_SIMPLE_OBJECT = r"(?:提交|上传|发送|上交)[\u4e00-\u9fffA-Za-z0-9 _-]{1,90}"
_DIRECT_ROW = re.compile(
    rf"(?:请(?:在|于)({ISO_MINUTE})前({_SIMPLE_OBJECT})"
    rf"|(请?{_SIMPLE_OBJECT})[，,]\s*截止[：:]?\s*({ISO_MINUTE})(?:[，,]使用 [A-Za-z0-9]+)?"
    rf"|({_SIMPLE_OBJECT}) \| 截止：({ISO_MINUTE}) \| ([A-Za-z0-9]+))")


def direct_deliveries(text: str, *, reference_date: date | None = None) -> list[ChecklistItem] | None:
    if COMPLEX_ROW.search(text) or ("\n" not in text and not TRANSFER.fullmatch(text.strip().removesuffix("。"))):
        return None
    items = []
    times = {}
    schedules = {}
    seen = set()
    for row in text.splitlines():
        row = row.strip().removesuffix("。")
        if not items and " | " in row and row.partition(" | ")[0] in {"任务", "交付事项", "事项", "提交事项"}:
            continue
        if not row:
            continue
        transfer = TRANSFER.fullmatch(row)
        if transfer:
            action = transfer["action"]
            stamp = transfer["day"] or transfer["due"]
            if stamp not in schedules:
                schedules[stamp] = _timing("截止 " + stamp if transfer["due"] else stamp, reference_date)
            if (action, stamp) not in seen:
                seen.add((action, stamp))
                due, hint = schedules[stamp]
                items.append(ChecklistItem(text=action, category=_classify_line(action),
                                           action_evidence=row, deadline_hint=due, time_hint=hint))
            continue
        match = _DIRECT_ROW.fullmatch(row)
        if not match:
            return None
        stamp = match[1] or match[4] or match[6]
        if stamp not in times:
            try:
                times[stamp] = datetime.fromisoformat(stamp + "+08:00")
            except ValueError:
                return None
        title = match[2] or (row if match[3] else f"{match[5]}，{match[7]}")
        if (title, stamp) not in seen:
            seen.add((title, stamp))
            items.append(ChecklistItem(text=title, category="deliverable", action_evidence=row,
                                       deadline_hint=times[stamp]))
    return items


def apply_shift(deadline: datetime | None, shift: timedelta | None) -> tuple[datetime | None, str | None]:
    if deadline is None or shift is None:
        return deadline, None
    try:
        return deadline + shift, None
    except OverflowError:
        return None, "改期超出日期范围，请核对"


def linked_time(planned: str, cutoff: str, published: date | None):
    """Resolve the preparation and its dependent delivery independently."""
    if planned.startswith(("等", "如果", "若", "只有", "要是")) or planned.endswith("；截止另行通知") or planned == "截止时间待确认":
        return None, planned
    when, _, trigger = planned.partition(" ")
    _, hint = _timing(when, published)
    if hint and trigger:
        hint += " " + trigger
    deadline, limit = _timing(cutoff, published) if cutoff else (None, None)
    if limit:
        hint = "；".join(part for part in (hint, limit) if part)
    return deadline, hint


def _schedule(action, timing_text, published, deadline, hint):
    """Keep a verified activity or preparation time alongside a delivery cutoff."""
    condition = CONDITION.match(action.title)
    if condition and not hint and explicit_request(action.evidence):
        _, event = _timing(condition[0].rstrip("，, "), published)
        if event:
            hint = event
    if condition and not hint and not deadline and re.match(r"^(?:如果|若|要是)有人(?:来|要|想|提出|申请)", condition[0]):
        hint = condition[0].rstrip("，, ")
    if not hint and not deadline:
        # A context binding can carry the time in its title while the action
        # citation itself consists of just the assigned step.
        if re.match(rf"(?:{_RELATIVE_LABEL}|[今明][晨早晚])", action.title):
            _, hint = _timing(action.title, published)
        if not hint and (trigger := re.match(r"^(等[^，,。]{2,48})[，,](?:你)?再", action.title)):
            hint = trigger[1]
    if not condition and re.search("[，,]", timing_text):
        first, follow = re.split("[，,]", timing_text, maxsplit=1)
        if (_WHEN.search(first) and _WHEN.search(follow)
                and re.search(r"前(?:发给|发送给|交给|提交到|上传到|寄给)", follow)):
            due, soft_cutoff = _timing(follow, published)
            _, planned = _timing(first, published)
            if due and planned:
                deadline, hint = due, planned
            elif soft_cutoff and planned and soft_cutoff.endswith("之前"):
                hint = f"{planned}；{soft_cutoff}"
    return deadline, hint


_EVENT_ORDER = re.compile(
    r"(?:赶?在|等到)(?P<actor>我|你|他|她|[\u4e00-\u9fff]{1,4}(?:老师|同学|主任))"
    r"(?:的)?(?P<event>[\u4e00-\u9fff]{2,12}?)(?:之|以)?前(?=[，,把将请]|[\u4e00-\u9fff])")


def _local_event_order(text, evidence, published):
    """Only an explicit order on a uniquely attributed event supports a hard cutoff."""
    order = _EVENT_ORDER.search(evidence)
    if not order or re.search(r"如果|假设|例如|比如|举例|转述|旧截图|转发自", text):
        return None, None
    actor, event = order["actor"], order["event"]
    link = order[0]
    candidates = []
    for line in re.split(r"[。；;\r\n]", text):
        if event not in line:
            continue
        if re.search(r"取消|改为|改到|改期|作废|延期|推迟|提前到", line):
            return None, link
        if link in line or re.search(r"待定|还没定|未定|大概|约|左右|前后|[?？]|UTC|GMT", line):
            continue
        dates = list(_WHEN.finditer(_expand_periods(line)))
        value = clock_from_quote(_expand_periods(line))
        if len(dates) != 1 or not value:
            continue
        # Strip only the evidenced day and clock. The remaining clause
        # must have the same subject and predicate, not just the same event word.
        skeleton = _HUMAN_CLOCK.sub("", _WHEN.sub("", _expand_periods(line)))
        skeleton = re.sub(r"[\s，,]", "", skeleton)
        if not re.fullmatch(re.escape(actor) + r"(?:将|会|定于|在|于)?" + re.escape(event), skeleton):
            continue
        if not published and not dates[0]["year"]:
            return None, link
        try:
            day = _matched_date(dates[0].groupdict(), published, published or clock.real_now().date())
        except (ValueError, OverflowError):
            return None, link
        if day:
            candidates.append((datetime.combine(day, value, tzinfo=clock.real_now().tzinfo), line.strip()))
    return candidates[0] if len(candidates) == 1 else (None, link)


def parse_notice_by_rules(notice_text: str, *, extract_deadline: bool = True,
                          reference_date: date | None = None, records: Records | None = None) -> NoticeParseResult:
    """Keep requests and their constraints, excluding surrounding conversation."""
    if extract_deadline and (direct := direct_deliveries(notice_text, reference_date=reference_date)) is not None:
        return _notice_result(direct)
    anchors = publication_dates(notice_text) if extract_deadline else set()
    published = next(iter(anchors)) if len(anchors) == 1 else (reference_date if not anchors else None)
    items: list[ChecklistItem] = []
    seen = set()
    for action in find_actions(notice_text, records=records):
        timing_text = action.timing_evidence or action.evidence
        conditional = bool(CONDITION.match(action.evidence))
        response = explicit_request(action.evidence) if conditional else None
        if response and response.timing:
            timing_text = response.timing
        unset = extract_deadline and pending_cutoff(timing_text)
        deadline = hint = None
        if unset:
            hint = timing_text
        elif extract_deadline and action.planned:
            deadline, hint = linked_time(action.planned, action.timing_evidence, published)
        elif extract_deadline:
            deadline, hint = _timing(timing_text, published, preceding=action.preceding)
            if not deadline and "从" in timing_text and _SHIFTED_CUTOFF.search(timing_text):
                if shifted := quoted_cutoff(timing_text):
                    deadline, hint = shifted, None
            if conditional and deadline and not response:
                deadline, hint = None, f"{clock.format_local_deadline(deadline)} 之前"
            deadline, hint = _schedule(action, timing_text, published, deadline, hint)
        time_evidence = None
        if extract_deadline and not conditional and _EVENT_ORDER.search(action.evidence):
            event_due, proof = _local_event_order(notice_text, action.evidence, published)
            if not deadline and event_due:
                deadline, hint, time_evidence = event_due, None, proof
            elif not deadline and not hint and proof:
                hint = proof
        if deadline and action.shift is not None:
            deadline, hint = apply_shift(deadline, action.shift)
        title = action.title
        if "语音转录" in title:
            title = title.replace("签到婊", "签到表")
        if deadline is not None and " | " in title:
            title = "，".join(field.strip() for field in title.split(" | ") if field.strip() and not field.lstrip().startswith("截止："))
        key = (title, deadline, hint)
        if key in seen:
            continue
        seen.add(key)
        items.append(ChecklistItem(
            text=title, category=_classify_line(title), deadline_hint=deadline, time_hint=hint,
            time_evidence=time_evidence[:240] if time_evidence else None, action_evidence=action.evidence[:240],
            needs_review=bool(action.needs_review or conditional or action.evidence.startswith("只有") or unset or hint == "截止时间待确认" or (hint and re.search(r"(?:晚上|傍晚|晚间)\s*(?:12|十二)\s*(?:[:：]|点|时)", hint)))))

    return _notice_result(items)


def _notice_result(items):
    # The legacy whole-notice field is safe only when every action shares that cutoff.
    deadlines = {item.deadline_hint for item in items}
    deadline = next(iter(deadlines)) if len(deadlines) == 1 else None
    summary = "、".join(i.text for i in items[:3])
    if len(items) > 3:
        summary += f" 等 {len(items)} 条"

    return NoticeParseResult(
        items=items, summary=summary, deadline_hint=deadline)


def parse_voice_by_rules(text: str) -> VoiceParseResult:
    """一句话变待办的规则兜底（from_voice 降级链终点，不许留 500）。

    本期不做语音识别：text 即转写文本或用户直接敲的一句话。
    标题=原句去多余空白（截 200 字）；截止时间复用日期关键词规则；
    置信度给低分 0.6，让前端提示用户确认（模型版的对照值）。
    """
    title = re.sub(r"\s+", " ", text).strip()[:200] or text[:200]
    deadline = extract_item_deadline(text, published=publication_date_for_voice(text))
    return VoiceParseResult(title=title, deadline=deadline, confidence=0.6)


def publication_date_for_voice(text: str) -> date | None:
    dates = publication_dates(text)
    return next(iter(dates)) if len(dates) == 1 else None
