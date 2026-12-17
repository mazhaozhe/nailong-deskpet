"""零模型闲聊与降级回复。只引用当前用户的本地事实，不操作待办。"""

from __future__ import annotations

import re

from apps.deskpet.backend.chat_context import RELATION, recall, revised_history
from apps.deskpet.backend.chat_details import detail_reply
from apps.deskpet.backend.chat_episode import episode_reply
from apps.deskpet.backend.chat_memory import MemoryFacts, memory_summary, task_index, task_lookup
from apps.deskpet.backend.models import ChatReply
from apps.deskpet.backend.chat_story import forecast_request, story_reply

_NOISE_RE = re.compile(r"[^\w\u4e00-\u9fff]+")
# 限定称呼和语气词，不能让「好累」「早八好困」被「好」「早」截走。
_SMALL_TALK = re.compile(
    r"(?:奶龙|小奶龙)?(?:"
    r"(?P<thanks>(?:好的?)?(?:谢谢|多谢|感谢|辛苦了)你?)|"
    r"(?P<night>(?:谢谢你?)?晚安)|(?P<bye>拜拜|再见|886|88)|"
    r"(?P<ack>好的?|嗯嗯?|收到)|"
    r"(?P<hello>你好|您好|嗨|哈喽|哈啰|在吗|在么|在不在|hi|hello|hey|yo|早|早安|早上好|中午好|下午好|晚上好)"
    r")(?:奶龙|小奶龙)?[呀啊啦哦哇呢]?"
)

_SMALL_REPLIES = {
    "thanks": ("不客气呀，能帮上忙我就挺开心的。", "cheer"),
    "night": ("晚安，今晚好好睡一觉。", "calm"),
    "bye": ("回见！下次再聊。", "cheer"),
    "ack": ("好呀，我在这儿。", "calm"),
}
_LISTEN = re.compile(r"只想有人听|只想被听见|陪陪我|听我说|别(?:再)?(?:劝|追?问|提问|给建议|催)|不太?想再?听建议|只想说说|只想倾诉|想吐槽|别支招|听我(?:讲|念叨)")
_TIRED = re.compile(r"好累|太累|很累|有点累|累死|疲惫|好困|撑不住")
_RELIEVED = re.compile(r"(?:没(?:有)?那么|不再|不太|不)(?:难过|紧张|焦虑|害怕|难受|累|想哭)(?:了|$)")
_PAUSE = re.compile(r"^(?:我|现在|今天|先|暂时|有点)*(?:不太?想再?|不|别再?)(?:聊|谈|说)(?:这个|这件事|这些|工作|待办|清单|作业)?(?:了|啦|吧)?$")
_ADVICE = re.compile(r"^(?:那|我|现在|还是|你|能|可以|想|听听)*(?:给我(?:点|一些)?建议|听听你的建议|帮我想想办法|我该怎么办)(?:了|吗|吧|呢)?$")


def normalize(text: str) -> str:
    return _NOISE_RE.sub("", text or "").lower()


def is_empty(text: str) -> bool:
    return not normalize(text)


def empty_reply(text: str) -> ChatReply:
    if re.fullmatch(r"[😭😢😞😔🥺😩]+", text):
        return ChatReply(reply="给你个抱抱。想说的时候我就在这儿。", mood="concerned")
    if re.fullmatch(r"[🎉🥳🎊😄😁]+", text):
        return ChatReply(reply="哇，什么好事？让我也沾点喜气！", mood="cheer")
    return ChatReply(reply="嗯？你还没说话呢。想聊什么、或者手上那件事卡在哪，都可以说。")


def simple_reply(text: str, facts: MemoryFacts | None = None) -> ChatReply | None:
    match = _SMALL_TALK.fullmatch(normalize(text))
    if not match:
        return None
    if match.lastgroup in _SMALL_REPLIES:
        reply, mood = _SMALL_REPLIES[match.lastgroup]
        return ChatReply(reply=reply, mood=mood)
    greeting = match["hello"]
    opening = f"{greeting}，我在呢。" if greeting.endswith(("好", "安")) or greeting == "早" else "我在呢。"
    return _question("topic", f"{opening}今天想聊点什么？", "cheer")


