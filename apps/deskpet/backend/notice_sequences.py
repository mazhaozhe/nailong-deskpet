"""Resolve adjacent clauses with an explicit reference to a prior object or result."""
from __future__ import annotations

import re
from collections import Counter

from .notice_bindings import Binding, _key
from .notice_delivery import revisions


_PERIOD = r"(?:今天|明天|后天|次日|(?:这|本|下)?周[一二三四五六日天])(?:清晨|早上|上午|下午|傍晚|晚上|中午)?|[今明][早晚晨]"
_UNSAFE = re.compile(r"不|无须|无需|别|示例|原定|以前|上次|曾经|作废|撤回|取消|负责|转述|已经|如果|要是|能否|是否|他说|她说|据说|说过|改由|假如|不用")
_OBJECT_REQUEST = re.compile(r"([\w·-]{3,30})[，,]\s*(?:请你|麻烦你)([\w·]{2,8})")
_KEEP = re.compile(r"(?:别|不要|请勿|不要再)(?:动|改|碰|删|撕|拆|拿|剪|擦|去掉|调整|移动)[\w·]{2,24}")
_COUNT = re.compile(rf"({_PERIOD})(你(?:到|去)[\w·]{{1,15}}?(?:数一下|清点|统计)([\w·-]{{2,18}}?)(?:还剩|还有|剩下|有)(?:几[个件张把份箱只]|多少))")
_REPORT = re.compile(rf"(({_PERIOD})(?:之)?前把(?:这个数|这个数字|数量|结果|统计结果)((?:报|汇报|发|发送|上报)给[\w·]{{1,14}}))"
                     r"(?:[，,]((?:用于|用来|以便|方便|供)[\w·]{2,22}))?")
_BATCH = re.compile(rf"([\w·]{{1,12}})的([\w·]{{1,12}}?)({_PERIOD})([\w·]{{2,8}})(?:[，,]([\w·]{{1,14}})(?:要)?等到(?:{_PERIOD}))?")
_TRIGGER = re.compile(r"([\w·]{1,12})这批一([\w·]{2,8})[，,]\s*(你就给它([\w·]{3,24}))")
_CLOCK = r"(?:\d{1,2}[:：]\d{2}|[一二两三四五六七八九十\d]{1,3}点(?:半|\d+分)?)"
_PROOF = re.compile(rf"((?:要是|如果|若)你?(?:愿意|同意)[\w·]{{3,24}})[，,]"
                    rf"((?:就)?在?(({_PERIOD})\s*{_CLOCK})\s*前(把[\w·]{{2,14}}?(?:念给|交给|发给|出示给|报给)[\w·]{{1,14}})"
                    r"([，,](?:供|方便|用于|用来|以便)[\w·]{2,16})?)")
_ACTIVITY = re.compile(rf"([\w·]{{2,8}})(?:安排在|定在|时间是|是)({_PERIOD})")
_MOVE = re.compile(r"((?:请你?|你|麻烦你)把([\w·]{1,12})的([\w·]{1,14})向([上下左右])"
                   r"(移动|挪动|移|挪)\s*(\d+(?:\.\d+)?)\s*(毫米|厘米|像素|米))(?:[，,](.+))?")
_SEND = re.compile(rf"({_PERIOD})\s*({_CLOCK})\s*前给([\w·]{{1,14}}?)(发送|发|传|交|寄)改好的([\w·]{{1,12}})")
_DIRECTION = re.compile(r"(?:更正|修正|改成|改为)[，,]?向([上下左右])(移动|挪动|移|挪)[，,](?:距离|幅度|尺寸)不变")
_NEW_TIME = re.compile(rf"(?:最晚|最迟|截止时间|截止)(?:改成|改到|改为|调整至)((?:{_PERIOD})\s*{_CLOCK})")
_NEW_TARGET = re.compile(r"((?:文件|成品|改好的[\w·]{1,12})改(?:为)?(发送|发|传|交|寄)给([\w·]{1,14}))")


