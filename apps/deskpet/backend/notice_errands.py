"""Parse bounded personal requests. Never carry a condition onto a sibling action."""
from __future__ import annotations

import re

from .notice_bindings import Binding, _NUMBER, _UNSAFE_CONTEXT, _WORD


# A complete imperative can retain an event condition even when the
# model cites just its action. Only elide the request marker, never facts.
_EVENT_REMINDER = re.compile(
    r"(?P<event>(?:你)?(?:离开|出门|出发|回家|到家|到校|下班|上班|睡觉|起床|吃完饭|放学|下课|开会|散会)(?:前|后|时))"
    r"(?P<action>(?:请你?|你)?记得(?P<body>把[\w·]{3,32}))"
    r"(?:[，,][\w·]{1,12}的我(?:刚|已经|已)[\w·]{1,10}(?:过|好了|完了)[啦了啊]?)?[。！!]?"
)


def _event_reminder(text: str):
    if "记得把" not in text or len(text) > 100:
        return None
    match = _EVENT_REMINDER.fullmatch(text.strip())
    if not match or re.search(r"取消|作废|撤销|不用|不必|无需|别再|禁止|改为|改成|算了|不再|示例|如果|假如|是否|[吗么]|不要|转告|提醒|告诉", text):
        return None
    return match


_STOCK = re.compile(r"(?:家里|店里|办公室|宿舍|厨房|仓库)?(?:没有?|缺)([\w·]{1,12})了")
_PURCHASE = re.compile(
    rf"((?:下班|放学|回家|回来|回去|上班|去[\w·]{{1,8}})(?:的?路上|途中|后))"
    rf"(?:顺便|顺路)?帮我(买|带|捎)({_NUMBER})([\w·]{{1,8}}?)的(?:就行|就好|即可)?")
_TRANSPORT = re.compile(
    rf"({_WORD}?)(?:麻烦你|请你|劳驾你)(拿到|送到|带到|放到|还到)({_WORD})")
_EXEMPTION = re.compile(r"([\w·]{1,8})(?:不用|无需|不必)(留|保留|带走|退回)")


def _errand(line: str) -> Binding | None:
    """Fill one missing object only from the directly adjacent shortage statement."""
    body = re.sub("^(?:还有|另外|此外|再有)[，,]", "", line)
    clauses = re.split("[，,]", body)
    if len(clauses) > 2:
        return None
    if len(clauses) == 2 and (stock := _STOCK.fullmatch(clauses[0])):
        request = _PURCHASE.fullmatch(clauses[1])
        if not request or re.search(r"和|与|或者|以及|没|不|缺|了|要|买|没法|用完", stock[1]):
            return None
        when, verb, count, kind = request.groups()
        obj = stock[1]
        title = f"{when}帮我{verb}{count}{kind}的{obj}"
        pattern = rf"{when}(?:顺便|顺路)?(?:帮我|给我|帮)?{verb}{count}{kind}的?{obj}"
        return Binding(title, (body, clauses[1]), pattern)
    if move := _TRANSPORT.fullmatch(clauses[0]):
        obj, verb, place = move.groups()
        if re.search(r"不|未|别|请|问|要是|若|如果|已经|负责|不要|说|需要|能否|让|^我|^你", obj + place):
            return None
        # A negative qualifier must concern the container, not the transfer.
        note = ""
        if len(clauses) == 2:
            exempt = _EXEMPTION.fullmatch(clauses[1])
            if not exempt or not re.search(r"(?:那|这|一)" + re.escape(exempt[1].removesuffix("子")), obj):
                return None
            note = "，" + clauses[1]
        title = f"把{obj}{verb}{place}"
        pattern = rf"(?:把|将)?{obj}{verb}{place}" + (rf"(?:,{clauses[1]})?" if note else "")
        return Binding(title + note, (body, clauses[0]), pattern)
    return None



