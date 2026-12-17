"""Bind explicit list headers and form fields without rewriting the source text."""
from __future__ import annotations

from dataclasses import dataclass, replace
from datetime import timedelta
import re

from apps.deskpet.backend.notice_offsets import adjustment


@dataclass(frozen=True)
class LayoutItem:
    text: str
    action: str
    timing: str
    subject: str
    destination: str
    number: str = ""
    shift: timedelta | None = None
    revision: str = ""
    route: str = ""
    label: str = ""

    def cites_numbered_row(self, quote: str, title: str) -> bool:
        """Match the whole route. A cited or displayed ID must agree with the row."""
        if self.revision:
            citation = "".join(quote.split()).rstrip("。")
            source = "".join(self.action.split())
            update = "".join(self.revision.split())
            shared = source.partition("。")[2]
            action = re.search(r"(?:把|将)[两二三四五六七八九十\d]+单(?:都|均).+$", shared)
            valid = {source, shared, update, re.split("[，,]", update, maxsplit=1)[0]}
            if action:
                valid.add(action[0])
            if not citation or citation not in valid:
                return False
            # ID and material may trade places. Consume every other character
            # as a verified label, a classifier, or the exact delivery route.
            main = "".join(title.split()).rstrip("。")
            main = re.sub(r"[（(]([^()（）]+)[）)]", r"\1", main)
            number = rf"(?:{re.escape(self.label)})?{self.number}号?"
            item = re.escape(self.subject)
            unit = r"(?:(?:那|这)?一?单|的)?"
            return bool(self.route and re.fullmatch(
                rf"(?:把|将)?(?:{number}{unit}{item}|{item}{number}){unit}{re.escape(self.route)}", main))
        route = _ROW_NUMBER.sub("", self.action)
        if quote.strip().rstrip("。") not in (self.action, route):
            return False
        main = re.split("[（(]", title, maxsplit=1)[0].strip().rstrip("。")
        if main not in (route, self.action):
            return False
        return all(token == self.number for token in re.findall(r"第?(\d+)号", title))


_NUMBER = re.compile(r"^(?:[①-⑳]|\d{1,3}[、.)])\s*")
_BULLET = re.compile(r"^[-•▪]\s*(.+)$")
_BLOCKED = re.compile(r"示例|范例|样例|取消|作废|旧版|去年|上次|原定|已经|已交|已传|别再|不用|不要|无需|不必|不需要|暂不|禁止|请勿|仅供|如果|要是|负责|已完成|不再|撤回")
_STAMP = re.compile(r"(?:\d{4}[-年/])?\d{1,2}[-月/]\d{1,2}[日号]?\s*\d{1,2}[:：]\d{2}\s*(?:之前|前)?")
_HEADER = re.compile(r"请按(?:以下|下面的?|下列)(?:时间|节点|期限)(?:提交|交|上交)材料[，,]\s*收件人(?:均为|都是|为|是)([^，,。]{1,15})[。：:]?")
_UPLOAD = re.compile(r"(?:请|麻烦|你|轮到你)[^：:。；]{0,40}?(?:上传|传|提交)到([^：:，,。]{1,22}?)(?:就好|即可)?[：:]")
_SHARED = re.compile(r"(?:统一|共同|全部|所有|均|(?:[两二三四五六七八九十\d]+份)[^。]{0,6})(?:最后)?(?:截止时间|期限|截止)(?:都是|均为|为|是|[:：])?")
_FIELD = re.compile(r"(物品|材料|去向|交付地点|期限|截止时间|备注)[\s：:]+(.+)")


def _numbered(lines: list[str], recipient: str) -> list[LayoutItem]:
    if len(lines) % 2 or not lines:
        return []
    rows = []
    for header, action in zip(lines[::2], lines[1::2]):
        timing, count = _NUMBER.subn("", header, count=1)
        verb = re.fullmatch(r"(交|提交|上交)(?!给|到)([^。；，,]{1,30})", action)
        if not count or not _STAMP.fullmatch(timing) or not timing.endswith("前") or not verb:
            return []
        rows.append(LayoutItem(action + "给" + recipient, action, timing, verb[2], recipient))
    return rows


def _uploads(lines: list[str], destination: str) -> list[LayoutItem]:
    if len(lines) < 4 or not _SHARED.fullmatch(lines[-2]) or not _STAMP.fullmatch(lines[-1]):
        return []
    rows = []
    for line in lines[1:-2]:
        bullet = _BULLET.fullmatch(line)
        if not bullet or len(bullet[1]) > 50 or re.search(r"[，,。；：:]|不交|勿交|另行|免交", line):
            return []
        subject = bullet[1].strip()
        rows.append(LayoutItem("上传" + subject + "到" + destination, subject, lines[-1], subject, destination))
    return rows