def _revised_deliveries(lines: list[str], changes: dict[str, Binding | None], counts: Counter) -> None:
    """Apply only explicit updates to a single local preparation/delivery pair."""
    for start, line in enumerate(lines):
        move = _MOVE.fullmatch(line)
        if not move or _UNSAFE.search(line):
            continue
        end = start + 1
        delivery = move[8]
        if not delivery and end < len(lines):
            delivery = lines[end]
            end += 1
        send = _SEND.fullmatch(delivery or "")
        if not send or send[5] != move[2] or _UNSAFE.search(delivery):
            continue
        initial = end
        direction, channel, recipient = move[4], send[4], send[3]
        timing = send[1] + send[2]
        cited = [move[1], delivery]
        while end < len(lines):
            edit = re.sub(rf"^{re.escape(send[3])}(?:刚刚?|又)?(?:回话|回复|通知|确认)[，,：:]", "", lines[end])
            if (turn := _DIRECTION.fullmatch(edit)) and turn[2] == move[5]:
                direction = turn[1]
            else:
                pieces = re.split("[，,]", edit)
                time = _NEW_TIME.fullmatch(pieces[0])
                target = _NEW_TARGET.fullmatch(pieces[-1])
                if not (time or target) or len(pieces) != bool(time) + bool(target):
                    break
                if target and (target[1].startswith("改好的") and not target[1].startswith("改好的" + move[2] + "改")
                               or re.search(r"取消|不用|作废|改由|不发|不传|不用|转述", target[3])):
                    break
                if time:
                    timing = time[1]
                if target:
                    channel, recipient = target[2], target[3]
                    cited.append(target[1])
            cited.append(lines[end])
            end += 1
        if end == initial or any(counts[s] != 1 or s in changes for s in lines[start:end]):
            continue
        if end < len(lines) and re.search(r"取消|作废|撤回|不用|改为|改成|更正", lines[end]):
            changes.update(dict.fromkeys(lines[start:end]))
            continue
        adjustment = f"把{move[2]}的{move[3]}向{direction}{move[5]} {move[6]} {move[7]}"
        route = f"把改好的{move[2]}{channel}给{recipient}"
        prepare = re.escape(_key(adjustment))
        deliver = rf"把(?:改好的)?{move[2]}(?:文件)?{channel}给{recipient}"
        pattern = rf"(?:{prepare}(?:,距离不变|,(?:改好后)?{deliver})?|{deliver})"
        changes.update(dict.fromkeys(lines[start:end]))
        changes[line] = Binding(adjustment + "，" + route, tuple(dict.fromkeys(cited)), pattern, timing=timing)


