"""Bind references within closed instructions before splitting them into actions.

A binding has a display title, the original spans that establish its identity,
and an independent cutoff. Ambiguous or mixed blocks stay with the general reader.
"""
from __future__ import annotations

from datetime import timedelta
import re

from .notice_offsets import adjustment


from .notice_bindings import Binding, _NUMBER, _UNSAFE_CONTEXT, _WORD, _key
from .notice_errands import everyday_requests

_STAMP = (r"\d{4}年\d{1,2}月\d{1,2}日(?:早上|上午|中午|下午|晚上)?"
          r"(?:\d{1,2}[:：]\d{2}|[零一二两三四五六七八九十\d]{1,3}点(?:半|\d{1,2}分)?)")
_BLOCKED = re.compile(_UNSAFE_CONTEXT.pattern + r"|不必|无需|若|如果")
_PICK = re.compile(rf"({_WORD}?)(?:和|与|、)({_WORD}?)(?:里|中|之中)?(?:只|仅)(取|拿|买|带|领)(前者|后者)"
                   rf"(?:[，,]({_NUMBER})(?:就够了|即可|就好)?)?")
_ERRAND = re.compile(rf"(?:从|去|到)?({_WORD}?)(?:那两样|那两个|这两样)?[，,](?:请)?你帮我(取|拿|买|带|领)(?:个|一[个件张份套箱本])?({_WORD}?)吧?")
_CORRECTION = re.compile(r"(?:哎[，,])?(?:手滑|刚才|刚刚|我)?(?:选错|说错|记错|弄错)了?")


def _pick(parts: list[str]) -> Binding | None:
    choice = _PICK.fullmatch(parts[-1])
    original = _ERRAND.fullmatch(parts[0])
    if not choice or not original or not all(_CORRECTION.fullmatch(p) for p in parts[1:-1]):
        return None
    left, right, verb, which, count = choice.groups()
    place, earlier, subject = original.groups()
    if not _pair_is_unique(left, right) or subject not in (left, right) or earlier != verb or "不" in place:
        return None
    selected, excluded = (left, right) if which == "前者" else (right, left)
    count = count or ""
    title = f"帮我到{place}{verb}{count}{selected}"
    route = rf"(?:去|从|到|在){re.escape(place)}"
    action = rf"{verb}(?:{count}{selected}|{selected}{count})"
    # Permit a negative clarification only for the actual discarded alternative.
    negative = rf"(?:不用{verb}|不{verb}|不要){excluded}"
    note = rf"(?:\({negative}\)|,{negative})?"
    pattern = rf"(?:帮我{route}|{route}(?:帮我|给我)?){action}{note}"
    return Binding(title, (parts[-1], re.split("[，,]", parts[-1])[0]), pattern)


_PAIR = re.compile(rf"({_WORD}?)(?:有|分为)({_WORD}?)(?:和|与|、)({_WORD})")
_PLACES = re.compile(rf"(?:我把)?两处({_WORD}?)(?:写在这儿|如下)?[：:]({_WORD})[、和与]({_WORD})")
_DELIVER = re.compile(rf"(?:请你?|你|麻烦你?)把(前者|后者|{_WORD}?)(发给|交给|寄给|送去|送到)(前者|后者|{_WORD})")
_UNUSED = r"(?:留在(?:本地|原处|原地))?不用动"
_EDIT = re.compile(r"(?:等等[，,])?(?:(?:我|刚才|刚刚)?把(?:顺序|次序)(?:记|说|写|弄)反了?[，,])?(?:更正(?:一下)?[，,：:])?"
                   r"(?P<core>(?:应该|只|改为)?(?P<verb>发|交|寄|送|[\w·-]{1,16}归)(?P<ref>前者|后者))"
                   rf"(?:[，,](?:数量不变|另一[版份个件](?P<unused>{_UNUSED})))?")
_RECEIVE = re.compile(rf"({_WORD}?)(?:最迟(?:得)?在|要得早[，,])({_STAMP})(?:前)?(?:就得)?(?:拿到|收到)")


def _pair_is_unique(left: str, right: str) -> bool:
    return left != right and not re.search(r"和|与|或者|以及", left + right)


def _select(pair: tuple[str, str], ref: str) -> str:
    return pair[0] if ref == "前者" else pair[1]