def _question(kind: str, reply: str, mood="calm") -> ChatReply:
    response = ChatReply(reply=reply, mood=mood)
    response._followup = kind
    return response


def feeling_reply(text: str, previous: str = "") -> ChatReply | None:
    """回应明确的心情和倾听请求，previous 只取同会话上一句用户原话。"""
    if _LISTEN.search(text):
        return ChatReply(reply="嗯，我陪你。想说就说，安静待一会儿也行。")
    # 「以为没通过，结果通过了」的情绪取决于转折后的近况。
    text = re.split(r"但是|可是|结果|其实|现在却|不过|但", text)[-1]
    if _RELIEVED.search(text):
        return ChatReply(reply="听你这么说，我也松了口气。咱们慢慢来。")
    if re.search(r"没(?:有)?(?:成功|通过|考过|做完)|又失败了|很失落|好失落", text):
        return ChatReply(reply="没等到想要的结果，心里挺失落吧。先缓一缓。", mood="concerned")
    if _LISTEN.search(previous) and re.search(r"累|难过|委屈|想哭|难受|焦虑|害怕|紧张|心烦", text):
        return ChatReply(reply="我听着呢。你慢慢说就好。", mood="concerned")
    if re.search(r"难过|难受|想哭|不开心|不太开心|心情不好|我不好|委屈|好烦", text):
        return _question("hurt", "听起来挺不好受的。发生什么了？我在听。", "concerned")
    if _TIRED.search(text):
        if _TIRED.search(previous):
            return ChatReply(reply="感觉你真是累坏了。我陪你安静坐会儿。")
        return _question("strain", "累了就先歇会儿吧。今天哪件事最耗神？", "concerned")
    if re.search(r"焦虑|紧张|有点慌|压力好大|害怕", text):
        return _question("worry", "心里绷得紧吧。最让你放不下的是哪件事？", "concerned")
    if re.search(r"终于(?:搞定|做完|完成|通过|过了)|我做到了|成功了|通过了$", text):
        return _question("method", "终于拿下了！最难的那一步，你是怎么过的？", "proud")
    if re.search(r"好开心|太开心|真开心|好耶|太棒了|好消息", text):
        return _question("joy", "嘿，我也跟着高兴起来了！快讲讲。", "cheer")
    return None


_CANCEL_PLAN = re.compile(r"(?:行程|出行计划|旅行计划|出游计划|安排)(?:已经|都|先)?(?:取消|作废)|(?:取消|作废)(?:了)?(?:原来|之前|刚才)?的?(?:行程|出行计划|旅行计划|出游计划)")
_PENDING = r"(?:都|还|暂时)?(?:没(?:有)?定|未定|待定)"
_PENDING_DAY = re.compile(r"(?:时间|日期|哪天)(?:和地点)?" + _PENDING)
_PENDING_PLACE = re.compile(r"(?:目的地|地点|去哪)(?:和日期)?" + _PENDING)
_PLAN_DAY = re.compile(r"今天|明天|后天|(?:下|本)?周[一二三四五六日天]")
_DESTINATION = re.compile(r"(不去|改去|去)((?:(?<=改去)|(?<=不去))[^，。！？、；\s]{1,16}?(?=了?(?:[，。！？、；\s]|$))|[^，。！？、；\s]{0,15}?(?:馆|厅|室|店|院|园|场|站|楼|门|码头|宿舍|画廊))")
_NAME = re.compile(r"(不再|别再?|不要再?|不)?(?:我叫(?!你|他|她|它|了)|叫我|改叫我?)(?!什么|啥)([\w·]{1,10})(?=[，。！、；\s]|$)")
_MOVE = re.compile(r"地点(?:改到|改成|改为)([^，。！？、；\s]{1,16})")
_OTHER_PERSON = re.compile(rf"(?:他|她|(?:我(?:的)?)?(?:{RELATION}))")
_PLAN_SPLIT = re.compile(rf"[。；！\n]|[，,]\s*(?=(?:{_OTHER_PERSON.pattern}|我))")