def _linked(left: str, right: str) -> Binding | None:
    if re.match(r"^(?:你)?(?:如果|若|要是)[^，,]{2,36}[，,](?:就)?把", left):
        event = re.fullmatch(r"([\w·]{1,8}(?:期|日期|时间))(?:定在|安排在|为)"
                             r"([一二三四五六七八九十\d]{1,2}月[一二三四五六七八九十\d]{1,3}[日号])"
                             r"[，,](?:[\w·]{1,6})?截止(?:时间)?(?:我另说|另行通知|待定)", right)
        if event and not re.search("不用|不要|无需|不必|取消|作废|改由", left) and re.search("[交发传寄]给", left):
            return Binding(left, (left,), re.escape(_key(left)), planned=f"{event[1]}{event[2]}；截止另行通知")
    if left.startswith(("请", "另请", "麻烦你")) and (move := re.fullmatch(
            r"(?:另请|请你?|麻烦你)((?:把|将)[\w· -]{2,20}?(放进|装进|夹进|放入|移入|送到)[\w·]{2,12})", left)):
        if not _UNSAFE.search(left) and re.fullmatch(rf"(?:别|不要|请勿){move[2]}[\w·]{{2,12}}", right):
            pattern = re.escape(_key(move[1])) + rf"(?:,{_key(right)})?"
            return Binding(f"{move[1]}，{right}", (left, move[1]), pattern)
    request = _OBJECT_REQUEST.fullmatch(left)
    if request and _KEEP.fullmatch(right) and not _UNSAFE.search(left):
        obj, verb = request.groups()
        if re.search(r"说|表示|转告|通知|提醒|吩咐|回复|告诉", obj + verb):
            return None
        if re.search(r"^(?:小.|老.|阿.|他|她|我|你)|(?:老师|经理|同学|组长|同事)$", obj) and "的" not in obj:
            return None
        title = f"{verb}{obj}，{right}"
        obj, verb, limit = (re.escape(_key(s)) for s in (obj, verb, right))
        pattern = rf"(?:(?:把|将)?{obj},?(?:请你|麻烦你)?{verb}|{verb}{obj})(?:,{limit})?"
        return Binding(title, (left,), pattern)
    proof, activity = _PROOF.fullmatch(left), _ACTIVITY.fullmatch(right)
    if proof and activity:
        condition, detail, cutoff, _, action, note = proof.groups()
        purpose = note or ""
        choice = re.sub("^(?:如果|若|要是)你?", "", condition)
        if _UNSAFE.search(choice + detail + right):
            return None
        # A caption may repeat a noun from the condition, but cannot introduce a new subject.
        scope = re.search(r"把(?:自己的)?([\w·]{2,18})(?:公开|发布|展出|展示|播出|展览)$", choice)
        aliases = [re.escape(scope[1][i:]) for i in range(len(scope[1]) - 1)] if scope else []
        caption = rf"(?:{'|'.join(aliases)})?" if aliases else ""
        pattern = (rf"(?:若|如果|要是)你?{choice},(?:就在|在)?(?:{_key(cutoff)}前)?"
                   rf"{action}{_key(purpose)}(?:\({caption}{activity[2]}{activity[1]}\))?")
        return Binding(condition + "，" + action + purpose,
                       (left, detail, action + purpose, action), pattern, timing=cutoff,
                       planned=f"{activity[2]} {activity[1]}")
    if _UNSAFE.search(left + right):
        return None
    count, report = _COUNT.fullmatch(left), _REPORT.fullmatch(right)
    if count and report:
        when, step, obj = count.groups()
        core, cutoff, to = report.groups()[:3]
        purpose = "，" + report[4] if report[4] else ""
        title = step[1:] + "，把数量" + to + purpose
        # Only the explicit result reference may join the two operations.
        pattern = (rf"(?:(?:{when})?你?{step[1:]}|(?:{cutoff}(?:之)?前)?把(?:这个数|这个数字|"
                   rf"(?:{re.escape(obj)}的?)?(?:剩余)?数量|结果|统计结果){to}(?:{_key(purpose)})?)")
        return Binding(title, (left, step, right, core), pattern, timing=cutoff + "前", planned=when)
    batch, trigger = _BATCH.fullmatch(left), _TRIGGER.fullmatch(right)
    if batch and trigger and batch[1] == trigger[1] and batch[4] == trigger[2]:
        owner, obj, when, event, other = batch.groups()
        if other and owner in other:
            return None
        action = trigger[4]
        entity = rf"{owner}(?:这批|的){obj}"
        pattern = rf"(?:{entity}|{owner}这批)一{event},(?:你)?就给(?:它|{entity}){action}"
        return Binding(f"给{owner}这批{obj}{action}", (right, trigger[3]), pattern,
                       planned=f"{when} {event}后")
    return None


_WAIT_FOR = re.compile(r"(?:你(?:这边)?|请你)(等[\w·]{2,30}?(?:以后|之后|后))[，,]\s*(?:再)?(?:帮我|请你|麻烦你)([\w·]{3,36})")
_SPEAKER = re.compile(r"((?:小|老|阿)[\u4e00-\u9fff]|[\u4e00-\u9fff]{1,2}(?:老师|师傅|经理|同学))"
                      r"(?:刚才|刚刚)?说[：:]?[“「][^”」]{1,48}[”」][，,]?(?:这)?是([他她])(?:给)?自己")
