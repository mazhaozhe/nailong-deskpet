"""Project validated actions into the editable preview, outside the LLM schema."""
from __future__ import annotations

import re
from datetime import date, datetime

from . import clock, notice_rules
from .notice_actions import CONDITION
from .schemas import NoticeItemMeta, NoticeParseResponse, NoticeTimeFact


_DAY = rf"(?:{notice_rules._RELATIVE_LABEL}|[今明][晨早晚]|\d{{4}}[-年]\d{{1,2}}[-月]\d{{1,2}}日?)"
_PERIOD = r"(?:清晨|早上|上午|中午|下午|傍晚|晚上|晚间|凌晨|全天|晚)"
_CLOCK = r"(?:(?:\d{1,2}[:：]\d{2}|[零一二两三四五六七八九十\d]{1,3}\s*[点时](?:半|[一三]刻|[〇零一二三四五六七八九十\d]{1,3}分?)?)(?:左右|上下|前后)?)"
_STAMP = rf"{_DAY}(?!班|组|刊|版|档)\s*{_PERIOD}?\s*{_CLOCK}?\s*(?:(?:上课|开课|下课|上班|下班|开会|出发)前|之前|以前|前(?!台|往))?"
_START = re.compile(rf"^(?P<prefix>你要是|你如果|如果你|若你|如果|若|要是|请你?|你)?(?:在|于)?(?P<when>{_STAMP})[，,：:\s]*")
_CUTOFF = re.compile(rf"[，,]\s*(?:截止(?:时间)?|最迟|不晚于|截至)\s*[:：]?\s*{_STAMP}$")
_FOLLOW = re.compile(rf"[，,](?:在|于)?{_STAMP}(?=发给|发送给|交给|提交到|上传到|寄给)")
_ACTIVITY = re.compile(rf"^((?:你要是|你如果|如果你?|若你?|要是)(?:也)?参加){_STAMP}(?=[^，,]+[，,])")
_DATE_LABEL = re.compile(rf"^({notice_rules._RELATIVE_LABEL})(?=\s|$)")
_TRIGGER = re.compile(r"^等[^，,。]{2,48}(?=[，,](?:你)?再)")
_EVENT_DAY = re.compile(r"([\w·]{1,8}(?:期|日期|时间))([一二三四五六七八九十\d]{1,2})月"
                        r"([一二三四五六七八九十\d]{1,3})[日号](?=；|$)")


def _calendar_number(value: str) -> int:
    if value.isdecimal():
        return int(value)
    digits = "零一二三四五六七八九"
    if "十" in value:
        tens, _, units = value.partition("十")
        return digits.index(tens or "一") * 10 + digits.index(units or "零")
    return digits.index(value)


def _event_date(event: re.Match, base: date) -> str | None:
    try:
        month, day = _calendar_number(event[2]), _calendar_number(event[3])
        resolved = date(base.year + int(base.month == 12 and month == 1), month, day)
    except ValueError:
        return None
    return f"{resolved.isoformat()} {event[1]}" if resolved >= base else None


def _action(title: str, hint: str | None, due: datetime | None) -> str:
    """Remove only time positions represented separately, retaining condition words."""
    text = title.strip().rstrip("。")
    if due:
        text = _CUTOFF.sub("", text)
    if hint and (due or "；" in hint):
        text = _FOLLOW.sub("并", text)
        text = _ACTIVITY.sub(r"\1", text)
    if hint or due:
        match = _START.match(text)
        if match and (hint or not CONDITION.match(text)):
            after = text[match.end():]
            if after and not after.startswith(("的", "班", "版", "组", "镇")):
                text = (match["prefix"] or "") + after
    if hint and (trigger := _TRIGGER.match(text)) and hint == trigger[0]:
        text = re.sub(r"^[，,](?:你)?再", "", text[trigger.end():])
    return re.sub(r"^请(?:你)?(?=把|将)", "", text) or title


