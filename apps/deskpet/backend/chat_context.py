"""Short-lived facts reconstructed only from the user's statements in this session."""

from __future__ import annotations

import re
from dataclasses import dataclass, field

_HYPOTHETICAL = re.compile(r"假如|假设|假装|举(?:个|一个)?例|比如说|如果我叫|设想|练(?:习)?台词|扮演")
_DISCLAIM = re.compile(r"(?:刚才|刚刚|上句|前面).{0,18}(?:演示|示范)(?:语气|用法|说法)|别把(?:那句|上句|刚才的话)当成我的(?:情况|喜好)|(?:刚才|刚刚|这|那).{0,8}(?:只是|是个?|当作).{0,4}(?:例子|假设|台词|虚构|演练)|别当(?:真|我的资料)")
_NEGATIVE_REMINDER = re.compile(r"我不是说过不喜欢([^，,。？?]{1,20}?)了?吗[？?]?$")
_QUESTION = re.compile(r"[？?]|(?:吗|呢)$|是不是|是否")
_PERSON = r"(?:我|[小老阿][\u4e00-\u9fff]{1,2}|[\u4e00-\u9fff]{1,2}(?:老师|同学|同事))"
_DUTY = re.compile(rf"(?P<who>{_PERSON})(?P<no>不再|不)?(?:负责|管|做|读|担任)(?P<what>[\w·]{{1,14}}?)了?$")
RELATION = r"(?:表|堂)?(?:哥|姐|弟|妹){1,2}|室友|搭档|同学|同事|朋友|同桌|家人|老师|邻居"
_INTEREST = re.compile(rf"^(?:现在(?=我))?(?:我(?:的)?)?({RELATION}|他|她|我)(?:是真的|真的|最近|刚|又|说|自己|现在|最|更|很|特别|比较|还是|其实|也|还|一直|都)*"
                       r"(不再|不)?(?:喜欢|偏爱|迷上了?|爱喝|爱吃|爱(?=坐|听|看|玩|读))([\w·]{1,20}?)了?$")
_PAST_INTEREST = re.compile(
    r"(?:以前我|过去我|我以前|我过去)(?:挺|很|特别|比较)?(不)?(?:喜欢|爱)([\w·]{2,20}?)(?:的)?$")
_ATTITUDE = re.compile(r"我对([\w·]{1,20}?)(?:的)?(?:是什么|什么|啥)(?:感觉|态度|看法)")
_COMPARE = re.compile(r"我(?:以前|过去)和现在对([\w·]{2,20}?)的(?:感觉|态度|看法)(?:一样|相同|有变化)吗")
_WHEN = r"(?:今天|明天|后天|(?:下|本)?周[一二三四五六日天])(?:上午|中午|下午|傍晚|晚上|早上)?"
_EVENT = re.compile(rf"({_WHEN})的([\w·]{{1,14}}?)我(不再|不)?(?:去|参加|出席)了?$")
_ATTEND = re.compile(r"^我(?:又|决定|还是|重新|打算|确定|要)*(不再|不)?(?:去|参加|出席)了?$")
_POSITION_PAIR = re.compile(
    r"(?:^|[，,。])(左边|上面|前面)是([\w·]{1,12})[，,](右边|下面|后面)是([\w·]{1,12})(?:[。！!]|$)")
_POSITION_UPDATE = re.compile(r"^(左边|右边|上面|下面|前面|后面)(?:那|这)[个件盆张只本台棵把杯份盒辆]([\w·]{2,20})(?:[，,。！!]|$)")
_END = re.compile(r"[，,；;。！!\n]")


_WITHDRAW_PART = re.compile(r"^(?:刚才的?|上一句的?)?(?:撤回(前|后)半句|(前|后)半句(?:撤回|不算|说错了))(?:[，,。！!]|$)")
_WITHDRAW_OWNER = re.compile(rf"^(?:我说的?|关于)?(?:我(?:的)?)?({RELATION}|我)(?:的)?那句(?:是)?(?:随手|随便)?(?:编的|虚构的|举例|说错了|撤回|不算)(?:[，,。！!]|$)")
_FIRST_STEP = re.compile(rf"^我(?!(?:的)?(?:{RELATION}|们|不))([\w·]{{2,12}}?)(?:就喜欢|习惯|总是)先([\w·]{{2,16}})$")
_SPEED = re.compile(r"^(?:听|看)[\w·]{1,10}我(?:就|最)?(?:爱|喜欢|选)(原速|[一二两三\d.]+倍速)$")
_SELECT = re.compile(r"^我(?:也|还是|也还是|仍然)?(?:选|喜欢)(原速|[一二两三\d.]+倍速)$")