_EACH = re.compile(rf"({_PERIOD})你(给[\w·]{{2,24}}各[\w·]{{2,20}}?)(?:就行了?|即可)[，, ]*(别(?:碰|动|拆|拿|换|用)[\w·]{{2,22}})(?:\s+[\w·]{{1,10}}已经[\w·]{{1,24}})?")
_TOPIC = re.compile(r"([\w·]{2,16}(?:上|里|中)(?:那|这)[\w·]{2,12})是([\w·]{2,16})")
_REFER = re.compile(r"(?:请你|麻烦你)(?:把|将)它((?:标成|标为|换成|移到|改成|涂成)[\w·]{1,16})")
_LIMIT = re.compile(r"[\w·]{1,16}(?:(?:别|不要|请勿)[\w·]{1,8}|留着[，,](?:别|不要)[\w·]{1,8})")
_ARRIVAL = re.compile(rf"({_PERIOD})([\w·]{{2,10}}?)({_CLOCK})(来取|取走|来拿|来收|收走|来接)[\w·]{{1,16}}")
_BEFORE = re.compile(r"(?:请你|麻烦你|你)(?:赶在|在)([\w·]{2,10})(来取|取走|来拿|来收|收走|来接)(?:之)?前[，,]"
                     r"((?:把|将)[\w·]{3,36}(?:[，,](?:给[他她]|以便|方便)[\w·]{2,16})?)")
_DUTY = re.compile(rf"({_PERIOD})轮到你[，,][\w·“”《》]{{1,36}}(?:每天)?有([\w·]{{1,6}}场)和([\w·]{{1,6}}场)")
_SESSIONS = re.compile(r"([\w·]{2,12}时)[、和]([\w·]{2,12}时)[，,](?:请你|麻烦你|你)分别([\w·]{1,8}一次[\w·]{2,22})")


_ROUNDS = re.compile(rf"([\w·“”《》]{{2,30}}?)({_PERIOD})分(?:两|二|2)([轮趟场次批])[，,]"
                     r"第[一1]\3\s*((?:[01]?\d|2[0-3]):[0-5]\d)[，,]第[二2]\3\s*((?:[01]?\d|2[0-3]):[0-5]\d)")
_PER_ROUND = re.compile(r"(?:请你|麻烦你|你)每([轮趟场次批])都?([\w·]{2,24}一次[\w·]{1,16})([，,](?:别|不要|请勿)[\w·]{2,24})?")
_LOCATED = re.compile(rf"(?:语音转(?:文字|录)[：:])?(?:你({_PERIOD})|({_PERIOD})你)"
                      r"((?:只)?在[\w·]{2,24}?(?:写上|写下|标上|填上|贴上|盖个|盖上|画上|印上)[\w·]{1,20})"
                      r"(?:[，,](?:哎|说错了|口误|不对)[，,]([\w·]{2,6})|([，,][\w·]{1,8}(?:留白|不动|保留)))?")
_PARTICIPATION = re.compile(rf"((?:你)?(?:如果|要是|若)(?:你)?(?:要|想)?参加)({_PERIOD})的([\w·“”《》]{{2,18}})[，,]"
                            rf"(({_PERIOD})\s*{_CLOCK})\s*(?:之)?前(在[\w·“”《》]{{1,16}}(?:选好|选择|确认|登记|填好|提交|填报)"
                            r"[\w·]{1,18}(?:[，,](?:好让|以便|供|方便)[\w·]{2,20})?)")