def _hint_fact(hint: str, anchor: str, *, activity: bool = False) -> NoticeTimeFact:
    if hint.endswith(" 之前") or hint.startswith("截止"):
        role = "deadline"
    elif hint.startswith(("等", "收到", "如果", "要是", "若", "只有")) or re.search(r" \w{2,14}[前后时]$", hint):
        role = "trigger"
    else:
        role = "activity" if activity else "schedule"
    precision = ("clock" if re.search(r"\d\d:\d\d", hint) else
                 "period" if re.search(_PERIOD, hint) else
                 "day" if re.fullmatch(r"\d{4}-\d\d-\d\d(?: 之前)?", hint)
                 or (activity and re.match(r"^\d{4}-\d\d-\d\d ", hint)) else "event")
    return NoticeTimeFact(role=role, value=hint, precision=precision, anchor_kind=anchor)


def _sitting_subject(source: str, evidence: str | None) -> str:
    if not evidence or "各" not in evidence or "一次" not in evidence or source.count(evidence) != 1:
        return ""
    before = source.partition(evidence)[0].rstrip()
    match = re.search(r"(《[^》\n]{1,32}》)是([\w·]{2,16})[。；\n]\s*(?:请你?|你)?$", before)
    if match and not re.search("不|取消|改期|作废|延期|示例|转述", match[2]):
        return match[1]
    return ""


def project(response: NoticeParseResponse, *, now: datetime, source_text: str,
            lineage: list[str | None] | None = None) -> NoticeParseResponse:
    """Resolve soft dates once. Receipt time alone never upgrades a hint to an alarm."""
    published = notice_rules.publication_dates(source_text)
    ambiguous = len(published) > 1 or (not published and re.search(r"旧截图|转述|转发自|旧通知", source_text))
    base = next(iter(published)) if len(published) == 1 else clock.shanghai_date(now)
    meta = []
    for i, item in enumerate(response.data.items):
        model_id = lineage[i] if lineage else None
        facts = []
        parts = []
        codes = ["verify"] if item.needs_review else []
        hint = item.time_hint
        if hint:
            anchor = "source"
            relative = _DATE_LABEL.match(hint)
            if event := _EVENT_DAY.match(hint):
                resolved = None if ambiguous else _event_date(event, base)
                if resolved and len(resolved + hint[event.end():]) <= 80:
                    item.time_hint = hint = resolved + hint[event.end():]
                    anchor = "published" if published else "received"
                else:
                    codes.append("time_unresolved")
            elif relative and not ambiguous:
                anchor = "published" if published else "received"
                resolved = "；".join(_DATE_LABEL.sub(
                    lambda m: notice_rules._relative_date(m[1], base).isoformat(), part)
                    for part in hint.split("；"))
                if len(resolved) <= 80:
                    item.time_hint = hint = resolved
                else:
                    codes.append("time_unresolved")
            elif relative:
                codes.append("time_unresolved")
            activity = bool(CONDITION.match(item.text) and (item.deadline_hint or "；" in hint))
            # Keep the single editable storage value; give the renderer individual roles.
            if "；" in hint:
                parts = [_hint_fact(part, "source" if part.startswith("截止") else anchor, activity=activity)
                         for part in hint.split("；") if part]
            facts.append(_hint_fact(hint, anchor, activity=activity))
        if item.deadline_hint:
            if hint and not CONDITION.match(item.text) and re.match(r"^\d{4}-\d\d-\d\d(?: |$)", hint):
                if hint[:10] > clock.shanghai_date(item.deadline_hint).isoformat():
                    item.needs_review = True
                    codes.append("time_conflict")
            facts.append(NoticeTimeFact(role="deadline", value=item.deadline_hint.isoformat(),
                                        precision="clock", anchor_kind="source"))
        title = _action(item.text, hint, item.deadline_hint)
        subject = _sitting_subject(source_text, item.action_evidence)
        if subject and subject not in title:
            title = subject + title
        meta.append(NoticeItemMeta(item_id=model_id or f"r{i}", origin="model" if model_id else "rules",
                                   action_text=title, time_facts=facts, time_parts=parts, review_codes=codes))
    response.item_meta = meta
    response.data.summary = "、".join(row.action_text for row in meta[:3])
    if len(meta) > 3:
        response.data.summary += f" 等 {len(meta)} 条"
    return response