def _preference_parts(turn: str) -> list[str]:
    """Expand an omitted subject only between coordinated statements in one turn."""
    parts = [p.strip() for p in _END.split(turn) if p.strip()]
    if len(parts) == 3 and parts[0].endswith("的话") and all(_INTEREST.fullmatch(p) for p in parts[1:]):
        parts = parts[1:]
    if len(parts) == 2 and (first := _INTEREST.fullmatch(parts[0])):
        if parts[1].startswith(("也喜欢", "也不喜欢", "还喜欢")):
            parts[1] = first[1] + parts[1]
    return parts


def _partial(turn: str, correction: str) -> tuple[str, str] | None:
    marker = _WITHDRAW_PART.match(correction)
    owner = _WITHDRAW_OWNER.match(correction)
    if not (marker or owner) or _QUESTION.search(turn) or _HYPOTHETICAL.search(turn) or _QUESTION.search(correction):
        return None
    parts = _preference_parts(turn)
    if len(parts) != 2 or not all(_INTEREST.fullmatch(p) for p in parts):
        return None
    if owner:
        owners = [_INTEREST.fullmatch(part)[1] for part in parts]
        if owners.count(owner[1]) != 1:
            return None
        index = owners.index(owner[1])
    else:
        index = 0 if (marker[1] or marker[2]) == "前" else 1
    return parts[1 - index], parts[index]


def revised_history(turns: list[str]) -> tuple[list[str], tuple[str, str] | None]:
    """A retrospective correction can retract the preceding example, never earlier facts."""
    result = []
    revision = None
    for turn in turns:
        revision = _partial(result[-1], turn) if result else None
        if revision:
            result[-1] = revision[0]
            result.append("")
        elif disclaimer := _DISCLAIM.search(turn):
            # An example followed by its own disclaimer belongs to this turn.
            # A correction with no example content retracts the preceding turn.
            marker = _HYPOTHETICAL.search(turn, 0, disclaimer.start())
            content = turn[marker.end():disclaimer.start()] if marker else ""
            standalone = re.fullmatch(r"[子啦呢啊罢了而已呀哦，,。；;！!\s]*", content)
            if result and standalone:
                result[-1] = ""
            result.append("")
        elif _HYPOTHETICAL.search(turn):
            result.append("")
        else:
            result.append(turn)
    return result, revision


def factual_turns(turns: list[str]) -> list[str]:
    return revised_history(turns)[0]


_NAMED = re.compile(r"^(?:我家|我的)?([\w·]{1,10}?)(?:就|现在|改|以后)?叫([\w·]{1,8}?)吧?$")
_NAME_OF = re.compile(r"^([\w·]{1,8})是我(?:家|的)?([\w·]{1,10})的名字$")
_INITIAL_NAME = re.compile(r"^我(?:想|要)?给(?:我家|我的?)?([\w·]{1,10})起个名字[，,](?:先|就)?叫([\w·]{1,8}?)吧?[。！!]?$")


def _names(turn: str) -> dict[str, str]:
    """Only explicit naming statements in the current user's turns are facts."""
    if _QUESTION.search(turn) or _HYPOTHETICAL.search(turn) or _DISCLAIM.search(turn):
        return {}
    if start := _INITIAL_NAME.fullmatch(turn):
        return {start[1]: start[2]}
    result = {}
    for part in _END.split(turn):
        if match := _NAME_OF.fullmatch(part.strip()):
            result[match[2]] = match[1]
        elif (match := _NAMED.fullmatch(part.strip())) and (
                result or re.search(r"改叫|就叫|现在叫|以后叫", part)):
            obj, name = match.groups()
            if not re.search(r"不|别|没|假如|如果|想|要|可以|打算|让|我|你|他|她|的", obj):
                result[obj] = name
    return result