def _scoped_steps(lines: list[str], changes: dict[str, Binding | None], counts: Counter) -> None:
    for i, line in enumerate(lines):
        if line in changes or counts[line] != 1:
            continue
        previous = lines[i - 1] if i else ""
        after = lines[i + 1] if i + 1 < len(lines) else ""
        if re.search(r"(?:示例|样例|举例|上次通知|转述|旧通知|负责)[:：]?$", previous):
            continue
        when = ""
        spans = [line]
        if (rounds := _ROUNDS.fullmatch(previous)) and (each := _PER_ROUND.fullmatch(line)):
            if rounds[3] != each[1] or _UNSAFE.search(previous + each[2]) or rounds[4] == rounds[5]:
                continue
            title = rounds[1] + "，" + each[2] + (each[3] or "")
            times = tuple(rounds[2] + stamp for stamp in rounds.groups()[3:])
            changes[line] = Binding(title, (line,), re.escape(_key(title)), sittings=times)
            continue
        elif signup := _PARTICIPATION.fullmatch(line):
            if _UNSAFE.search(signup[3] + signup[6]):
                continue
            title = signup[1] + signup[3] + "，" + signup[6]
            changes[line] = Binding(title, (line,), re.escape(_key(title)), planned=signup[2], timing=signup[4])
            continue
        elif location := _LOCATED.fullmatch(line):
            when = location[1] or location[2]
            title = location[3]
            if _UNSAFE.search(title) or re.search(r"不用|不要|无需|取消|示例", line):
                continue
            if correction := location[4]:
                original = title[-len(correction):]
                if (not line.startswith("语音") or len(title) <= len(correction)
                        or sum(a != b for a, b in zip(original, correction)) != 1):
                    continue
                title = title[:-len(correction)] + correction
            title += location[5] or ""
        elif wait := _WAIT_FOR.fullmatch(line):
            when, title = wait.groups()
            if _UNSAFE.search(when + title):
                continue
            speaker = _SPEAKER.match(previous)
            if speaker and when.startswith("等" + speaker[2]) and not re.search("别人|代替|转述", previous):
                when = "等" + speaker[1] + when[2:]
        elif each := _EACH.fullmatch(line):
            if _UNSAFE.search(each[2]):
                continue
            when, title = each[1], each[2] + "，" + each[3]
        elif (topic := _TOPIC.fullmatch(previous)) and (step := _REFER.fullmatch(line)):
            if _UNSAFE.search(previous + line) or re.search("、|或者|以及", previous):
                continue
            title = f"把{topic[1]}（{topic[2]}）{step[1]}"
        elif (arrival := _ARRIVAL.fullmatch(previous)) and (step := _BEFORE.fullmatch(line)):
            if (_UNSAFE.search(previous + line) or not arrival[2].endswith(step[1])
                    or step[2] != arrival[4]):
                continue
            title = step[3]
            when = f"{arrival[1]}{arrival[3]} {step[1]}{step[2]}前"
        elif (duty := _DUTY.fullmatch(previous)) and (sessions := _SESSIONS.fullmatch(line)):
            if (_UNSAFE.search(previous + "".join(sessions.groups())) or duty[2] == duty[3]
                    or not all(sessions[j].startswith(duty[j + 1]) for j in (1, 2))):
                continue
            sittings = tuple(f"{duty[1]} {event}" for event in sessions.groups()[:2])
            changes[line] = Binding(sessions[3], (line,), re.escape(_key(sessions[3])), sittings=sittings)
            continue
        else:
            continue
        same_verb = re.fullmatch(r"(?:别|不要|请勿)([\w·])(?:到|在|上|进)[\w·]{1,14}", after)
        if (_LIMIT.fullmatch(after) or (same_verb and same_verb[1] in title)) and after not in changes and counts[after] == 1:
            title += "，" + after
            changes[after] = None
        changes[line] = Binding(title, tuple(spans), re.escape(_key(title)), planned=when)


def connect(lines: list[str], changes: dict[str, Binding | None]) -> None:
    """Keep repeated or overlapping clauses out of the adjacency fast path."""
    counts = Counter(lines)
    revisions(lines, changes, counts)
    _scoped_steps(lines, changes, counts)
    if any("改好的" in line for line in lines):
        _revised_deliveries(lines, changes, counts)
    for index, (left, right) in enumerate(zip(lines, lines[1:])):
        if left in changes or right in changes or counts[left] != 1 or counts[right] != 1:
            continue
        if binding := _linked(left, right):
            if index and re.fullmatch(r"(?!你负责$)[\w·]{1,8}负责[:：]?", lines[index-1]):
                changes[left] = changes[right] = None
                continue
            changes[left] = binding
            changes[right] = None
