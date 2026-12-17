"""Bind adjacent topic and instruction without promoting a background sentence."""

import re

from .notice_bindings import Binding, _key, _UNSAFE_CONTEXT

_PERIOD = r"早上|上午|中午|下午|晚上|今晚|明晚|明早|今早|今天|明天|后天|(?:这|下|本)?周[一二三四五六日天]"
_EVENT = re.compile(rf"({_PERIOD})([\w·]{{2,20}}?)的(?:人数|名单|安排|时间|地点|名额)[\w·]{{0,16}}")
_PREPARED = re.compile(r"([\w·]{1,10})的([\w·]{2,10})我(?:都|已经)?(?:分装|备|准备|打包|分配|分)好了")
_USE = re.compile(
    rf"(?P<main>({_PERIOD})([\w·]{{1,4}})它(?:的时候|时)只((?:用|倒|取|拿|放|加|带)[\w·]{{1,16}}?"
    r"(?:那|这)?[一二两三四五六七八九十\d]+[小大]?[包瓶箱件袋盒支份块]))"
    rf"(?:[，,](?P<other>[\w·]{{1,12}}是(?:{_PERIOD})的))?")
_UNSAFE = re.compile(r"上次|以前|之前|已经取消|作废|撤回|不|没|示例|假设|别|无需|演示|改由|负责|取消|不要|完成|转述|[和与或及]")


_TOPIC = r"[\w·《》-]{2,32}?"
_LIMIT = rf"(?:{_PERIOD}|(?:\d{{4}}年)?\d{{1,2}}月\d{{1,2}}[日号])[\d:零一二三四五六七八九十两半点时分早上午下晚间]{{1,12}}(?:之)?前"
_ROUTE = r"(?:提交|上传|发送|送|传|交|发|寄)(?:至|到|给)"
_TOPIC_FIRST = re.compile(rf"({_TOPIC})(?:请|须|必须|需要|要)(?:在|于)?({_LIMIT})({_ROUTE})({_TOPIC})")
_FOCUS = re.compile(rf"({_LIMIT})(提交|上交|交|上传|发送)的是({_TOPIC}),({_ROUTE})({_TOPIC})")
_CUSTODY = re.compile(rf"({_TOPIC})请(自行(?:保管|保存|留存)),((?:不得|不要|禁止|不能)(?:外传|转发|上传|分享))")
_NON_REQUEST = re.compile(r"不用|无需|不必|如果|要是|假设|暂缓|免交|说|负责|例如|原来|之前的|已交|由.+代|[我他她]们?|安排给|[吗呢]$")


def topic_request(text: str) -> Binding | None:
    """Bind the recipient and object independently of the position of the cutoff."""
    if len(text) > 120 or not ("前" in text or "请自行" in text):
        return None
    value = _key(text)
    if match := _CUSTODY.fullmatch(value):
        obj, verb, limit = match.groups()
        if _UNSAFE_CONTEXT.search(obj) or _NON_REQUEST.search(obj):
            return None
        return Binding(f"{verb}{obj}，{limit}", (text,), rf"(?:{obj}请?{verb}|{verb}{obj})(?:,{limit})?")
    aliases = []
    if match := _TOPIC_FIRST.fullmatch(value):
        obj, cutoff, route, dest = match.groups()
    elif match := _FOCUS.fullmatch(value):
        cutoff, verb, obj, route, dest = match.groups()
        aliases.append(verb + route[-1])
    else:
        return None
    # A revision or discourse marker introduces an elliptical instruction.
    # Leave its object to the preceding request's revision resolver.
    if re.fullmatch(r"(?:现在|最后|最终|实际|另外|统一|届时|同时|大家|各位|同学们|务必|更正|改为|再次|本次|这次)+", obj):
        return None
    if any(_UNSAFE_CONTEXT.search(part) or _NON_REQUEST.search(part) for part in (obj, dest)):
        return None
    routes = "|".join(map(re.escape, [route, *aliases]))
    # All alternatives retain the exact object, direction and destination.
    pattern = rf"(?:{cutoff},?)?(?:把|将)?{re.escape(obj)}(?:{routes}){re.escape(dest)}"
    return Binding(f"把{obj}{route}{dest}", (text,), pattern, timing=cutoff)


def is_prepared(text: str) -> bool:
    return text.endswith("好了") and bool(_PREPARED.fullmatch(text))


def prepared_request(previous: str, text: str) -> Binding | None:
    """Require a unique possessive antecedent and an explicit exclusive quantity."""
    if "它" not in text or "只" not in text or not (prep := _PREPARED.fullmatch(previous)):
        return None
    if _UNSAFE.search(previous + text) or not (use := _USE.fullmatch(text)):
        return None
    owner, material = prep.groups()
    main, when, verb, choice, other = use.groups()
    title = f"{when}{verb}{owner}时只{choice}{material}"
    form = rf"{when}{verb}{owner}(?:的时候|时)只{choice}(?:{material})?"
    if other:
        form += rf"(?:,{other}|\({other}\))?"
    return Binding(title, (main, text), form)


