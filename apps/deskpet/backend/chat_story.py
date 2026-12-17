"""Small extractive replies to personal stories, within the current session only."""

import re

from .chat_context import RELATION, reported_speech
from .prompts.conversation import EXPECTATION, title_request


_INVITE = re.compile(
    r"(?:我们|咱们|陪我|来|一起|轮流|接着|一人一句|玩(?:一个|个)?){0,6}"
    r"(?:(?:编|讲)(?:个|一个)?故事|故事接龙)(?:吧|好吗|吗)?")
_TURN_ORDER = re.compile(r"(?:(?:我们|咱们)?(?:一人|每人)(?:说|讲|接)?一句|你先(?:来|开始|讲|编|说|开头|起头)(?:一句)?|轮流(?:来|讲|编|说|接))")
_INITIAL_HERO = re.compile(r"主角(?:是|叫|用)([\w·-]{1,16})|([\w·-]{1,16}?)(?:来)?当主角")
_LEAVE = re.compile(r"(?:故事|接龙|先|我们|现在|到这里|就){0,5}"
                    r"(?:停|结束|退出|不玩|不编|不讲|到此为止|收摊)(?:一下|吧|了|故事|接龙)*[。！!]*")
_NAME = re.compile(r"[\w·-]{1,16}")
_CHANGE = re.compile(r"(?:把)?主角(?:换成|改成|改为|叫)([\w·-]{1,16})[。！!]*")


def _invitation(text: str) -> str | None:
    """Return the supplied hero, or an empty slot, only for a joint invitation."""
    if reported_speech(text) or re.search(r"不要|别玩|假如|比如|举例|如果|想起|昨天|[“「]", text):
        return None
    clauses = [part.strip() for part in re.split("[，,。！!？?；;：:\n]", text) if part.strip()]
    if not clauses or len(clauses) > 4:
        return None
    if clauses[0] in ("来玩个游戏", "玩个游戏", "我们来玩个游戏"):
        clauses.pop(0)
    # Separate invitation, activity and turn-taking. They need not occur in one fixed order.
    clauses = [re.sub(r"^(?:要不要|能不能|能|可以|想不想|想|咱俩|我想和你|跟我|和我)(?=.*(?:故事|接龙))", "一起", part)
               .removesuffix("好不好").removesuffix("怎么样") for part in clauses]
    invitations = [part for part in clauses if _INVITE.fullmatch(part)
                   or re.fullmatch(r"(?:一起|我们|咱们|陪我|来|玩|个|一个|接|轮流|编|讲|说|一人一句){1,9}"
                                   r"(?:小?故事(?:接龙)?|接龙(?:游戏)?)(?:吧|吗|呀)?", part)]
    if len(invitations) != 1:
        return None
    invitation, = invitations
    clauses.remove(invitation)
    hero = ""
    joint = re.search("轮流|一起|我们|咱们|陪我|一人一句|接龙", invitation)
    for part in clauses:
        if _TURN_ORDER.fullmatch(part):
            joint = True
        elif not hero and (match := _INITIAL_HERO.fullmatch(part)):
            hero = match[1] or match[2]
        else:
            return None
    return hero if joint else None


def story_turn(text: str, state: str):
    """A short collaborative story. State contains only the next slot and fictional hero."""
    if ("故事" in text or "接龙" in text) and (hero := _invitation(text)) is not None:
        opening = "好，咱们一人一句。暴雨过后，路边多了一扇小门。"
        if hero:
            return f"{opening}{hero}推开了门。门外是哪儿？", "place:" + hero
        return opening + "谁来当主角？", "hero"
    if not state:
        return None
    if _LEAVE.fullmatch(text) or re.fullmatch(
            r"(?:先|咱们|我们|还是|就)*(?:不(?:想|用)?(?:玩|接|编|讲)|暂停|停下|退出|结束)"
            r"(?:这个|这段|讲|编|玩|故事|接龙|游戏|了|吧|啦|一下)*[。！!]*", text):
        return "好，故事就停在这里。", ""
    speaker = state.removeprefix("place:") if state.startswith("place:") else ""
    change = _CHANGE.fullmatch(text)
    setting = change or (state == "hero" and _INITIAL_HERO.fullmatch(text.rstrip("。！!")))
    if reported_speech(text) or (not setting and re.match(r"^(?:故事里|主角|角色|台词)", text)) or (speaker and text.startswith(speaker)
                                 and re.match(r"(?:说|问|喊)", text[len(speaker):])):
        # Keep the turn private, without treating a character's words as an
        # instruction, a real lookup, or the answer to our outstanding question.
        prompt = "谁来当主角？" if state == "hero" else "门外是哪儿？"
        return f"这句留在故事里。{prompt}", state
    if re.search(r"批准|交易|下单|打开|写报告|导出|提醒|记住|叫我", text):
        return "我先停下故事。没有执行操作，也没有更改偏好。", ""
    if re.search(r"待办|清单|话题|我想|我今天|不想|难过|我好累|别问|只想|忘掉|偏好|[？?]", text):
        return None
    value = change[1] if change else text.rstrip("。！!")
    if not change and state == "hero":
        value = re.sub(r"^(?:主角(?:叫|是|用)|就叫|让|我选)", "", value).removesuffix("当主角")
    elif not change and state.startswith("place:"):
        value = re.sub(r"^(?:门外|外面|门后)(?:是|有)", "", value)
    if not _NAME.fullmatch(value):
        return None
    if change or state == "hero":
        lead = "换好主角了。" if change else ""
        return f"{lead}{value}推开小门，门后吹来一阵风。轮到你了，门外是哪儿？", "place:" + value
    if state.startswith("place:"):
        return f"原来是{value}！{state[6:]}在门边挂了一只风铃，以后听见铃响，就能找到回家的路了。", ""
    return None