def _alternative(parts: list[str]) -> Binding | None:
    if len(parts) < 2:
        return None
    request = _DELIVER.fullmatch(parts[1])
    if not request:
        return None
    subject, verb, dest = request.groups()
    object_ref = subject in {"前者", "后者"}
    if object_ref == (dest in {"前者", "后者"}):
        return None
    pair = (_PAIR if object_ref else _PLACES).fullmatch(parts[0])
    if not pair or not _pair_is_unique(pair[2], pair[3]):
        return None
    kind, left, right = pair.groups()
    ref = subject if object_ref else dest
    spans = (parts[1],)
    timing = ""
    receipt_note = ""
    unused_note = None
    for part in parts[2:]:
        if update := _EDIT.fullmatch(part):
            if object_ref and update["verb"] != verb[0]:
                return None
            if not object_ref and update["verb"] != re.sub("^" + _NUMBER, "", subject) + "归":
                return None
            ref = update["ref"]
            unused_note = update["unused"]
            # The original action can anchor a correction, but its title still
            # has to match the final destination, item and quantity.
            spans = (part, update["core"], part[update.start("core"):])
            if update["core"] != part:
                spans += tuple(part[start:update.end("core")] for start in (0, *[m.end() for m in re.finditer("[，,]", part[:update.start("core")])]))

        elif (receipt := _RECEIVE.fullmatch(part)) and object_ref and receipt[1] == dest and not timing:
            timing = receipt[2]
            receipt_note = _key(part)
        elif not object_ref and re.fullmatch(r"[\w·-]+开放时间是[^，,]+[，,][\w·-]+没限时", part):
            continue
        else:
            return None
    value = _select((left, right), ref)
    if object_ref:
        title = f"把{value}{kind}{verb}{dest}"
        pattern = rf"(?:把|将)?(?:{value}{kind}|{kind}{value}){verb}{dest}"
        if unused_note:
            unused = left if ref == "后者" else right
            pattern += rf"(?:,{unused}{unused_note}|\({unused}{unused_note}\))?"
    else:
        title = f"把{subject}{verb}{value}"
        delivery = "送[到去]" if verb in ("送到", "送去") else verb
        pattern = rf"(?:把|将)?{subject}{delivery}{value}(?:{kind})?(?:\({ref}\))?(?:,数量不变)?"
    if receipt_note:
        receipt_pattern = re.escape(receipt_note).replace("最迟在", "最迟在?")
        pattern += rf"(?:,{receipt_pattern})?"
    if parts[1] not in spans:
        spans += (parts[1],)
    return Binding(title, spans, pattern, timing)


# A group instruction declares a common action. Subsequent assignments
# resolve the object, while only a deadline addressed to the reader is valid.
_GROUP = re.compile(rf"({_WORD}(?:、{_WORD})+)[，,]((?:各自|分别)把自己负责的{_WORD}?的({_WORD}?)(交给|发给|交到|送到)({_WORD}))")
_OWNER = re.compile(rf"({_WORD}?)(?:只管|负责|管)({_WORD})")
_CUTOFF = re.compile(rf"({_WORD})[，,](你(?:那|这)份(?:最迟|截止|不晚于)({_STAMP})(?:前)?(?:交|发|提交)?)")
_COLLECT = re.compile(rf"({_WORD}后)[，,](.+)[，,](?:都|统一)(交到|交给|送到)({_WORD})")
_SPEAKER = re.compile(r"^([\u4e00-\u9fff]{2,6})[：:]")


def _assignments(text: str, pattern: re.Pattern) -> dict[str, tuple[str, str]]:
    result = {}
    for part in re.split("[，,、]", text):
        match = pattern.fullmatch(part)
        if not match or match[1] in result:
            return {}
        result[match[1]] = (match[2], part)
    return result


_DUTY = re.compile(rf"(({_WORD}?)(?:负责|要)(给{_WORD}?)(贴|挂|装|放|送)({_NUMBER})({_WORD}))(?:[，,]({_WORD})由我(贴|挂|装|放|送))?")
_WAIT = re.compile(rf"((?:那|请)?你等({_WORD}?)(送到|到货|收到|备好)再(贴|挂|装|放|送))(?:[，,]数量(?:照旧|不变))?")


