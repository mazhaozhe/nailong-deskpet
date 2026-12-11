"""零模型闲聊与降级回复。只引用当前用户的本地事实，不操作待办。"""

from __future__ import annotations

import re

from apps.deskpet.backend.chat_memory import MemoryFacts, memory_summary
from apps.deskpet.backend.models import ChatReply

_NOISE_RE = re.compile(r"[^\w\u4e00-\u9fff]+")
# 限定称呼和语气词，不能让「好累」「早八好困」被「好」「早」截走。
_SMALL_TALK = re.compile(
    r"(?:奶龙|小奶龙)?(?:"
    r"(?P<thanks>(?:好的?)?(?:谢谢|多谢|感谢|辛苦了)你?)|"
    r"(?P<night>晚安)|(?P<bye>拜拜|再见|886|88)|"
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
_LISTEN = re.compile(r"陪陪我|听我说|别(?:再)?(?:劝|问|给建议|催)|不太?想再?听建议|只想说说|只想倾诉")
_TIRED = re.compile(r"好累|太累|很累|有点累|累死|疲惫|好困|撑不住")
_RELIEVED = re.compile(r"(?:没(?:有)?那么|不再|不太|不)(?:难过|紧张|焦虑|害怕|难受|累|想哭)(?:了|$)")
_ORDINAL = re.compile(r"(?:那|还有|再说说)?第([一二三四五六七八九十]|\d{1,3})(?:件|项|条)(?:待办)?(?:呢|是什么|是啥)?")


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


def simple_reply(text: str, facts: MemoryFacts) -> ChatReply | None:
    match = _SMALL_TALK.fullmatch(normalize(text))
    if not match:
        return None
    if match.lastgroup in _SMALL_REPLIES:
        reply, mood = _SMALL_REPLIES[match.lastgroup]
        return ChatReply(reply=reply, mood=mood)
    greeting = match["hello"]
    opening = f"{greeting}，我在呢。" if greeting.endswith(("好", "安")) or greeting == "早" else "我在呢。"
    return ChatReply(reply=f"{opening}{memory_summary(facts)}。今天想聊点什么？", mood="cheer",
                     memory_hint="未完成待办" if facts.pending_count else "空清单")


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
        return ChatReply(reply="听起来挺不好受的。发生什么了？我在听。", mood="concerned")
    if _TIRED.search(text):
        if _TIRED.search(previous):
            return ChatReply(reply="感觉你真是累坏了。我陪你安静坐会儿。")
        return ChatReply(reply="累了就先歇会儿吧。今天哪件事最耗神？", mood="concerned")
    if re.search(r"焦虑|紧张|有点慌|压力好大|害怕", text):
        return ChatReply(reply="心里绷得紧吧。最让你放不下的是哪件事？", mood="concerned")
    if re.search(r"终于(?:搞定|做完|完成|通过|过了)|我做到了|成功了|通过了$", text):
        return ChatReply(reply="终于拿下了！最难的那一步，你是怎么过的？", mood="proud")
    if re.search(r"好开心|太开心|真开心|好耶|太棒了|好消息", text):
        return ChatReply(reply="嘿，我也跟着高兴起来了！快讲讲。", mood="cheer")
    return None


def fallback_reply(text: str, facts: MemoryFacts, previous: str = "") -> ChatReply:
    """只生成对话内容，技术原因通过接口的 degrade_reason 单独显示。"""
    text = normalize(text)
    previous = normalize(previous)
    if re.search(r"别(?:再)?提醒|不想(?:聊|谈|听|提)(?:待办|清单|工作|作业)|聊点别的", text):
        return ChatReply(reply="好，咱们换个话题。最近有没有什么好吃的，值得我惦记一下？", mood="playful")
    if _LISTEN.search(text):
        return feeling_reply(text)
    if re.search(r"(?:我们|咱们|和你|跟你)(?:已经)?认识(?:了)?(?:多久|几天|多少天)", text):
        return ChatReply(reply=f"今天是咱们认识的第 {facts.days_known} 天啦。", mood="cheer", memory_hint="相识天数")
    ordinal = _ORDINAL.fullmatch(text)
    if ordinal and ("待办" in text or _ORDINAL.fullmatch(previous) or re.search(r"待办|清单|还有几件", previous)):
        number = ordinal[1]
        index = int(number) if number.isdecimal() else "一二三四五六七八九十".index(number) + 1
        if 1 <= index <= len(facts.pending):
            return ChatReply(reply=f"第 {index} 件是「{facts.pending[index - 1]}」。", memory_hint="未完成待办")
        if index > facts.pending_count or not index:
            return ChatReply(reply=f"清单里一共还有 {facts.pending_count} 件。", memory_hint="清单")
        return ChatReply(reply=f"我这边只看到前 {len(facts.pending)} 件的标题，后面的要在待办页看。")
    if re.search(r"先做|先干|先从|最急|先办|哪件(?!衣服)|截止|最紧(?!张)|快到期", text):
        if facts.nearest_deadline:
            return ChatReply(reply=f"清单里截止最早的是{facts.nearest_deadline}。", memory_hint="最近截止")
        if facts.pending_count:
            return ChatReply(reply=f"清单里没写截止时间。可以先从「{facts.pending[0]}」开始。",
                             mood="encourage", memory_hint="未完成待办")
        return ChatReply(reply="清单是空的，眼下没有要赶的事。", memory_hint="空清单")
    if re.search(r"待办|清单|还有几件|还剩多少", text):
        return ChatReply(reply=f"{memory_summary(facts)}。", memory_hint="清单")
    return feeling_reply(text, previous) or ChatReply(
        reply="这句我还没听懂。你可以问我还剩几件待办，或者哪件最先截止。")