# A conditional request consists of an event, an addressed action and
# optional independent constraints. Never infer a timestamp from the event.
_ONGOING = re.compile(r"([\w·]{2,12}?)(?:还|正)?在[\w·]{1,12}")
_WHEN = re.compile(r"等(它)([\w·]{1,16}?)(?:了|后|以后)")
_IF = re.compile(r"([\w·]{0,6}?)你(?:要是|如果|若)([\w·]{1,14})")
_IMPERATIVE = re.compile(r"(?:你)?(?:顺道|顺路|再|就|都)?(帮我|请你?|麻烦你?)?(把[\w·]{2,32}?)(?:呗|吧)?")
_ANYWAY = re.compile(r"(?:不管|无论)你怎么([\w·]{1,6})")


def _qualified_request(line: str, entity: str) -> Binding | None:
    body = re.sub(r"^(?:还有|另外|此外|对了)[，,]", "", line)
    parts = re.split("[，,]", body)
    if len(parts) not in (2, 3) or not (request := _IMPERATIVE.fullmatch(parts[1])):
        return None
    marker, action = request.groups()
    # A final 吧 may belong to the destination noun. Only strip it
    # after an unambiguous personal recipient.
    if parts[1].endswith("吧") and not action.endswith(("给我", "给你")):
        action += "吧"
    if not marker and not parts[1].startswith(("顺道", "顺路", "你")):
        return None
    if re.search(r"不|未|别|已经|了$|负责|是否|再说", action):
        return None
    beneficiary = "帮我" if marker == "帮我" else ""
    core = beneficiary + action
    spans = tuple(dict.fromkeys((parts[1], body, body[:len(parts[0]) + 1 + len(parts[1])])))
    note = ""
    if len(parts) == 3:
        if not re.fullmatch(r"不用等我[\w·]{1,8}", parts[2]):
            return None
        note = "，" + parts[2]
    if wait := _WHEN.fullmatch(parts[0]):
        if not entity or re.search("和|与|或|我|你|他|她|不", entity):
            return None
        condition = f"等{entity}{wait[2]}后"
        prefix = rf"等{entity}{wait[2]}(?:了|后|以后),?"
    elif premise := _IF.fullmatch(parts[0]):
        time, event = premise.groups()
        if time and not re.fullmatch(r"(?:今晚|今早|明早|今天|明天|后天|周[一二三四五六日])(?:上午|下午|晚上)?", time):
            return None
        condition = parts[0]
        prefix = rf"(?:(?:{time}你?(?:若|如果|要是)|(?:若|如果){time}){event}|{time}{event}时),?"
    elif independent := _ANYWAY.fullmatch(parts[0]):
        if not parts[1].startswith("都") or not marker:
            return None
        condition = prefix = ""
        verb = re.search(r"(还|送|拿|带|交)(?:到|给|回)", action)
        note_pattern = rf"(?:\((?:不管|无论)你?怎么{independent[1]}都要{verb[1]}\))?" if verb else ""
        return Binding(core, spans, core + note_pattern)
    else:
        return None
    # Optional first-person possessive before a location; retain the location's owner.
    verbatim = re.sub(r"^把我(?=[\w·]{1,3}在)", "把我?", action)
    if entity and action.startswith("把里面的"):
        verbatim = verbatim.replace("里面的", rf"(?:里面的|{entity}里的|{entity[-1]}里的)", 1)
    if verbatim.endswith("给我"):
        verbatim = verbatim[:-2] + "给(?:我|对方)"
    role = "帮(?:我|对方)" if beneficiary else ""
    pattern = prefix + rf"(?:你)?(?:再|顺路|顺道)?{role}{verbatim}"
    if note:
        pattern += rf"(?:,{parts[2]})?"
    return Binding(f"{condition}，{core}{note}", spans, pattern)



# The owner of a misplaced item and the addressee of the request are distinct.
_FORGOTTEN = re.compile(
    r"我(?:[\w·]{1,10}时)?忘(?:了)?带([\w·]{2,12})了?[，,](?:就)?在(我?[\w·]{2,18})[。；;\n]"
    r"(?P<request>你(?:来|到|去)([\w·]{2,12})的时候给我(捎上|带上|拿来|带来))"
    r"(?:[，,]([\w·]{2,12})不用带)?[。！!]?")
