"""Reconstruct short lived associations from the user's current conversation.

No persistence or access to assistant guesses. A name only resolves inside
the current subject, and proposed actions never replace observed facts.
"""
from __future__ import annotations

from dataclasses import dataclass, field
import re

from .chat_context import _QUESTION, _HYPOTHETICAL, _DISCLAIM

_END = re.compile(r"换个?话题|不聊这个|聊点别的|忘掉刚才|别再提")
_PREFIX = r"(?:刚才|后来|然后|现在|最后|结果|其实|最终|刚刚|我又|我刚)?"
_PUT = re.compile(
    rf"^{_PREFIX}(?:我)?(?:又|刚)?(?:把|将)([\w·]{{1,16}}?)(?:也|又)?"
    r"(?:放|移|挪|装|收|塞|藏|挂)(?:回|在|到|进)(?:了)?([\w·]{2,20}?)了?$")
_REMOVE = re.compile(r"^(?:我把|我将)?([\w·]{1,16}?)(?:被我)?(?:拿走|取走|移走|拿出来|取出来)了$")
_WHERE = re.compile(r"^(?:刚才|现在)?(?:我把|那|我的)?([\w·]{1,16}?)(?:现在|最后|后来)?(?:放|放在|在|搁在|挪到)?(?:哪儿?|哪里|什么地方)(?:了|呢)?$")
_WHAT = re.compile(r"^([\w·]{2,20}?)(?:放着|装着|有|放了|装了)(?:什么|啥|哪一件)$")
_SHORT = re.compile(r"只(?:说|答|回|给)(?:复)?(?:我)?(?:一个|个)?(?:名词|位置|地点|东西名|名字|物品|名称)")
_QUOTE = re.compile(r"(?:说|喊|写着|听到|听见|播报|显示|告诉我)(?:了)?[：:]?[“「\"]([^”」\"\n]{2,46})[”」\"]")
_SIGHT = re.compile(r"(?:^|[，,。！])(?:结果|原来|没想到|一看|其实|实际上)?(?:我)?"
                    r"(?:(?:看到|看见)(?:的|了)?|(?:左边|右边|前方|对面|旁边))"
                    r"(?:却|只|竟然|居然)?(?:是|有)?([\w·]{2,28})(?=[，,。！!]|$)")
_MENTION = re.compile(r"(?:带上|用上|包含|要有|加上)[“「\"]([\w·]{1,12})[”」\"]")


@dataclass
class Episode:
    locations: dict[str, str] = field(default_factory=dict)
    heard: str = ""
    seen: str = ""

    def _resolve(self, subject: str) -> str:
        if subject in {"它", "那个", "这个"}:
            return next(iter(self.locations)) if len(self.locations) == 1 else ""
        return subject

    def observe(self, turn: str) -> tuple[list[str], bool]:
        if not turn:
            return [], False
        if _END.search(turn):
            self.locations.clear()
            self.heard = self.seen = ""
            return [], False
        if _QUESTION.search(turn) or _HYPOTHETICAL.search(turn) or _DISCLAIM.search(turn):
            return [], False
        if quote := _QUOTE.search(turn):
            self.heard, self.seen = quote[1], ""
        sight = _SIGHT.search(_QUOTE.sub("", turn)) if self.heard else None
        if sight:
            self.seen = sight[1]
        changes = []
        for part in re.split("[，,。！；;]", turn):
            part = part.strip()
            if match := _PUT.fullmatch(part):
                name, place = match.groups()
                if (obj := self._resolve(name)) and not place.startswith(("哪", "什么")):
                    self.locations[obj] = place
                    changes.append(obj)
            elif removed := _REMOVE.fullmatch(part):
                self.locations.pop(self._resolve(removed[1]), None)
            else:
                # A correction may omit the original verb, never its referent.
                for obj in self.locations:
                    if part.startswith(obj) and (update := re.fullmatch(
                            r"(?:其实|现在|最后|应该)?(?:是)?在([\w·]{2,20})", part[len(obj):])):
                        self.locations[obj] = update[1]
                        changes.append(obj)
                        break
        return changes, bool(sight)

    def lookup(self, turn: str) -> str | None:
        question = re.split(r"[，,。？?！!]", turn, maxsplit=1)[0]
        short = _SHORT.search(turn)
        if q := _WHAT.fullmatch(question):
            place = q[1]
            matches = [obj for obj, loc in self.locations.items() if loc == place]
            if matches:
                answer = "、".join(matches)
                return answer if short else f"你放了{answer}。"
        if match := _WHERE.fullmatch(question):
            obj = self._resolve(match[1])
        elif question.endswith("呢"):
            obj = self._resolve(question[:-1])
        else:
            return None
        if obj in self.locations:
            return self.locations[obj] if short else f"你说{obj}在{self.locations[obj]}。"
        return None


def episode_reply(text: str, history: list[str]) -> str | None:
    if not text or _END.search(text) or _HYPOTHETICAL.search(text) or _DISCLAIM.search(text):
        return None
    if re.search("别(?:再)?(?:说|提|复述|回答)|不要(?:说|提|复述|回答)|先别猜|不许", text):
        return None
    state = Episode()
    for line in history:
        state.observe(line)
    if state.locations and (reply := state.lookup(text)):
        return reply
    if state.heard and state.seen:
        if "听" in text and "看" in text and ("还是" in text or "？" in text):
            return f"你听到的是“{state.heard}”，看到的是{state.seen}。"
        if "吐槽" in text and (word := _MENTION.search(text)):
            return f"这{word[1]}还挺会省地方，竟然是{state.seen}。"
    changed, seen = state.observe(text)
    if seen and state.seen and not re.search(r"难过|失望|生气|害怕|不想听", text):
        if re.search(r"笑|逗|好玩|哈哈", text):
            return f"哈哈，听着还挺像那么回事，一看竟然是{state.seen}！"
        return f"原来你看到的是{state.seen}啊。"
    if changed and not re.search(r"提醒|建议|别|不要|不用|清单|待办", text):
        places = "，".join(f"{obj}在{state.locations[obj]}" for obj in dict.fromkeys(changed))
        return f"好，{places}。"
    return None