def _plan(history):
    day = place = name = ""
    for turn in history:
        for part in _PLAN_SPLIT.split(turn):
            if not part or _OTHER_PERSON.match(part.strip()):
                continue
            if re.search(r"[？?]|吗$|要不|是不是|是否", part):
                continue
            if re.search(r"我叫(?:什么|啥)|哪天|哪一天|去哪", part) and not (
                _PENDING_DAY.search(part) or _PENDING_PLACE.search(part)
            ):
                continue
            if _CANCEL_PLAN.search(part) and not re.search(r"不|别|没|假如|如果", part):
                day = place = ""
            for named in _NAME.finditer(part):
                if named[1]:
                    if name == named[2]:
                        name = ""
                else:
                    name = named[2]
            if re.search(r"去|改成|改到|要后天|不是", part):
                for match in _PLAN_DAY.finditer(part):
                    prefix, suffix = part[:match.start()], part[match.end():]
                    if prefix.endswith(("不是", "不在", "不去")):
                        if day == match[0]:
                            day = ""
                    elif not re.match(r"(?:我)?(?:有点|好累|很累|心情|好烦|不开心|好开心|太累)", suffix):
                        day = match[0]
            # Keep a replacement tied to the rejected destination in this clause.
            part = re.sub(r"(不去[^，,。；]{1,16}[，,]\s*)(?:换成|改成|改为)(?!去|周|下周|今天|明天|后天)", r"\1改去", part)
            if moved := _MOVE.search(part):
                place = moved[1]
            for match in _DESTINATION.finditer(part):
                if match[1] == "不去":
                    if place == match[2]:
                        place = ""
                else:
                    place = match[2]
            if _PENDING_DAY.search(part):
                day = ""
            if _PENDING_PLACE.search(part):
                place = ""
    return day, place, name


_PUNCTUATION = {"句号": "。", "省略号": "……", "问号": "？", "感叹号": "！"}
_IRONY = re.compile(r"(?:真是|可真|真|也太)(?:太)?(?P<praise>幸运|走运|顺利|好运|顺心|棒|好)(?:了|啊|呀)?[，,！!。]"
                    r"(?P<event>[^，,。！!？?]{1,32}(?:掉地上|掉到|摔坏|弄丢|又迟到|错过了|打翻|白跑|洒了|坏了)[^，,。！!？?]{0,15})")