_ASSIGNMENT = re.compile(
    r"(?P<when>(?:明天|今天|后天|(?:本|这|下)?周[一二三四五六日天])[\w·]{1,8}前)(?:我们|咱们|咱俩|大家)分头[\w·]{1,6}[。；;\n]"
    r"我负责[^，,。；;\n]{2,36}[，,。；;\n](?P<body>你负责把[\w·]{3,30}(?:[，,](?:然后|再|另外|还要|并)?把[\w·]{3,30})+)"
    r"(?:[。；;\n](?:这)?两(?:样|件|项)都(?:得|要|必须)在(?P<shared>[\w·]{1,8}前)(?:弄好|完成|做好))?[。！!]?")


def _contextual(text: str) -> list[Binding]:
    if _UNSAFE_CONTEXT.search(text) or re.search(r"改由|不必|无需|没带|已经|别人|转述|别再|不要|不用(?!带)", text):
        return []
    if "忘" in text and (found := _FORGOTTEN.fullmatch(text)):
        obj, place, request, dest, verb, excluded = found.groups()
        obj = obj.removesuffix("了")
        if not obj or (excluded and (obj in excluded or excluded in obj)) or re.search(r"和|以及|或", obj):
            return []
        title = f"去{dest}时，把{place}的{obj}{verb[0]}给我"
        item = rf"(?:{place}的)?{obj}"
        pattern = (rf"(?:你)?(?:去|来|到){dest}(?:的时候|时),?(?:把{item}{verb[0]}给我|"
                   rf"给我{verb}{item}|把{item}给我{verb})")
        lead = text[:found.end("request")]
        return [Binding(title, (request, lead, text.rstrip("。！!")), pattern)]
    if "你负责" in text and (assigned := _ASSIGNMENT.fullmatch(text)):
        trigger = assigned["when"]
        time_form = re.escape(trigger)
        if shared := assigned["shared"]:
            day = re.match(r"明天|今天|后天|(?:本|这|下)?周[一二三四五六日天]", trigger)
            if day and {trigger[day.end():], shared} == {"上课前", "开课前"}:
                time_form = re.escape(day[0]) + r"(?:上课|开课)前"
        pieces = re.split("[，,]", assigned["body"])
        if len(pieces) != 2 or re.search(r"不|别|转告|改为", assigned["body"]):
            return []
        rows = []
        for piece in pieces:
            action = piece[piece.index("把"):]
            form = rf"(?:{time_form},?)?(?:你负责)?{action}"
            rows.append(Binding(trigger + action, (piece, action), form))
        return rows
    return []


def everyday_requests(text: str) -> list[Binding]:
    if ("忘" in text or "你负责" in text) and (context := _contextual(text)):
        return context
    if reminder := _event_reminder(text):
        event, action, body = reminder.groups()
        forms = [event + action]
        # The object may follow the exact same resultative verb in a title.
        if move := re.fullmatch(r"把([\w·]{2,28})([\u4e00-\u9fff][好完齐妥牢净])", body):
            forms.append(event + move[2] + move[1])
        return [Binding(event + body, (event + action, action), "|".join(map(re.escape, forms)))]
    if not any(w in text for w in ("帮我", "麻烦", "请你", "劳驾你", "顺路", "顺道")):
        return []
    if _UNSAFE_CONTEXT.search(text) or re.search(
            r"别|禁止|不能|不许|先不|不再|转告|转述|问你|谁|[吗么](?=[，,。！？；;]|$)|他|她|说|我来", text):
        return []
    lines = [part.strip() for part in re.split(r"[。；;！!\n]+", text) if part.strip()]
    result = []
    entity = ""
    if len(lines) > 1 and lines[1].startswith("等它") and (subject := _ONGOING.fullmatch(lines[0])):
        entity = subject[1]
        lines = lines[1:]
    for line in lines:
        row = _qualified_request(line, entity)
        if not row and not entity:
            row = _errand(line)
        entity = ""
        if not row:
            return []
        result.append(row)
    return result