_WEATHER = re.compile(r"天气|下雨|下雪")
_QUERY = re.compile(r"查|预报|会不会|有没有|是否|如何|怎么样|怎样|吗|[?？]")
_PERSON = rf"(?:{RELATION}|外婆|外公|爷爷|奶奶|爸爸|妈妈|[小老阿][一-龥])"
_LESSON = re.compile(
    rf"^(?:结果|后来|最后|其实|反而)?(?:我(?:的)?)?({_PERSON}|他|她)(?:反倒|先|还|却)?教(?:会)?了?我"
    r"(?:怎么|如何)?([\w·]{1,12})$")
_OBSERVATION = re.compile(
    r"(?:^|[，,])(?:我|还|又|路上|刚刚|刚才)*(?:看见|看到|瞧见)了?"
    r"((?:[一二两三四五六七八九十\d]+[个只位条匹头])?)([\w·]{2,6}?)"
    r"(?:轮流|一起|正在|正|一直|慢慢地|悄悄地)+(?:在[\w·]{1,10}?[里上中下边旁])?([\w·]{2,6})[。！!]*$")


def forecast_request(text: str) -> bool:
    return bool(_WEATHER.search(text) and (_QUERY.search(text)
                or re.fullmatch(r"[\w·]{0,12}天气", text.strip("。！!"))))


def _lesson(turn: str, previous: str) -> tuple[str, str] | None:
    match = _LESSON.fullmatch(re.split("[，,。！!]", turn, maxsplit=1)[0])
    if not match or re.search(r"[？?]|吗|假如|没有|没教|不曾|其实没|开玩笑|举例|说错", turn):
        return None
    who, skill = match.groups()
    if who in ("他", "她"):
        people = set(re.findall(_PERSON, previous))
        if len(people) != 1:
            return None
        who, = people
    return who, skill


_TOGETHER = re.compile(rf"^我(?:和|跟|陪)(?:我)?({_PERSON})(?:一起)?去[\w·]{{1,12}}[，,]([他她])")
_EXPERIENCE = re.compile(r"(?:^|[，,。])([我他她])(?:第一次|刚才|刚|也|先)?(尝|吃|买|喝|拿|看|借|选)(?:到|了)([\w·]{1,18})[。！!]*$")
_PURCHASE = re.compile(r"^我[^。！？]{0,42}?(?:才|终于)(买|拿|借|选)到(?:了)?([\w·]{1,18})[。！!]*$")


def _experience(turn: str) -> tuple[str, str, str] | None:
    """Only resolve a pronoun against a single companion in the same utterance."""
    if re.search(r"假如|如果|比如|举例|说错|以为|打算|不是|还没|没能|没买|[？?]", turn):
        return None
    if found := _EXPERIENCE.search(turn):
        who, verb, item = found.groups()
        if who == "我":
            return "你", verb, item
        companion = _TOGETHER.match(turn)
        if companion and companion.end() == found.start(1) + 1:
            return companion[1], verb, item
    if found := _PURCHASE.fullmatch(turn):
        return "你", found[1], found[2]
    return None


def _who_did_what(text: str, history: list[str]) -> str | None:
    requested = re.findall(r"谁(尝|吃|买|喝|拿|看|借|选)", text)
    if not requested:
        return None
    facts = [fact for turn in history[-2:] if (fact := _experience(turn))]
    if not all(sum(f[1] == verb for f in facts) == 1 for verb in requested):
        return None
    return "，".join(f"{who}{verb}了{item}" for who, verb, item in facts if verb in requested) + "。"