def _conversation(text, history):
    """Resolve only user statements in the already bounded session window."""
    compact = normalize(text)
    previous = history[-1] if history else ""
    if _PAUSE.fullmatch(compact):
        return ChatReply(reply="好，咱们先停在这儿。")
    if _ADVICE.fullmatch(compact):
        return ChatReply(reply="先挑一件自己能决定的小事，想想下一步怎么做。其他的可以晚点再管。", mood="encourage")
    if report := re.match(r"^我?(姐姐|妹妹|妈妈|弟弟|哥哥|同事|朋友|同学)说([她他])[^，。！？]*?(?:难过|委屈|焦虑|很累|好累)[了。！]?$", text):
        return ChatReply(reply=f"听起来{report[2]}这阵子挺不容易的。", mood="concerned")
    if _PAUSE.fullmatch(normalize(previous)) and re.search(r"委屈|难过|累|想哭|紧张|心烦", compact):
        return ChatReply(reply="嗯，我在这儿陪你。", mood="concerned")
    if mark := re.search(r"(?:^|[，,。])(?:这(?:一)?(?:次|轮))?只回(?:复)?(?:一个)?(句号|省略号|问号|感叹号)[。！!]?$", text):
        return ChatReply(reply=_PUNCTUATION[mark[1]])
    if re.search(r"不想.*提醒我|别一直提|不要再提", compact):
        return ChatReply(reply="好，咱们先不聊这些。")
    if re.search(r"刚.*不想听什么", compact) and re.search(r"不想.*提醒.*工作", previous):
        return ChatReply(reply="你说现在不想听工作提醒。")
    if re.search(r"刚.*(?:说了什么|说了啥|说什么)", compact) and previous:
        return ChatReply(reply=f"你刚说『{previous[:80]}』。")
    history, previous_pair = revised_history(list(history))
    if detail := detail_reply(text, history):
        return ChatReply(reply=detail)
    if episode := episode_reply(text, history):
        return ChatReply(reply=episode)
    if ironic := _IRONY.search(text):
        return ChatReply(reply=f"{ironic['event']}，这一下真够让人懊恼的。", mood="concerned")
    if re.search(r"听出|什么意思|什么语气|是不是反话", compact):
        for turn in reversed(history[-2:]):
            if (prior := _IRONY.search(turn)) and ("反话" in text or prior["praise"] in text):
                return ChatReply(reply=f"听出来了，是反话。{prior['event']}，你是在说这事挺倒霉的。", mood="concerned")
    if fact_reply := recall(text, history, previous_pair=previous_pair):
        return ChatReply(reply=fact_reply)
    if re.search(r"不(?:是)?不开心.*只是.*困|只是困", compact):
        return ChatReply(reply="原来是困了，那就靠一会儿，我陪着你。")
    wait = re.search(r"(?:排|等)(?:队)?了?([零一二两三四五六七八九十\d]+个?(?:半)?(?:小时|钟头|分钟))", compact)
    if wait and re.search(r"关门|闭馆|卖完|售罄|没赶上", compact[wait.end():]):
        return ChatReply(reply=f"等了{wait[1]}，到头来还是扑了个空，真憋屈。我听着呢。", mood="concerned")
    if re.search(r"不是很开心|不怎么开心", compact):
        return ChatReply(reply="嗯，听起来心情有点低落。我在这儿陪你。", mood="concerned")
    if re.search(r"开心个鬼|真棒.*(?:又|没|迟到)|真好.*又", compact):
        return ChatReply(reply="听着像是在说反话。碰上这事，确实够烦的。", mood="concerned")
    if re.search(r"开玩笑|逗你的", compact):
        return ChatReply(reply="哈哈，原来是在逗我，刚才我当真啦。", mood="playful")
    if re.search(r"现在开心|开心多了|平静多了$", compact):
        return ChatReply(reply="听到你心情好些了，我也跟着松了口气。", mood="cheer")
    if re.search(r"安静一会|静一静|别问.*为什么", compact):
        return ChatReply(reply="好，我在这儿陪你。")
    if re.fullmatch(r"你?还在吗", compact):
        return ChatReply(reply="在呢，我听着。")
    if re.search(r"(?:面|饭|汤|菜).*(?:咸|辣|甜|酸)", compact):
        taste = re.findall(r"[咸辣甜酸]", compact)[-1]
        return ChatReply(reply=f"这么{taste}啊，吃到一半就想找水喝了吧。")
    if re.search(r"气(?:已经|终于)?消了|不(?:再)?生气了|缓过来了", compact) and not re.search(r"还没|并没|没有|又气|还在生气", compact):
        return ChatReply(reply="听你这么说，我也松了口气。")
    if re.search(r"还在生气|气还没消|我很生气|气死我了", compact):
        return ChatReply(reply="这股气还没过去呢。嗯，我听着。", mood="concerned")
    if re.search(r"好笑|笑出声|逗笑", compact) and not re.search(r"不好笑|笑不出来|有什么好笑", compact):
        return ChatReply(reply="现在回头一想，倒也有点好笑了。", mood="playful")
    if (weather := re.search(r"刚(.{2,14}?)就(?:开始|突然)?(下雨|下暴雨|下大雨|下雪|刮风)", compact)) and _LISTEN.search(compact):
        return ChatReply(reply=f"刚{weather[1]}就{weather[2]}，偏偏赶在这会儿呀。", mood="concerned")
    if any(_LISTEN.search(t) for t in history[-2:]) and re.search(r"真顺|真会挑|可真行|可真好", compact):
        return ChatReply(reply="这话听着有点无奈，偏偏又赶上了。我在听呢。", mood="concerned")
    if _LISTEN.search(compact):
        return feeling_reply(compact)
    if forecast_request(text):
        _, destination, _ = _plan(history)
        plan = f"你说要去{destination}，" if destination else ""
        return ChatReply(reply=plan + "我这边没有实时天气，出门前再看一眼预报吧。")
    if story := story_reply(text, history):
        return ChatReply(reply=story)
    if not (re.search(r"去|哪天|哪一天|我叫|叫我|名字|称呼|地点改|改成|改到|要后天|不是明天", compact)
            or _CANCEL_PLAN.search(compact) or _PENDING_PLACE.search(compact)):
        return None
    day, place, name = _plan([*history, text])
    if not place and (re.search(r"去哪|哪天", compact) or _CANCEL_PLAN.search(compact) or _PENDING_PLACE.search(compact)):
        if day and any(_PENDING_PLACE.search(line) for line in [*history, text]):
            return ChatReply(reply=f"你说的是{day}，去哪儿还没定。")
        if any(_CANCEL_PLAN.search(line) or _PENDING_PLACE.search(line) for line in [*history, text]):
            if re.search(r"哪天|去哪", compact):
                return ChatReply(reply="具体哪天、去哪儿，都还没定。")
            return ChatReply(reply="好，之前的安排先不算了。")
    if not name and "名字" in compact and ("职业" in compact or "计划" in compact):
        if "职业" in compact:
            return ChatReply(reply="从这段对话里，我还不能确定你的名字和职业。")
        if not day and not place:
            return ChatReply(reply="我在这段聊天里没看到你的名字和计划，之前有没有说过，我不确定。")
    if not name and re.search(r"我叫什么|我的名字|我的称呼", compact):
        return ChatReply(reply="我不确定现在该怎么称呼你。")
    if not place and re.search(r"去哪|去哪里", compact) and any("不去" in line for line in history):
        return ChatReply(reply="你改了主意，接下来去哪儿我还不确定。")
    if name and _NAME.search(text) and not place:
        return ChatReply(reply=f"你好呀，{name}。我就这么叫你啦。", mood="cheer")
    if place and not day and re.search(r"哪天|哪一天|什么时候", compact):
        return ChatReply(reply=f"要去{place}，具体哪天我这儿还没定准。")
    if name and day and place and "只回答" in compact and "叫什么" in compact and "去哪" in compact:
        return ChatReply(reply=f"{name}，{day}，{place}。")
    if place and re.search(r"改去|地点改|换成", compact) and place != _plan(history)[1]:
        return ChatReply(reply=f"好，那就{day}去{place}。")
    if place and re.search(r"换成|去哪|去什么|去哪里|改去|地点改|去.+[馆厅室店院园场站楼门]|哪一天|哪天|什么时候去|改成|改到|不是明天", compact):
        return ChatReply(reply=f"{name + '，' if name else ''}你说的是{day}去{place}。")
    if name and re.search(r"叫什么|名字|称呼", compact):
        return ChatReply(reply=f"你说可以叫你{name}。")
    return None