_ORDERED_PAIR = re.compile(
    r"第一个[\w·]{0,8}?是([\w·]{1,16})[，,]第二个(?:是|为)([\w·]{1,16})[。！!]*$")
_SWAP_PAIR = re.compile(r"(?:顺序|先后|次序)(?:说|记|弄|写)?反了|(?:前后|顺序)颠倒了")
_SPOKEN = re.compile(r"我(?:把[\w·]{1,10}|[\w·]{0,10}的时候(?:居然|不小心)?)说成了[「“]?([\w·]{1,16})[”」]?[。！!]*$")


@dataclass
class Facts:
    duties: dict[str, str] = field(default_factory=dict)
    past_interests: dict[str, bool] = field(default_factory=dict)
    interests: dict[str, dict[str, bool]] = field(default_factory=dict)
    other: str = ""
    last_interest: tuple[str, str, bool] | None = None
    names: dict[str, str] = field(default_factory=dict)
    ordered_pair: tuple[str, str] | None = None
    spoken: str = ""
    positions: dict[str, str] = field(default_factory=dict)
    latest_observation: str = ""
    speed: str = ""
    first_steps: dict[str, str] = field(default_factory=dict)
    event: str = ""
    when: str = ""
    attending: bool = False

    def record_interest(self, owner: str, value: str, liked: bool) -> None:
        if owner in ("他", "她"):
            owner = self.other
        if not owner:
            return
        if owner != "我":
            self.other = owner
        known = self.interests.setdefault(owner, {})
        # Only an explicit change about this same thing supersedes it.
        for key in list(known):
            if key == value or key in ("喝" + value, "吃" + value) or value in ("喝" + key, "吃" + key):
                del known[key]
        known[value] = liked
        self.last_interest = owner, value, liked

    def recent_preference(self, owner="我", liked=True) -> str:
        known = self.interests.get(owner, {})
        return next((v for v in reversed(known) if known[v] == liked), "")

    def observe(self, text: str) -> str:
        change = ""
        if not _QUESTION.search(text):
            if names := _names(text):
                self.names.update(names)
                return "named"
            if pair := _ORDERED_PAIR.search(text):
                self.ordered_pair = (pair[1], pair[2])
                return "ordered"
            if self.ordered_pair and _SWAP_PAIR.search(text):
                first, second = self.ordered_pair
                stated = re.search(r"先[\w·]{0,6}?的([\w·]{1,16})[。！!]*$", text)
                self.ordered_pair = (second, first) if not stated or stated[1] == second else None
                return "ordered"
            if spoken := _SPOKEN.search(text):
                self.spoken = spoken[1]
                return "spoken"
            pair = _POSITION_PAIR.search(text)
            if pair and (pair[1], pair[3]) in {("左边", "右边"), ("上面", "下面"), ("前面", "后面")}:
                self.positions = {pair[1]: pair[2], pair[3]: pair[4]}
                self.latest_observation = ""
                return "positions"
            update = _POSITION_UPDATE.match(text)
            if update and update[1] in self.positions and "了" in update[2]:
                self.latest_observation = f"{update[1]}的{self.positions[update[1]]}{update[2]}"
                return "observation"
            if self.positions and re.search(r"对调|换了位置|交换|换个话题", text):
                self.positions.clear()
                self.latest_observation = ""
        if reminder := _NEGATIVE_REMINDER.search(text):
            self.record_interest("我", reminder[1], False)
            return "dislike"
        for part in _preference_parts(text):
            if not part or _QUESTION.search(part):
                continue
            if step := _FIRST_STEP.fullmatch(part):
                self.first_steps[step[1]] = step[2]
                change = "step"
                continue
            if match := _SPEED.fullmatch(part) or _SELECT.fullmatch(part):
                self.speed = match[1]
                if _SELECT.fullmatch(part) and "喜欢" in part:
                    self.record_interest("我", self.speed, True)
                change = "speed"
                continue
            part = re.sub(rf"^[\w·]{{1,10}}时(?=我(?:{RELATION})?(?:爱坐|喜欢坐))", "", part)
            if match := _PAST_INTEREST.fullmatch(part):
                self.past_interests[match[2]] = not match[1]
                change = "past"
            elif match := _EVENT.fullmatch(part):
                self.when, self.event = match[1], match[2]
                self.attending = not match[3]
                change = "attendance"
            elif self.event and (match := _ATTEND.fullmatch(part)):
                self.attending = not match[1]
                change = "attendance"
            elif change == "attendance" and (match := re.fullmatch(rf"(?:还是|改到|改成)({_WHEN})", part)):
                self.when = match[1]
            elif match := _INTEREST.fullmatch(part.removeprefix("其实")):
                owner, negative, value = match.groups()
                if re.search(r"什么|哪种|哪一|还是|怎么|谁|啥|对不对", value):
                    continue
                # A bare activity verb can refer back only to a unique personal topic.
                if owner == "我" and len(value) == 1 and value in "坐看听玩吃喝读做":
                    matches = {v for v in (*self.past_interests, *self.interests.get("我", {})) if v.startswith(value)}
                    if len(matches) != 1:
                        continue
                    value = matches.pop()
                self.record_interest(owner, value, not negative)
                change = "taste"
            elif match := re.fullmatch(r"不(?:再)?喜欢(.{1,18})了", part):
                self.record_interest("我", match[1], False)
                change = "taste"
            elif (match := _DUTY.search(part)) and (not match.start() or part[:match.start()].endswith(("上", "里", "中"))):
                who, no, duty = match.groups()
                # Ordinary reading or doing something isn't evidence of an assignment.
                if not re.search(r"负责|担任|管|分工", text):
                    continue
                if no:
                    if self.duties.get(who) == duty:
                        del self.duties[who]
                elif not duty.startswith(("了", "什么", "什么事", "不到", "不了", "不", "完", "好", "过", "个")):
                    self.duties[who] = duty
                    change = "roles"
        return change

    def describe_roles(self) -> str:
        return "，".join(f"{'你' if who == '我' else who}管{self.duties[who]}"
                        for who in sorted(self.duties, key=lambda name: name != "我")) + "。"