_ACTOR = rf"(?:我|他|她|{_PERSON})"
_PAIR = re.compile(
    rf"(?:(?P<intro>{_PERSON})(?:和|跟)我一起[\w·]{{1,12}}[，,])?"
    rf"(?P<a>{_ACTOR})(?P<verb>[\u4e00-\u9fff]{{1,2}}?)了(?P<x>[\w·]{{1,14}})[，,]"
    rf"(?P<b>{_ACTOR})(?P=verb)了(?P<y>[\w·]{{1,14}})[。！!]*$")
_RESULT = re.compile(r"(?P<ordinal>头一|第[一二三四五六七八九十\d]+)(?P<unit>场|局|轮)"
                     r"(?P<who>我)?(?:才|终于|又|总算)*(?P<outcome>赢了|输了|打平了|扳回来|扳回来了)")


def _paired_actions(text: str, history: list[str]) -> str | None:
    """Resolve an explicit pair only within the active story and its local revision."""
    pair = None
    for turn in [*history[-6:], text]:
        if re.search(r"换个话题|只是举例|撤回|别当真", turn):
            pair = None
        match = _PAIR.fullmatch(turn)
        if match and "我" in (match["a"], match["b"]) and not re.search(
                r"不|没|如果|可能|也许|听说|以为|假设|比如|另一个", turn):
            other = match["b"] if match["a"] == "我" else match["a"]
            if other in ("他", "她"):
                other = match["intro"]
            if not other or other == "我" or (match["intro"] and match["intro"] != other):
                pair = None
                continue
            mine, theirs = (match["x"], match["y"]) if match["a"] == "我" else (match["y"], match["x"])
            verb = match["verb"]
            pair = other, verb, mine, theirs
        elif pair and re.match(r"^(?:我)?(?:刚才)?(?:说|记|弄)反了", turn):
            other, verb, mine, theirs = pair
            parts = re.split("[，,]", re.split(r"[。！!]", turn, maxsplit=1)[0], maxsplit=1)
            detail = parts[1] if len(parts) == 2 else ""
            if detail and detail not in (f"{verb}{theirs}的是我", f"{verb}{mine}的是{other}"):
                pair = None
                continue
            pair = other, verb, theirs, mine
        elif re.search(r"说错|更正|其实|没有|不是|不对", turn):
            pair = None
    if not pair:
        return None
    other, verb, mine, theirs = pair
    if _PAIR.fullmatch(text):
        return f"你{verb}了{mine}，{other}{verb}了{theirs}呀。"
    query = re.fullmatch(rf"(我|{re.escape(other)}){re.escape(verb)}的(?:是)?(?:什么|啥|哪个)[？?。！!，, ]*(只(?:答|说|回)[\w·]{{0,8}})?[。！!]*", text)
    if query:
        answer = mine if query[1] == "我" else theirs
        return answer if query[2] else answer + "。"
    return None


def _rounds(text: str, history: list[str]) -> str | None:
    request = re.search(r"我(赢|输)了几([局场轮])", text)
    if not request:
        return None
    for turn in reversed(history[-3:]):
        if re.search(r"说错|撤回|换个话题|不算", turn):
            break
        clauses = [c for c in re.split("[，,。！!]", turn) if c]
        rounds = [_RESULT.fullmatch(c) for c in clauses]
        if not rounds or not all(rounds) or not rounds[0]["who"]:
            continue
        for i, game in enumerate(rounds, 1):
            if i > 10 or game["unit"] != request[2] or game["ordinal"].replace("头一", "第一") not in (
                    f"第{i}", "第" + "零一二三四五六七八九十"[i]):
                return None
        wins = {"赢了", "扳回来", "扳回来了"}
        count = sum(g["outcome"] in wins if request[1] == "赢" else g["outcome"] == "输了" for g in rounds)
        return str(count) if "数字" in text else f"你{request[1]}了{count}{request[2]}。"
    return None


_CREDIT = re.compile(r"([\u4e00-\u9fff]{1,10})是(我|她|他|我们俩|我俩)(?:一起|共同)?([\u4e00-\u9fff]{1,3})的")
_CORRECT_CREDIT = re.compile(
    r"([\u4e00-\u9fff]{1,10})那(?:句|项|部分)(?:我)?(?:说错了|收回|撤回|更正一下)[，,]"
    r"(?:其实|应该)?是(我俩|我们俩|我|他|她)(?:一起|共同)?([\u4e00-\u9fff]{1,3})的")