_ASK_CHOICE = re.compile(
    r"(?:请|你|请你)?(?:先|再)?问我(?:一下)?(想不想|要不要|愿不愿意)([\w·]{2,24}?)(?:吧)?[。！!？?]*")


def _choice_turn(text, previous, followup):
    """Only a question we actually asked can supply a missing complement."""
    if asked := _ASK_CHOICE.fullmatch(text):
        return _question("choice", f"你{asked[1]}{asked[2]}？")
    if followup != "choice" or not (asked := _ASK_CHOICE.fullmatch(previous)):
        return None
    answer = text.rstrip("。！!")
    verb = asked[1].split("不")[1]
    if answer in ("不", "不" + verb):
        return ChatReply(reply=f"好，那就先不{asked[2]}了。")
    if answer == verb:
        return ChatReply(reply=f"嗯，你{verb}{asked[2]}呀。", mood="cheer")
    return None


_ANSWERS = {
    "topic": ("那就聊聊{}吧，我听着呢。", "calm"),
    "strain": ("原来是{}，难怪你累了。先缓口气吧。", "concerned"),
    "worry": ("你在担心{}啊。咱们慢慢说。", "concerned"),
    "hurt": ("是{}这件事让你不好受啊。我在听。", "concerned"),
    "joy": ("原来是{}的好消息！我也替你开心。", "cheer"),
    "method": ("原来是这么过来的呀，{}。这一步挺不容易的。", "proud"),
}