def _deferred(parts: list[str], reader: str) -> Binding | None:
    """Attach an arrival condition only to the named person's matching action."""
    sender = _SPEAKER.match(parts[0])
    duty = _DUTY.fullmatch(_SPEAKER.sub("", parts[0]))
    if not sender or not duty or sender[1] == reader or duty[2] != reader:
        return None
    span, _, location, verb, count, obj, other, other_verb = duty.groups()
    wait = None
    for line in parts[1:]:
        label = _SPEAKER.match(line)
        body = _SPEAKER.sub("", line)
        if label and label[1] == reader:
            status = re.fullmatch(rf"({_WORD}?)(?:还在路上|还没到|还没送到)", body)
            if not status or not obj.endswith(status[1]):
                return None
        elif label and label[1] == sender[1] and not wait:
            wait = _WAIT.fullmatch(body)
            if not wait or wait[4] != verb or not obj.endswith(wait[2]):
                return None
        elif not label and other and wait:
            note = re.fullmatch(rf"我{other_verb}({_WORD}?)(?:得|要)?(?:赶)?在{_STAMP}前(?:[，,]跟你那边没关系)?", body)
            if not note or not other.endswith(note[1]) or obj.endswith(note[1]):
                return None
        else:
            return None
    if not wait:
        return None
    event = wait[2] + wait[3]
    full_event = obj + wait[3]
    task = location + verb + count + obj
    condition = rf"等?(?:{event}|{full_event})(?:后,?(?:再)?|再)"
    pattern = rf"(?:{condition}{task}|{task},等{event}后?再{verb})(?:,数量照旧为?{count}|\(数量照旧为{count}\)|,数量照旧)?"
    return Binding(f"等{event}后再{task}", (span, wait[0], wait[1]), pattern)


def _team(parts: list[str], reader: str) -> Binding | None:
    if not parts:
        return None
    host = _SPEAKER.match(parts[0])
    head = _SPEAKER.sub("", parts[0])
    if group := _GROUP.fullmatch(head):
        names, joint, task, verb, dest = group.groups()
        owners = names.split("、")
        if reader not in owners or len(parts) < 2:
            return None
        jobs = _assignments(parts[1], _OWNER)
        if set(jobs) != set(owners) or len(jobs) != len(owners):
            return None
        asset, span = jobs[reader]
        if sum(value == asset for value, _ in jobs.values()) != 1:
            return None
        timing = ""
        spans = (head, joint, span)
        for line in parts[2:]:
            label = _SPEAKER.match(line)
            speaker = label[1] if label else ""
            body = _SPEAKER.sub("", line)
            if speaker in jobs and speaker != reader and re.fullmatch(
                    rf"{jobs[speaker][0]}的我在{_STAMP}前(?:交|发)", body):
                continue
            when = _CUTOFF.fullmatch(body)
            if not when or when[1] not in jobs or (host and speaker and host[1] != speaker):
                return None
            if when[1] == reader:
                timing = when[3]
                spans = (head, joint, span, body, when[2])
        pattern = rf"(?:把|将)?(?:(?:自己|你|{reader})?负责的)?{asset}(?:的|那份)?{task}{verb}{dest}"
        return Binding(f"把{asset}的{task}{verb}{dest}", spans, pattern, timing)

    collect = _COLLECT.fullmatch(head)
    if not collect:
        return None
    trigger, duties, verb, dest = collect.groups()
    jobs = _assignments(duties, re.compile(rf"({_WORD}?)收(?:集|取|齐)?({_WORD})"))
    if reader not in jobs or len(jobs) < 2:
        return None
    assignment = duties
    for line in parts[1:]:
        label = _SPEAKER.match(line)
        body = _SPEAKER.sub("", line)
        if label and label[1] in jobs and re.fullmatch(r"(?:我们|咱俩)?换换吧", body):
            continue
        if host and label and label[1] != host[1]:
            return None
        if re.fullmatch(rf"交的地方和{trigger}再收的安排都不变", body):
            continue
        changes = _assignments(re.sub(r"^(?:换好了|更正|调整后)[，,：:]", "", body), _OWNER)
        if changes.keys() != jobs.keys() or sorted(x[0] for x in changes.values()) != sorted(x[0] for x in jobs.values()):
            return None
        jobs, assignment = changes, body
    obj, span = jobs[reader]
    pattern = rf"(?:{trigger},?收(?:齐|取|集)?{obj}|收(?:齐|取|集)?{obj},?(?:{trigger})?),?(?:并|再)?{verb}{dest}"
    return Binding(f"{trigger}收{obj}并{verb}{dest}", (span, assignment), pattern)