def _contributions(text: str, history: list[str]) -> str | None:
    """Keep explicit object/actor pairs, and revise only the named contribution."""
    credits = {}
    for turn in [*history[-4:], text]:
        if not turn or re.search(r"换个话题|举例|比如|假如|其实不是|(?:那句|刚才|随口|瞎|随便).{0,8}编的|别当真|我以为|要是|假设", turn):
            credits.clear()
            continue
        clauses = re.split(r"[，,。！!；;]", turn)
        facts = [m.groups() for c in clauses if (m := _CREDIT.fullmatch(c))]
        if len(facts) >= 2 and len({obj for obj, _, _ in facts}) == len(facts) and not re.search(r"[？?]|不对|撤回|收回|说错", turn):
            credits = {obj: (actor, verb) for obj, actor, verb in facts}
            if turn == text:
                mine = [obj for obj, (actor, _) in credits.items() if actor == "我"]
                if len(mine) == 1:
                    obj, = mine
                    return f"原来{obj}是你{credits[obj][1]}的呀。"
        elif change := _CORRECT_CREDIT.fullmatch(re.split("[。！!]", turn, maxsplit=1)[0]):
            obj, actor, verb = change.groups()
            if obj not in credits or verb != credits[obj][1]:
                credits.clear()
                continue
            credits[obj] = (actor, verb)
            if turn == text and actor in ("我俩", "我们俩"):
                return f"哦，{obj}是你俩一起{verb}的。"
        elif facts or re.search(r"说错|更正|撤回|收回|不对|不是|其实|别记", turn):
            credits.clear()
    question = re.search(r"哪.{0,10}是我(?:自己|单独|一个人)([\u4e00-\u9fff]{1,3})的", text)
    if question:
        mine = [obj for obj, (who, verb) in credits.items()
                if who == "我" and question[1] in (verb, "弄", "做")]
        if len(mine) == 1:
            return mine[0] if "只" in text else mine[0] + "。"
    return None


_REVEAL = re.compile(r"(?:回头一看|一回头|仔细一看|结果|原来)[，,]?是(?:我的?)?"
                     r"([\u4e00-\u9fff]{2,6}?)(?:飘|跟|落|挂|躲|藏|站|留)?在[\w·]{1,10}[，,]"
                     r"([\u4e00-\u9fff]{2,6})比我(?:还)?([高大长宽矮快慢])(?:[。！!]|$)")


def story_reply(text: str, history: list[str]) -> str | None:
    last = history[-1] if history else ""
    if answer := _contributions(text, history):
        return answer
    if (reveal := _REVEAL.search(text)) and re.search(r"挺逗|有趣|好玩|哈哈", text):
        return f"哈哈，{reveal[1]}的{reveal[2]}竟然比你还{reveal[3]}。"
    if answer := _paired_actions(text, history) or _rounds(text, history):
        return answer
    if answer := _who_did_what(text, history):
        return answer
    if title_request(text):
        if (reveal := _REVEAL.search(last)) and not re.search(r"假如|比如|撤回|编的|如果", last):
            title = reveal[1] + reveal[2]
            if len(title) == 4 and re.search(r"[四4]个?汉?字", text):
                if (re.search(r"俏皮|逗趣|好玩", text) and reveal[2] == "影子"
                        and len(history) > 1 and re.search(r"灯光|灯.{0,10}亮|闪光|聚光", history[-2])):
                    return reveal[2] + "抢镜"
                return title
        scene = _OBSERVATION.search(last)
        if not scene:
            return None
        count, subject, action = scene.groups()
        size = re.search(r"(?:不超过|别超过|最多|限)?([一二两三四五六七八九十]|\d{1,2})个?汉?字", text)
        digits = "零一二三四五六七八九十"
        limit = 12 if not size else (int(size[1]) if size[1].isdigit() else digits.index(size[1].replace("两", "二")))
        return next((s for s in (count + subject + action, subject + action, subject) if len(s) <= limit), None)
    if re.search(r"谁.{0,8}(?:老师|教)|教(?:了|的)?(?:啥|什么|谁)", text):
        if lesson := _lesson(last, history[-2] if len(history) > 1 else ""):
            who, skill = lesson
            return f"{who}教你{skill}。"
        return None
    if re.search(r"[？?]|吗|怎么办|不想|难受|难过|伤心|生气|委屈|好累|失望", text):
        return None
    if experience := _experience(text):
        who, verb, item = experience
        if "第一次" in text:
            return f"{who}头一回{verb}{item}呀。"
        if "排" in text and "才" in text:
            return f"为了{item}，这队可真没少排啊。"
    if lesson := _lesson(text, last):
        who, skill = lesson
        if EXPECTATION.search(last) and "教" + who in last and "笑" in text:
            return f"哈哈，倒是{who}先教了你{skill}！"
        return f"原来是{who}教你{skill}呀。"
    if EXPECTATION.search(text) and not re.search(r"[，,；;]|结果|后来|却", text):
        return "嗯嗯，后来呢？"
    if scene := _OBSERVATION.search(text):
        count, subject, action = scene.groups()
        return f"{count}{subject}{action}，这画面还挺有意思的。"
    if _WEATHER.search(text) and (wait := re.search(r"(?:躲|等)了([零一二两三四五六七八九十\d]+分钟)", text)):
        return f"这一等就是{wait[1]}呀。"
    return None