def cited_upload(text: str, rows: list[LayoutItem], quote: str, title: str) -> str | None:
    """Check two separate citations against one complete shared upload list."""
    parts = quote.strip().splitlines()
    if len(parts) not in (1, 2) or len(rows) < 2:
        return None
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    heading = parts[0].strip().rstrip("：:")
    if not _UPLOAD.fullmatch(lines[0]) or not lines[0].rstrip("：:").endswith(heading):
        return None
    if len(parts) == 2:
        item = parts[1].strip()
        bullet = _BULLET.fullmatch(item)
        if not bullet or lines[1:-2].count(item) != 1:
            return None
        matches = [row for row in rows if row.subject == bullet[1]]
    else:
        # A header alone doesn't identify the object. Independently bind a
        # complete verb/object/destination triple to one actual bullet.
        matches = [row for row in rows if row.subject in title]
    if len(matches) != 1:
        return None
    row = matches[0]
    if not any(verb + row.destination in heading for verb in ("传到", "提交到", "件事")):
        return None
    subject, destination = re.escape(row.subject), re.escape(row.destination)
    verb = r"(?:上传|传|提交)"
    action = rf"(?:(?:将|把)?{subject}{verb}到|{verb}{subject}到){destination}"
    return row.action if re.fullmatch(action, title.strip().rstrip("。")) else None


def _card(lines: list[str]) -> list[LayoutItem]:
    fields = {}
    for line in lines:
        field = _FIELD.fullmatch(line)
        if not field or field[1] in fields:
            return []
        fields[field[1]] = field[2]
    subject = fields.get("物品") or fields.get("材料")
    action = fields.get("去向") or fields.get("交付地点", "")
    timing = fields.get("期限") or fields.get("截止时间", "")
    verb = re.fullmatch(r"(归还到|还到|交到|送到|寄到)([^，,。；]{1,24})", action)
    if not subject or not verb or not _STAMP.fullmatch(timing):
        return []
    return [LayoutItem("把" + subject + action, action, timing, subject, verb[2])]


_COUNTED_HEADER = re.compile(
    rf"([两二三四五六七八九十]|\d{{1,2}})件事(?:都|均)?(?:请你?|麻烦你?)?(?:在|于)?({_STAMP.pattern})(?:办完|完成|处理完)[：:]")
_WORK_HEADER = re.compile(
    r"(?:[\w·]{1,16})?给你的([两二三四五六七八九十]|\d{1,2})[张份个](?:工单|派工单|任务单)[，,]\s*"
    r"(?:原本|原先)?(?:都|均)(?:要|需|须)?在(\d{4}[-年/]\d{1,2}[-月/]\d{1,2}[日号]?\s*\d{1,2}(?:点(?:半)?|[:：]\d{2})前)"
    r"(?:办完|完成|处理完)[。：:]?")
_ROW_NUMBER = re.compile(r"^第?(\d{1,12})号[\s：:]+")
_ROW_EDIT = re.compile(r"第?(\d{1,12})号\s*(.+)")
_ROUTE = re.compile(r"(?:把|将)([^，。；,：:]{1,32}?)(上传到|传到|发给|发送给|送到|交给|交到)([^，。；,：:]{1,22})")


def _count(label: str) -> int:
    return int(label) if label.isdecimal() else "零一二三四五六七八九十".index(label.replace("两", "二"))


def _shared_deadline(lines: list[str], header: re.Match) -> list[LayoutItem]:
    label, timing = header.groups()
    count = _count(label)
    numbered = header.re is _WORK_HEADER
    if not timing.endswith("前") or count < 1 or len(lines) <= count:
        return []
    if not numbered and len(lines) != count + 1:
        return []
    result = []
    by_id = {}
    for line in lines[1:count + 1]:
        if numbered:
            tag = _ROW_NUMBER.match(line)
            if not tag or tag[1] in by_id:
                return []
            by_id[tag[1]] = len(result)
            number = tag[1]
            action = line[tag.end():]
        else:
            number = ""
            action = _NUMBER.sub("", line).lstrip("-•▪ ")
        match = _ROUTE.fullmatch(action)
        if not match or re.search(r"请勿|免交|不交|不发|别发|撤销|暂停", action):
            return []
        source = line if numbered else action
        result.append(LayoutItem(source, source, timing, match[1], match[3], number))
    for line in lines[count + 1:]:
        for clause in filter(None, re.split("[。；;]", line)):
            if re.fullmatch(r"(?:刚接到电话[，,])?[\w·]{1,20}(?:照旧|不变)", clause):
                continue
            change = _ROW_EDIT.fullmatch(clause.strip())
            if not change or change[1] not in by_id:
                return []
            delta = adjustment("截止" + change[2])
            if not delta:
                return []
            i = by_id[change[1]]
            result[i] = replace(result[i], shift=(result[i].shift or timedelta()) + delta)
    return result


_SPLIT_DELIVERY = re.compile(
    r"(?:请你?|麻烦你?)?(?:把|将)([\w·]{1,32})(送还给|归还给|交还给|转交给|送给|寄给|交给|发给)")