def _answer_slot(text: str, followup: str) -> ChatReply | None:
    # A server-issued question accepts one short answer. Only an explicit
    # self-correction can replace it on the next turn.
    kind = followup.removeprefix("answered:")
    if kind not in _ANSWERS:
        return None
    correction = re.fullmatch(r"(?:我)?(?:说错了|更正一下|不对)[，, ]*(?:是)?(.+)", text)
    if not correction and kind != followup:
        return None
    value = (correction[1] if correction else text).rstrip("。！!")
    if not re.fullmatch(r"[\w· ]{1,24}", value) or re.search(
            r"^(?:不|没|换|别|先|算了|其他|你)|什么|怎么|为什么|[吗呢]$|话题|待办|提醒|批准|打开", value):
        return None
    template, mood = _ANSWERS[kind]
    return _question("answered:" + kind, template.format(value), mood)


def fallback_reply(text: str, facts: MemoryFacts, previous: str = "", *, history=(),
                   scope: str | None = None, followup: str = "") -> ChatReply:
    """只生成对话内容，技术原因通过接口的 degrade_reason 单独显示。"""
    if scope is None:
        scope = task_lookup(text, previous)
    if not scope:
        if choice := _choice_turn(text, previous, followup):
            return choice
        if followup and not (_LISTEN.search(text) or _PAUSE.fullmatch(normalize(text))
                             or _ADVICE.fullmatch(normalize(text)) or _RELIEVED.search(text)):
            if answer := _answer_slot(text, followup):
                return answer
        reply = _conversation(text, history or ([previous] if previous else []))
        if reply:
            return reply
    original = text
    text = normalize(text)
    previous = normalize(previous)
    if re.search(r"别(?:再)?提醒|不想(?:聊|谈|听|提)(?:待办|清单|工作|作业)|聊点别的", text):
        return ChatReply(reply="好，咱们换个话题。最近有没有什么好吃的，值得我惦记一下？", mood="playful")
    if _LISTEN.search(text):
        return feeling_reply(text)
    if re.search(r"(?:我们|咱们|和你|跟你)(?:已经)?认识(?:了)?(?:多久|几天|多少天)", text):
        return ChatReply(reply=f"今天是咱们认识的第 {facts.days_known} 天啦。", mood="cheer", memory_hint="相识天数")
    if scope == "ordinal":
        index = task_index(original)
        if entry := facts.item(index):
            title, when = entry
            suffix = f"，截止 {when}" if when else ""
            return ChatReply(reply=f"第 {index} 件是「{title}」{suffix}。", memory_hint="未完成待办")
        if index > facts.pending_count or not index:
            return ChatReply(reply=f"清单里一共还有 {facts.pending_count} 件。", memory_hint="清单")
        return ChatReply(reply=f"我这边只看到前 {len(facts.pending)} 件的标题，后面的要在待办页看。")
    if scope == "priority":
        if facts.nearest_deadline:
            return ChatReply(reply=f"清单里截止最早的是{facts.nearest_deadline}。", memory_hint="最近截止")
        if facts.pending_count:
            return ChatReply(reply=f"清单里没写截止时间。可以先从「{facts.pending[0]}」开始。",
                             mood="encourage", memory_hint="未完成待办")
        return ChatReply(reply="清单是空的，眼下没有要赶的事。", memory_hint="空清单")
    if scope == "count":
        return ChatReply(reply=f"清单里还有 {facts.pending_count} 件。", memory_hint="待办数量")
    if re.search(r"待办|清单", text) and (feeling := feeling_reply(text, previous)):
        return feeling
    if scope == "list":
        return ChatReply(reply=f"{memory_summary(facts)}。", memory_hint="清单")
    if feeling := feeling_reply(text, previous):
        return feeling
    if followup == "clarify" and previous:
        if re.fullmatch(r"[\w· ]{1,20}[。！!]?", original) and not re.search(r"你|什么|怎么|吗|呢", original):
            return ChatReply(reply=f"哦，你刚才说的是「{original.rstrip('。！!')}」。我听着，你接着说。")
        return ChatReply(reply="前半句我没跟上。咱们先放一放吧。")
    if re.fullmatch(r"[\w· ]{2,18}[。！!]?", original) and not re.search(
            r"你|什么|怎么|吗|呢|答|执行|帮我|打开|待办|记住|保存|查|忘记", original):
        return _question("topic", f"说到「{original.rstrip('。！!')}」，你最想聊哪一部分？")
    return _question("clarify", "这句我没太听明白，能换个说法吗？")