_ROUTE = re.compile(rf"(?:请你?|你|再)?把({_WORD}?)(发给|交给|送到|寄给)({_WORD})")
_RELATIVE = re.compile(rf"({_WORD}?)比(?:这个时间|这时|它)(早|晚)(.+)")


def _deadlines(parts: list[str]) -> list[Binding]:
    """Resolve receipt times by destination, independent of the request order."""
    routes = {}
    times = {}
    previous = ""
    for part in parts:
        if re.fullmatch(r"(?:两个|各)接收方的截止(?:时间)?不一样", part):
            continue
        if receipt := _RECEIVE.fullmatch(part):
            name, stamp = receipt.groups()
            if name not in routes or name in times:
                return []
            times[name] = (stamp, timedelta())
            previous = name
        elif previous and (relative := _RELATIVE.fullmatch(part)):
            name, direction, delta = relative.groups()
            shift = adjustment("截止" + ("提前" if direction == "早" else "推迟") + delta)
            if not shift or name not in routes or name in times:
                return []
            stamp, base = times[previous]
            times[name] = (stamp, base + shift)
            previous = name
        else:
            for clause in re.split("[，,]", part):
                route = _ROUTE.fullmatch(clause)
                if not route or times or route[3] in routes:
                    return []
                routes[route[3]] = route
    if routes.keys() != times.keys() or len(routes) < 2:
        return []
    results = []
    for route in routes.values():
        obj, verb, dest = route.groups()
        title = f"把{obj}{verb}{dest}"
        pattern = rf"(?:将?{obj}{verb}{dest}|{verb[0]}{obj}{verb[1]}{dest})"
        results.append(Binding(title, (route[0], title), pattern, *times[dest]))
    return results



# Ordinals always index the original list. Destination edits move an entire
# route (including a recipient's return requirement), never the object name.
_LIST_UPLOAD = re.compile(
    rf"(?:请你?|你|麻烦你?)把(?:两|2)[份个张]{_WORD}?都?(上传到|发送到|交到)"
    rf"([\w·「」\-]{{1,32}})[，,]((?:先列|按|依)?(?:顺序|次序|分别是)[：:]({_WORD})、({_WORD}))")
_BASE_TIME = re.compile(rf"(?:原定|原来|最初|统一|共同)?(?:写的)?截止(?:时间)?(?:是|为|[：:])?({_STAMP})")
_ORDER = ("前者", "后者")


def _target_shift(line: str) -> tuple[int, timedelta] | None:
    clauses = re.split("[，,]", line)
    if clauses[0] in {"更正", "有个调整", "改期", "调整"}:
        clauses.pop(0)
    if not clauses or len(clauses) > 2:
        return None
    for i, ref in enumerate(_ORDER):
        match = re.fullmatch(rf"(?:只(?:有|把)?|仅)?{ref}(.+)|(.+?)的只(?:有)?{ref}", clauses[0])
        if not match:
            continue
        if len(clauses) == 2 and not re.fullmatch(rf"{_ORDER[1-i]}(?:还是老时间|时间不变|照旧|不变)", clauses[1]):
            return None
        delta = adjustment("截止" + (match[1] or match[2]))
        if delta:
            return i, delta
    return None


def _listed_upload(parts: list[str]) -> list[Binding]:
    if len(parts) < 3 or not (upload := _LIST_UPLOAD.fullmatch(parts[0])):
        return []
    verb, dest, listing, left, right = upload.groups()
    base = _BASE_TIME.fullmatch(parts[1])
    if not base or not _pair_is_unique(left, right):
        return []
    shifts = [timedelta(), timedelta()]
    for line in parts[2:]:
        target = _target_shift(line)
        if not target:
            return []
        index, delta = target
        shifts[index] += delta
    rows = []
    location = re.escape(dest).replace("的「", "的?「")
    for i, name in enumerate((left, right)):
        order = "前" if i == 0 else "后"
        other = right if i == 0 else left
        prefix = rf"(?:(?:把|将)?{name}{verb}{location}|{verb[:-1]}{name}到{location})"
        suffix = rf"(?:,(?:列表中)?排在(?:{other}之{order}|顺序第{'一' if i == 0 else '二'}位))?"
        spans = (parts[0], listing, parts[0].split("、")[0]) if not i else (parts[0], listing)
        rows.append(Binding(f"把{name}{verb}{dest}", spans, prefix + suffix, base[1], shifts[i]))
    return rows


