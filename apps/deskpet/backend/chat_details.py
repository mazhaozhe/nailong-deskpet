"""Session-local facts about a shared work or a visible object in a story."""
from __future__ import annotations

from dataclasses import dataclass
import re


_PAIR = re.compile(r"我(?:和|跟|与)([\u4e00-\u9fff·]{2,6}?)(?:一起|共同|合)((?:写|画|做)了?"
                   r"(?:一[封篇个本首份幅])?[\w·]{1,18})[，,。]")
_CREDIT = re.compile(r"(开头|结尾|前面|最后|落款)(?:署|签|写|用)(?:名)?(?:的)?是([我他她])的(笔名|艺名|昵称)([\w·]{1,8})(?=[，,。！!]|$)")
_UPDATE = re.compile(r"(?:[他她我](?:最后|后来)?没用(?:笔名|艺名|昵称)[，,])?(?:签|署|写|用)(?:名)?(?:的)?(?:是|了)([\w·]{1,8})(?=[，,。！!]|$)")
_END = re.compile(r"换个话题|换话题|说别的|上面不算|撤回|别当真|只是个?例子|编的|忘掉|收回")
_UNREAL = re.compile("举例|比如|假如|假装|如果|扮演|也许|可能|打比方|假设|要是|想象")
_ASK_NAME = re.compile(r"([\w·]{1,8})是谁的(笔名|艺名|昵称)")
_MARK = re.compile(r"(?:^|[，,。])(?:反而是|倒是|结果是|只有|那个)?([\w·]{1,8}?)(?:上面|上|表面|外面)的"
                   r"([\w·]{1,8}?)(?:正好|正|刚好|刚巧|恰好)?(?:对着|朝着|冲着|面向)([\w·]{1,16})")
_PLACE = re.compile(r"(?:那个|那只|这个|那张|这个图案|^)([\w·]{1,8}?)(?:画|印|贴|写)?在(?:哪儿|哪里|什么上面)")
_PERSONA = re.compile(r"^(?:假装|假设|扮演)(?:你就?是)?(?:那|这)?(?:盆|个|只|朵|棵|株|把|盏)?"
                      r"([\w·]{1,8})[，,](?:跟|向|对)([\w·]{1,8}?)(?:说|道)(?:一?句)?(?:俏皮的|可爱的)?(早安|早上好|晚安)")
_ROTATE = re.compile(r"我把(?:[\w·]{1,12}?[边上里的])?(?:那|这)([盆个只棵把株盏])([\w·]{1,8}?)(?:转|旋转)了([一二两三半\d]圈)")


@dataclass
class Credit:
    person: str
    kind: str
    alias: str
    signed: str


def _credits(text: str, history: list[str]) -> str | None:
    credits = []
    for turn in [*history, text]:
        if _UNREAL.search(turn) or _END.search(turn):
            credits = []
            continue
        if pair := _PAIR.match(turn):
            credits = []
            entries = _CREDIT.findall(turn)
            if len(entries) != 2 or entries[0][0] == entries[1][0] or sum(e[1] == "我" for e in entries) != 1:
                continue
            for _, owner, kind, alias in entries:
                credits.append(Credit("你" if owner == "我" else pair[1], kind, alias, alias))
            if turn == text:
                return f"你和{pair[1]}一起{pair[2]}，名字一前一后，像在接力呢。"
        elif credits and re.search("说错|记错|更正|口误", turn):
            position = re.search("开头|前面|结尾|落款|最后", turn)
            update = _UPDATE.search(turn)
            if not (position and update):
                credits = []
                continue
            index = 0 if position[0] in ("开头", "前面") else 1
            credits[index].signed = update[1]
            if turn == text:
                return f"明白了，开头是{credits[0].signed}，结尾是{credits[1].signed}。"
    if not credits:
        return None
    if ask := _ASK_NAME.search(text):
        matches = [c for c in credits if c.alias == ask[1] and c.kind == ask[2]]
        if len(matches) == 1:
            c, = matches
            reply = f"{c.alias}是{c.person}的{c.kind}。"
            if "用" in text or "出现" in text:
                reply += f"这次署名用的是{c.alias}。" if c.signed == c.alias else f"这次没用，签的是{c.signed}。"
            return reply
    if "署名" in text and re.search("先后|按顺序", text) and re.search("斜杠|斜线|/", text):
        return "/".join(c.signed for c in credits)
    return None


_DECISIONS = re.compile(r"我(?:和|跟|与)([\w·]{2,6}?)各(选|挑|买|订)了[^。！？]{1,26}。"
                        r"我\2的是([\w·]{1,12})[，,]([他她])\2的是([\w·]{1,12})[。！!]")
_PENDING = re.compile(r"([他她])只是([\w·]{1,3})了([\w·]{1,12})[，,]还没(?:有)?(选|挑|买|订)([\w·]{1,12})")


def _choices(text: str, history: list[str]) -> str | None:
    """Retracting a choice preserves the other person's choice and the separate earlier act."""
    current = None
    pending = None
    for turn in [*history, text]:
        if pair := _DECISIONS.match(turn):
            current, pending = pair, None
        elif current and re.search("不算|说错|更正|口误", turn):
            fact = _PENDING.search(turn)
            if not fact or (fact[1], fact[3], fact[4]) != (current[4], current[5], current[2]):
                return None
            pending = fact
        elif current and re.search("改成|后来又|已经决定|重新选|换成|改主意", turn):
            return None
    if not current:
        return None
    other, verb, mine, _, theirs = current.groups()
    if current.string == text:
        return f"你{verb}了{mine}，{other}{verb}了{theirs}呀。"
    if not pending:
        return None
    if pending.string == text or (pending[2] in text and "什么" in text and "没" in text):
        return f"{other}{pending[2]}了{theirs}，还没{verb}{pending[5]}。"
    if "谁" in text and verb in text and re.search("哪|什么|啥", text):
        return f"你已经{verb}好了，{verb}的是{mine}。"
    return None


def detail_reply(text: str, history: list[str]) -> str | None:
    """Do not commit a creative voice, question or an invented scenario to history."""
    if voice := _PERSONA.match(text):
        subject, neighbour, greeting = voice.groups()
        if re.search("别说|不要说|不用说|不许", text):
            return None
        return f"{neighbour}的朋友{greeting}，我是{subject}，今天我先冒个头！"
    if _UNREAL.search(text) or _END.search(text):
        return None
    recent = []
    for turn in history[-6:]:
        if not turn or _END.search(turn):
            recent.clear()
        elif not _UNREAL.search(turn):
            recent.append(turn)
    if choice := _choices(text, recent):
        return choice
    if "笔名" in text or "署名" in text or "艺名" in text or "昵称" in text or "错" in text or "更正" in text:
        if reply := _credits(text, recent):
            return reply
    if place := _PLACE.search(re.sub(r"^刚才(?:我说的)?", "", text)):
        locations = {mark[1] for turn in recent for mark in _MARK.finditer(turn) if mark[2] == place[1]}
        if len(locations) == 1:
            return locations.pop()
    if re.search("[?？]|怎么办|要不要|能不能|别回复|不许说", text):
        return None
    if (turn := _ROTATE.search(text)) and "别" in text:
        return f"这{turn[1]}{turn[2]}转了{turn[3]}，换了个方向看风景呀。"
    if (mark := _MARK.search(text)) and re.search("像在|打招呼|好玩|有趣", text):
        return f"哈哈，{mark[1]}上的{mark[2]}倒是先跟{mark[3]}打上招呼了。"
    return None