def recall(text: str, history: list[str], *, previous_pair: tuple[str, str] | None = None) -> str | None:
    """Handle narrow, explicit questions only. No assistant guesses or saved profiles."""
    if _DISCLAIM.search(text):
        return "明白，刚才那段只当例子聊。"
    if _HYPOTHETICAL.search(text) and not _QUESTION.search(text):
        return "嗯，咱们就按这个假设往下聊。"
    facts = Facts()
    for turn in history:
        facts.observe(turn)
    if history and (revision := _partial(history[-1], text)):
        return f"好，只算你说的「{revision[0]}」那部分。"
    if previous_pair and re.search(r"有把握|只保留|只留下", text):
        kept = _INTEREST.fullmatch(previous_pair[0])
        if kept[1] == "我" and kept[3] in facts.interests.get("我", {}):
            return f"你{'不' if kept[2] else ''}喜欢{kept[3]}。"
    if len(facts.first_steps) == 1 and "待办" not in text:
        activity, step = next(iter(facts.first_steps.items()))
        if (re.search(r"我(?:会|习惯|喜欢)?先(?:做|找|干)?什么", text)
                and (activity in text or re.match(r"^(?:我|换个场景[，,]|假如换成|如果换成)", text))):
            return f"你{activity}时会先{step}。"
        if re.search(r"照这个顺序|还是这个顺序", text):
            return f"嗯，也是先{step}。"
    if previous_pair and re.search(r"哪[种个项].*(?:不知道|不确定|还没)", text):
        kept, withdrawn = (_INTEREST.fullmatch(p) for p in previous_pair)
        if kept[1] == withdrawn[1] == "我":
            known = facts.interests.get("我", {})
            if kept[3] in known and withdrawn[3] not in known:
                return f"你{'喜欢' if known[kept[3]] else '不喜欢'}{kept[3]}，至于{withdrawn[3]}，我还不确定。"
    if (facts.speed and re.search(r"什么速度|多少倍速|几倍速|用什么倍速", text)
            and re.search(r"我(?:喜欢|爱|用|选|听|看|习惯|会)", text)):
        return f"你选的是{facts.speed}。"
    if "谁" in text and "我呢" in text:
        target = re.search(r"谁(?:爱|喜欢)坐([^，,。？?]{1,12})", text)
        if target:
            seats = [(owner, value) for owner, prefs in facts.interests.items()
                     for value, liked in prefs.items() if liked and value.startswith("坐")]
            mine = [v for owner, v in seats if owner == "我"]
            others = [(k, v) for k, v in seats if k != "我" and v.removeprefix("坐").removeprefix("最") == target[1].removeprefix("最")]
            if len(mine) == len(others) == 1:
                owner, value = others[0]
                return f"你{owner}爱{value}，你喜欢{mine[0]}。"
    change = facts.observe(text) if not _QUESTION.search(text) else ""
    if change == "named":
        return "，".join(f"{obj}叫{name}" for obj, name in _names(text).items()) + "。"
    if facts.names and _QUESTION.search(text):
        requested = re.findall(r"谁是([\w·]{1,8})", text)
        if requested:
            answers = []
            for name in requested:
                matches = [obj for obj, value in facts.names.items() if value == name]
                if len(matches) != 1:
                    return "我还不能确定这些名字分别是谁的。"
                answers.append(f"{name}是{matches[0]}")
            return "，".join(answers) + "。"
        if match := re.fullmatch(r"(?:我家|我的)?([\w·]{1,10}?)(?:现在)?叫什么(?:名字)?[？?]?", text):
            if match[1] in facts.names:
                return facts.names[match[1]] + "。"
    if change == "ordered":
        if not facts.ordered_pair:
            return "那现在的先后顺序我还没听准。"
        return f"先是{facts.ordered_pair[0]}，然后是{facts.ordered_pair[1]}。"
    if facts.ordered_pair and _QUESTION.search(text) and "待办" not in text:
        if ordinal := re.search(r"第([一二])个(?:是|[\w·]{1,6}的是)(?:什么|哪)", text):
            value = facts.ordered_pair[0 if ordinal[1] == "一" else 1]
            return value if re.search(r"只(?:答|说|回)", text) else value + "。"
    if change == "spoken":
        return f"哎呀，脱口而出的是“{facts.spoken}”啊。"
    if facts.spoken and _QUESTION.search(text) and re.search(r"我.{0,8}(?:说成|脱口而出)", text):
        return facts.spoken
    if change == "step":
        return f"你习惯先{next(reversed(facts.first_steps.values()))}呀。"
    if change == "speed":
        return f"嗯，{facts.speed}就好。" if history else f"原来你喜欢用{facts.speed}呀。"
    if new_topic := re.fullmatch(r"换个话题[，,]([^，,。]{0,6})我(?:打算|准备|想)去([\w·]{1,18})[。！!]?", text):
        return f"{new_topic[1]}去{new_topic[2]}呀，听起来不错。"

    if change == "positions":
        return "，".join(f"{slot}是{name}" for slot, name in facts.positions.items()) + "。"
    if change == "observation":
        return f"噢，{facts.latest_observation}呀。"
    if facts.latest_observation and history and _POSITION_UPDATE.match(history[-1]) and re.search(r"(?:它|那[个件盆只]).{0,20}变化", text):
        return facts.latest_observation + "。"
    if change == "past":
        value = next(reversed(facts.past_interests))
        return f"原来你以前{'挺喜欢' if facts.past_interests[value] else '不喜欢'}{value}呀。"
    if compare := _COMPARE.search(text):
        value = compare[1]
        before = facts.past_interests.get(value)
        now = facts.interests.get("我", {}).get(value)
        if before is None or now is None:
            return "你以前和现在的感受，我还没法确定是不是一样。"
        return f"你以前{'喜欢' if before else '不喜欢'}{value}，现在{'喜欢' if now else '不喜欢'}。"
    if ask := _ATTITUDE.search(text):
        value = ask[1]
        known = facts.interests.get("我", {}).get(value)
        if known is None:
            return f"你对{value}是什么感觉，我还不确定。"
        return f"你说过，你{'喜欢' if known else '不喜欢'}{value}。"
    if change == "roles" and "我" in facts.duties and len(facts.duties) == 2:
        other = next(who for who in facts.duties if who != "我")
        if history and re.search(r"说反|弄反|换过来|改一下", text):
            return f"这次理清了，{facts.duties['我']}归你，{facts.duties[other]}归{other}。"
        return f"原来是这样，你负责{facts.duties['我']}，{other}负责{facts.duties[other]}。"
    if change == "roles" or re.search(r"分别(?:负责|管)|我们.*分工|我负责什么", text):
        if "我" not in facts.duties and "我" in text:
            return "我还不确定你现在负责哪一项。"
        if facts.duties:
            return facts.describe_roles()
    if match := re.search(r"谁(?:负责|管)([\w·]{1,14})", text):
        who = [name for name, task in facts.duties.items() if task == match[1]]
        if who:
            return "、".join("你" if name == "我" else name for name in who) + "。"
    if facts.event and change == "attendance":
        if facts.attending:
            return f"好，那你就去参加{facts.when}的{facts.event}啦。"
        return f"好，{facts.when}的{facts.event}你不去了。"
    if facts.event and re.search(r"去不去|我(?:还|要|还要)?去吗|参加吗|什么时候去", text):
        return f"你{'去' if facts.attending else '不去'}{facts.when}的{facts.event}。"
    if change == "taste" and facts.last_interest:
        owner, value, liked = facts.last_interest
        who = "你" if owner == "我" else "你" + owner
        if not liked:
            return f"嗯，{who}不喜欢{value}。"
        if text.startswith(("他", "她")):
            return f"噢，{who}更喜欢{value}呀。"
        if history and _INTEREST.fullmatch(history[-1].rstrip("。！!")):
            if owner != "我":
                return f"{who}喜欢的是{value}呀。"
            return f"哦，你喜欢的是{value}。"
        return f"原来{who}喜欢{value}呀。"
    if reminder := _NEGATIVE_REMINDER.search(text):
        return f"嗯，你不喜欢{reminder[1]}。"
    target = re.search(rf"(?:我(?:的)?)?({RELATION}|他|她|我)(?:自己|还|最|更|现在|到底|比较|也)*(?:不)?喜欢", text)
    owner = target[1] if target else "我"
    if owner in ("他", "她"):
        owner = facts.other
    who = "你" if owner == "我" else ("你" + owner if owner else "对方")
    preference = facts.recent_preference(owner)
    if "还是" in text and _QUESTION.search(text):
        choices = re.split(r"还是|[，。？?]", text)[:2]
        for option in choices:
            key = re.sub(r"^(?:那|我|到底|选|更喜欢|喜欢)+", "", option).removesuffix("的")
            if key and preference.startswith(key):
                return preference + "。"
        if "选" in text or "喜欢" in text:
            return "我还不确定你更喜欢哪一个。"
    followup = history and "喜欢" in history[-1] and re.fullmatch(r"那?我(?:自己)?呢[？?]?", text)
    if target and (closed := re.search(r"喜欢([\w·]{1,20}?)吗[？?]?$", text)):
        value = closed[1]
        if not re.search("什么|哪|啥", value):
            state = facts.interests.get(owner, {}).get(value)
            if state is None:
                return f"我还不确定{who}对{value}的感觉。"
            return f"你说过，{who}{'' if state else '不'}喜欢{value}。"
    self_query = re.search(r"我(?:说过|提过|告诉过你)?(?:自己)?(?:更|最|还)?喜欢", text)
    if followup or ((target or self_query) and re.search(r"喜欢(?:什么|啥|哪种|哪一)", text)):
        negative = "不喜欢" in text
        value = facts.recent_preference(owner, not negative)
        verb = "不喜欢" if negative else "喜欢"
        if value:
            return f"你提到{verb}{value}。" if owner == "我" else f"{who}{verb}{value}。"
        if owner == "我" and facts.other:
            return f"刚才说的是你{facts.other}的喜好。你自己的，我还不确定。"
        return f"我还不确定{who}{verb}什么。"
    if re.search(r"我(?:的)?[\w·]{1,8}喜欢(?:什么|哪种|啥)", text):
        return "我还不确定对方喜欢什么。"
    return None