_SPLIT_DATE = re.compile(r"\d{4}[-年/]\d{1,2}[-月/]\d{1,2}[日号]?")
_SPLIT_TIME = re.compile(r"(?:早上|上午|下午|晚上|中午)?(?:\d{1,2}[:：]\d{2}|[一二两三四五六七八九十\d]{1,3}点(?:半|[一三]刻|\d{1,2}分)?)前?")


def _wrapped_delivery(lines: list[str]) -> list[LayoutItem]:
    if len(lines) == 6 and re.fullmatch(r"地址(?:照旧|不变)[。.]?", lines[-1]):
        lines = lines[:-1]
    if len(lines) != 5 or not (route := _SPLIT_DELIVERY.fullmatch(lines[0])):
        return []
    _, recipient, label, day, clock = lines
    if not re.fullmatch(r"[\w·]{1,16}", recipient) or not re.fullmatch(
            r"(?:最迟(?:送达|交付|归还|提交)|截止)(?:时间)?[：:]?", label):
        return []
    if not _SPLIT_DATE.fullmatch(day) or not _SPLIT_TIME.fullmatch(clock.rstrip("。")):
        return []
    return [LayoutItem(lines[0] + recipient, lines[0] + "\n" + recipient,
                       day + clock.rstrip("。"), route[1], recipient)]


_MANIFEST = re.compile(r"([\w·]{1,8}单)\s*(\d{1,12}\s*是[\w·]{1,18}(?:[，,]\s*\d{1,12}\s*是[\w·]{1,18})+)")
_BATCH_REQUEST = re.compile(
    r"请你?[在于](\d{4}年\d{1,2}月\d{1,2}日\d{1,2}(?:点|[:：]\d{2}))前"
    r"(?:把|将)([两二三四五六七八九十]|\d{1,2})单(?:都|均)(送到|寄到|发到|交到)([\w·]{1,18})")
_WITHDRAW = re.compile(r"(?:(?:更新|更正|调整)(?:一下)?[，,：:])?\s*(\d{1,12})\s*不([送寄发交])了")
_SURVIVOR = re.compile(
    r"(?:剩下|余下)(?:的)?(?:那|这|一)单(?:改成|改为|改到)(\d{4}年\d{1,2}月\d{1,2}日)"
    r"(下班|下课|放学)前(送到|寄到|发到|交到)[，,]\2时间(?:统一)?(?:是|为)(\d{1,2}(?:点|[:：]\d{2}))整?")


def _remaining_delivery(text: str) -> list[LayoutItem]:
    """Bind a collective instruction to the sole ID left after explicit withdrawals."""
    parts = [part.strip() for part in re.split(r"[。；;\n]+", text) if part.strip()]
    if len(parts) < 4 or not (manifest := _MANIFEST.fullmatch(parts[0])):
        return []
    request = _BATCH_REQUEST.fullmatch(parts[1])
    change = _SURVIVOR.fullmatch(parts[-1])
    if not request or not change or request[3] != change[3]:
        return []
    records = re.split("[，,]", manifest[2])
    active = {}
    for record in records:
        number, subject = map(str.strip, record.split("是", 1))
        if number in active:
            return []
        active[number] = (subject, record.strip())
    if len(active) != _count(request[2]):
        return []
    for instruction in parts[2:-1]:
        removed = _WITHDRAW.fullmatch(instruction)
        if not removed or removed[2] != request[3][0] or removed[1] not in active:
            return []
        del active[removed[1]]
    if len(active) != 1:
        return []
    number, (subject, original) = active.popitem()
    title = f"把{manifest[1]}{number}的{subject}{request[3]}{request[4]}"
    return [LayoutItem(title, original + "。" + parts[1], change[1] + change[4], subject,
                       request[4], number, revision=parts[-1], route=request[3] + request[4], label=manifest[1])]


def read_layout(text: str) -> list[LayoutItem]:
    """Only claim a complete, unambiguous layout. Otherwise leave general parsing in control."""
    if len(text) > 16000:
        return []
    if "单" in text and ("剩下" in text or "余下" in text) and not _BLOCKED.search(text):
        if remaining := _remaining_delivery(text):
            return remaining
    if "\n" not in text or not any(w in text for w in ("收件人", "去向", "交付地点", "传到", "提交到", "最迟", "截止", "工单", "任务单")):
        return []
    if _BLOCKED.search(text):
        return []
    lines = [s.strip() for s in text.splitlines() if s.strip()]
    if len(lines) < 3:
        return []
    if wrapped := _wrapped_delivery(lines):
        return wrapped
    if group := _COUNTED_HEADER.fullmatch(lines[0]) or _WORK_HEADER.fullmatch(lines[0]):
        return _shared_deadline(lines, group)
    if heading := _HEADER.fullmatch(lines[0]):
        return _numbered(lines[1:], heading[1])
    if upload := _UPLOAD.fullmatch(lines[0]):
        return _uploads(lines, upload[1])
    if re.fullmatch(r"[^，,。；]{1,16}(?:单|条|卡)", lines[0]):
        lines = lines[1:]
    return _card(lines)