def event_scope(scope: str, previous: str) -> tuple[str, str]:
    """Carry an adjacent event period only across a shared predicate."""
    bare = scope.removeprefix("也")
    variants = [bare]
    match = _EVENT.fullmatch(previous)
    if (not match or _UNSAFE.search(previous + scope) or re.search(_PERIOD, scope)
            or len(re.findall(_PERIOD, previous)) != 1):
        return scope, re.escape(bare)
    when, activity = match.groups()
    motion = re.match(r"回[来去]|过来|来|去", bare)
    verb = bare[motion.end():] if motion else bare
    if not verb or verb not in activity or (len(verb) < 2 and not motion):
        return scope, re.escape(bare)
    display = scope
    if motion and (loc := re.fullmatch(rf"在([\w·]{{1,6}}){re.escape(verb)}([\w·]{{0,4}})", activity)):
        where, obj = loc.groups()
        variants.append(motion[0][0] + where + verb + obj)
        display = scope.removesuffix(bare) + variants[-1]
    alternatives = "|".join(re.escape(v) for v in variants)
    return when + display, rf"(?:{when}也?)?(?:{alternatives})"


def response_binding(text: str, condition: re.Match, reply: re.Match, previous: str) -> Binding | None:
    channel, message, action = reply["channel"], reply["message"], reply["action"]
    prefix = re.match(r"你要是|你如果|如果你|若你|若(?=参加)|如果(?=参加)", condition[0])
    if not prefix:
        return None
    scope = condition[0][prefix.end():].rstrip("，, ")
    if not scope or re.search(r"取消|示例|以前|已经|不参加", scope):
        return None
    display, pattern = event_scope(scope, previous)
    when = re.escape(_key(reply["when"]))
    form = (rf"(?:如果|要是|若|你要是|你如果)你?也?{pattern},(?:请)?(?:在?{when})?在{channel}"
            rf"(?:回个|回复|回一句|回)[“「]{re.escape(message)}[”」]")
    if reply["unless"]:
        form += rf"(?:(?:\(|[,;]){re.escape(reply['unless'])}(?:就|则)?(?:无需|不用|不必)(?:回|回复|吱声)\)?)?"
    spans = (text, action, reply["when"] + action, condition[0] + reply["when"] + action)
    return Binding(prefix[0] + display + "，" + action, spans, form, reply["when"])


_FORM = re.compile(r"(?:请你?|麻烦你?|你)?把([\w·]{2,30}?)(?:填写?|录入|上传|提交)(?:到|进|至)([\w·]{2,16}?)(?:里|上)?")
_EDIT = re.compile(r"(?:哎[，,]?)?(?:我|刚才|刚刚)?(?:说错了?|弄错了?|写错了?|更正(?:一下)?)[，,:：]"
                   r"([\w·]{2,16}?)(?:已(?:经)?)?(?:锁(?:定)?|关闭|关掉|停用|失效|不能用)了?[，,](.+)")
_SEND = re.compile(r"(?:直接|改为|改成|现在)?把([\w·]{2,30}?)((?:私聊|单独|用邮件|私下)?(?:发|发送|寄|转发|交|转交)给)([\w·]{1,12}?)(?:就好|即可|就行)?")
_STOP = re.compile(r"(?:这件事|此事|这事|以上安排)?(?:也|就)?(?:取消|作废|算了|不用了|不用填了|不必填了)了?")
_DUE = re.compile(r"(\d{4}年\d{1,2}月\d{1,2}日(?:上午|中午|下午|晚上|早上)?"
                  r"(?:\d{1,2}[:：]\d{2}|[\d一二两三四五六七八九十]{1,3}点(?:半|\d{1,2}分)?))前(?:给到|交齐|发出|发完|交到)?$")


def channel_changes(sentences: list[str]) -> dict[str, Binding | None]:
    """Replace a closed route in place, keeping unrelated requests and their order.

    A correction must identify both the previous destination and the material.
    None retires the matched fragment for both extraction and citation lookup.
    """
    edits: dict[str, Binding | None] = {}
    for i, current in enumerate(sentences[1:], 1):
        if not (amendment := _EDIT.fullmatch(current)):
            continue
        old = sentences[i-1]
        form = _FORM.fullmatch(old)
        if not form or form[2] != amendment[1] or sentences.count(old) != 1 or sentences.count(current) != 1:
            continue
        subject, instruction = form[1], amendment[2]
        following = sentences[i+1:i+3]
        if _STOP.fullmatch(instruction):
            edits[old] = edits[current] = None
            continue
        send = _SEND.fullmatch(instruction)
        if (not send or not subject.endswith(send[1]) or re.search(
                r"不|别|无需|取消|作废|已经|如果|示例|上次|和|以及|再把|代为|改由", subject + instruction)):
            continue
        edits[old] = edits[current] = None
        timing = ""
        if following and (due := _DUE.fullmatch(following[0])):
            timing = due[1]
            edits[following.pop(0)] = None
        if following and _STOP.fullmatch(following[0]):
            edits[following[0]] = None
            continue
        title = "把" + subject + send[2] + send[3]
        forms = rf"(?:直接)?把(?:{subject}|{send[1]}){send[2]}{send[3]}(?:就好|即可|就行)?"
        edits[current] = Binding(title, (instruction, current, instruction.removesuffix("就好")), forms, timing)
    return edits