_NAMED = re.compile(rf"(?:有|这)(?:两|2)([本卷份张套件个])({_WORD})[，,](?:按{_WORD}?)?(?:分别)?(?:叫|是|名为)《({_WORD})》[和与、]《({_WORD})》")
_DEST_PAIR = re.compile(rf"(?:请你?|你|麻烦你?)把前者(交给|还给|送到|寄给)({_WORD})[，,](?:把)?后者(交给|还给|送到|寄给)({_WORD})")
_SWAP = re.compile(r"(?:我把(?:接收方|收件人|去处|地点)(?:说|写)(?:颠倒|反)了[，,])?((?:两[本卷份张套件个]的?)?(?:去处|接收方|收件人|目的地)(?:交换|对调|互换)(?:一下)?)")
_REQUIRED = re.compile(rf"({_WORD}?)要求(?:在)?({_STAMP})前(归还|交还|送到|交到|收到)")


def _named_routes(parts: list[str]) -> list[Binding]:
    pair, routes = _NAMED.fullmatch(parts[0]), _DEST_PAIR.fullmatch(parts[1])
    if not pair or not routes or not _pair_is_unique(pair[3], pair[4]) or routes[2] == routes[4]:
        return []
    unit, kind, left, right = pair.groups()
    order = [(routes[1], routes[2]), (routes[3], routes[4])]
    spans = (parts[1],)
    deadlines = {}
    for line in parts[2:]:
        if swap := _SWAP.fullmatch(line):
            order.reverse()
            spans = (parts[1], line, swap[1])
            continue
        for clause in re.split("[，,]", line):
            required = _REQUIRED.fullmatch(clause)
            limit = required or re.fullmatch(rf"({_WORD}?)(?:没催时间|不限时|没限时)", clause)
            if not limit or limit[1] not in (routes[2], routes[4]) or limit[1] in deadlines:
                return []
            if required and required[3] in ("归还", "交还") and ("还给", limit[1]) not in order:
                return []
            deadlines[limit[1]] = required[2] if required else ""
    rows = []
    for name, (verb, dest) in zip((left, right), order):
        action = "(?:交还给|还给|交给)" if verb == "还给" else verb
        pattern = rf"(?:把|将)?《{name}》(?:(?:那{unit})?{kind})?{action}{dest}"
        if verb == "还给":
            pattern += "(?:归还)?"
        if len(spans) > 1 and order[0][1] == routes[4]:
            pattern += rf"(?:\(两{unit}去处已对调\))?"
        rows.append(Binding(f"把《{name}》那{unit}{kind}{verb}{dest}", spans, pattern, deadlines.get(dest, "")))
    return rows


def resolve_references(text: str, reader: str) -> list[Binding]:
    """Only claim an entire small, unambiguous block, never a prefix of a document."""
    if not reader and len(text) <= 512 and (rows := everyday_requests(text)):
        return rows
    if len(text) > 4096 or not (reader or any(w in text for w in ("前者", "后者", "比这个时间", "比这时", "比它"))):
        return []
    if _BLOCKED.search(text) or re.search(r"不(?:用|要|再|需|能|许)|禁止|别再", re.sub(rf"另一[版份个件]{_UNUSED}(?=[。；;！!\n]|$)", "", text)):
        return []
    body = text.partition("】")[2] if reader else text
    parts = [p.strip() for p in re.split(r"[。；;！!\n]+", body) if p.strip()]
    if len(parts) < 2:
        return []
    if reader:
        result = _team(parts, reader) or _deferred(parts, reader)
    elif "前者" in text or "后者" in text:
        if rows := _listed_upload(parts) or _named_routes(parts):
            return rows
        result = _pick(parts) or _alternative(parts)
    else:
        return _deadlines(parts)
    return [result] if result else []
