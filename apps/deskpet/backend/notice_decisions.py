"""Resolve a dated instruction and its amendments before either extractor votes.

An amendment owns a time field, not a second action. An unqualified edit can
bind only to its immediate predecessor. The same resolved record constrains
both citations and locally recovered items.
"""
from __future__ import annotations

from collections import Counter
from dataclasses import dataclass, replace
import re

from .notice_bindings import ActionRoles, Binding, _key

# Lexical tokens are intentionally independent from the deadline calculator.
# The latter owns calendar validity, timezone, precision and alert eligibility.
ISO_MINUTE = r"[0-9]{4}-[0-9]{2}-[0-9]{2} [0-9]{2}:[0-9]{2}"
TRANSFER = re.compile(
    rf"(?:(?P<day>(?:明天|后天|今天)(?:早上|上午|下午|晚上|中午)?|[今明][早晚])请|"
    rf"请(?:于|在)\s*(?P<due>{ISO_MINUTE})\s*前)\s*(?P<action>(?:把|将)(?P<object>[\w· -]{{2,45}})"
    r"(?P<verb>放进|放到|放回|放在|交给|发给|送到|送回|移入|寄给)(?P<target>[\w· -]{2,24}))")
COMPLEX_ROW = re.compile(r"取消|已|作废|改为|恢复|截止时间取消|不|别|无需|无须|示例|样例|过期|失效|仅供|上次|参考|如果|待定")

_DATE = r"(?:(?:\d{4}年)?\d{1,2}月)?\d{1,2}[日号]|(?:\d{4}[-/])?\d{1,2}[-/]\d{1,2}"
_CLOCK = r"(?:[01]?\d|2[0-3])[:：][0-5]\d"
_STAMP = re.compile(rf"(?<![\d/-])(?:{_DATE})\s*{_CLOCK}(?![\d:：+-])")
_MOVE = re.compile(r"改[为到成]|调整[至到为]|(?:延期|延后|推迟|提前|延长|顺延|更改)(?:至|到|为)")
_UNCERTAIN = ("待确认", "待定", "未确定", "没定", "另行通知", "以另行通知为准")
_PENDING = re.compile(r"(?:最终|最后|具体|截止|提交|交付)?(?:时间|日期|期限|截止)?(?:仍|尚|还)?(?:" + "|".join(_UNCERTAIN) + ")$")
_DISPUTED = re.compile(r"(?:别|不|不能|不要)(?:当|作|算)准$")
_VERB = re.compile(r"完成|提交|上交|上传|交回|交齐|交付|发送|递交|填报|交(?=到|给|至)")
_BLOCK = re.compile(r"不要|不用|不再|不必|不得|禁止|无需|无须|免交|免办|示例|举例|演示|已经|已完成|取消|作废|若|如果|假如|能否|是否|不需要|代为|请勿")
_REQUEST = re.compile(r"(?:请你?|麻烦你|需要|务必|仍然?须|仍然?需|必须|应当)")
_TARGET = re.compile(r"^(?:请你?|你|请大家|请各位|同学们?|大家|全体[\u4e00-\u9fff]{0,8})$")
_SCOPE = re.compile(r"(?:安排|通知|要求|提醒|公告|检查|老师|辅导员|主任|班长|组长|负责人|教务处)$")
_SPEECH = re.compile(r"([\w·]{2,6})说[，,：:]((?:明天|今天|后天)(?:上午|下午|晚上|早上)?(?:[一二两三四五六七八九十\d]{1,3}点半?|\d{1,2}:\d{2}))我([\w·]{2,10})")
_HANDOFF = re.compile(r"(?:请你?|麻烦你|劳驾)((?:把|将)[\w· -]{2,36})[，,]赶在我([\w·]{2,10})(?:之)?前((?:私下|单独)?(?:发给|送给|交给|传给))我")


def _handoff(lines: list[str], index: int, changes, counts) -> bool:
    if not index or not (request := _HANDOFF.fullmatch(lines[index])):
        return False
    speaker = _SPEECH.fullmatch(lines[index-1])
    if not speaker or _BLOCK.search(lines[index-1] + lines[index]):
        return False
    name, when, event = speaker.groups()
    step, reference, verb = request.groups()
    # Only fold a spelled-out departure into its matching short form.
    if event != reference and not (event.startswith("离开") and reference == "离" + event[-1]):
        return False
    spans = [lines[index]]
    title = f"{step}，{verb}{name}"
    after = lines[index+1] if index+1 < len(lines) else ""
    limit = re.fullmatch(r"([\w·]{1,12}栏留空)(?:[，,](?:不要|别)[\w·]{1,10})?", after)
    if limit and after not in changes and counts[after] == 1:
        spans.append(lines[index]+"。"+after)
        title += "，" + after
        changes[after] = None
    deadline = rf"赶在{re.escape(name)}(?:{_key(when)})?{reference}前"
    constraint = rf"(?:[,;]{_key(after)})?" if limit else ""
    first = re.escape(_key(step))
    pattern = rf"{deadline},{first},{verb}{name}{constraint}"
    if limit:
        pattern = rf"(?:{pattern}|{first},{limit[1]},{deadline}{verb}(?:我|{name}))"
    roles = ActionRoles(step, destination=verb + name, condition=f"赶在{name}{reference}前",
                        limitation=after if limit else "")
    changes[lines[index]] = Binding(title, tuple(spans), pattern, timing=when, roles=roles)
    return True


@dataclass(frozen=True)
class Revision:
    old: str
    new: str
    pending: bool = False
    direction: int = 0

    def apply(self, prior: str) -> str:
        """Resolve omitted month only from the old value in this very chain."""
        if self.pending:
            return "截止时间待确认"
        base = self.old or prior
        if self.old and prior and _key(self.old) != _key(prior):
            return "截止时间待确认"
        if re.match(r"^\d{1,2}[日号]", self.new):
            month = re.match(r"(?:(\d{4})[年/-])?(\d{1,2})[月/-]", base)
            if not month:
                return "截止时间待确认"
            year = month[1] + "年" if month[1] else ""
            return year + month[2] + "月" + self.new
        previous = re.match(r"(\d{4})[年/-](\d{1,2})[月/-]", base)
        revised = re.match(r"(\d{1,2})([月/-])", self.new)
        if previous and revised:
            year, start = map(int, previous.groups())
            end = int(revised[1])
            if (start, end) == (12, 1) and self.direction >= 0:
                year += 1
            elif (start, end) == (1, 12) and self.direction < 0:
                year -= 1
            elif self.direction * (end - start) < 0:
                return "截止时间待确认"
            separator = "年" if revised[2] == "月" else revised[2]
            return str(year) + separator + self.new
        return self.new


def _revision(fragment: str) -> Revision | None:
    fragment = re.sub(r"^(?:更正|修正|更新|再更正|原定时间作废)[，,：:]\s*", "", fragment)
    if _PENDING.fullmatch(fragment):
        return Revision("", "", True)
    # A report of conflicting versions updates the schedule, never the action.
    # Require time evidence and an explicit disavowal, not just two dates.
    if "截止" in fragment and not _VERB.search(fragment):
        tail = re.split("[，,]", fragment)[-1]
        if _PENDING.fullmatch(tail) or _DISPUTED.search(tail):
            return Revision("", "", True)
    change = _MOVE.search(fragment)
    if not change:
        return None
    left, right = fragment[:change.start()], fragment[change.end():].strip()
    stamp = _STAMP.match(right)
    if not stamp or right[stamp.end():].strip() not in ("", "前", "之前", "截止"):
        return None
    old = _STAMP.search(left)
    label = left[:old.start()] if old else left
    if not re.fullmatch(r"(?:现(?:在)?|再|已|现已|原定)?(?:截止|提交|交付|交稿|交件)?(?:时间|日期|期限)?(?:从|由)?", label.strip()):
        return None
    if old and left[old.end():].strip():
        return None
    direction = -1 if change[0].startswith("提前") else int(change[0].startswith(("延", "推迟", "顺延")))
    return Revision(old[0] if old else "", stamp[0], direction=direction)


@dataclass(frozen=True)
class Instruction:
    title: str
    citation: str
    cutoff: str
    # A renamed sender or time must not license changes to the object.
    def bind(self, line: str, cutoff: str, heading: str = "", restriction: str = "") -> Binding:
        title = _key(self.title)
        prefix = rf"(?:{re.escape(_key(heading))}[的,]?)?" if heading else ""
        tail = rf"(?:[;(,]{re.escape(_key(restriction))}\)?)?" if restriction else ""
        when = rf"(?:(?:在|于)?{re.escape(_key(cutoff))}(?:之前|前)?)?"
        action = re.escape(title)
        roles = None
        if (verb := _VERB.match(title)) and len(title) > verb.end():
            roles = ActionRoles(verb[0], title[verb.end():], context=heading, limitation=restriction)
            action = rf"(?:{action}|{re.escape(title[verb.end():])}{when}{verb[0]})"
        pattern = rf"{prefix}(?:请你?)?{when}(?:把|将)?{action}{tail}"
        pending = cutoff == "截止时间待确认"
        if pending:
            stamps = [re.escape(_key(t[0])) for t in _STAMP.finditer(line)]
            cited = ",".join(r"[\u4e00-\u9fff]{0,8}" + stamp for stamp in stamps)
            pattern = rf"(?:请你?)?{re.escape(title)}(?:\(截止时间待确认:{cited}\))?{tail}"
        return Binding(self.title, tuple(dict.fromkeys((self.citation, line))), pattern,
                       timing="" if pending else cutoff, planned=cutoff if pending else "", roles=roles)


def _body(line: str) -> tuple[str, bool]:
    """Discard envelopes, never an addressee or a restriction on an action."""
    body = line.removeprefix("转发：").removeprefix("转发:").strip()
    head, sep, tail = body.partition("：")
    if not sep:
        head, sep, tail = body.partition(":")
    broadcast = tail.lstrip().startswith(("@全体", "@所有人", "@大家"))
    if sep and len(head) <= 28 and (_SCOPE.search(head) or broadcast) and not _BLOCK.search(head):
        body = tail.strip()
    mention = re.match(r"^[@＠](?:全体成员|全体同学|所有人|大家)\s*", body)
    if mention:
        body = body[mention.end():]
    speech = re.match(r"^[\w·]{0,10}?(?:老师|辅导员|班长)说(?=请)", body)
    if speech:
        body = body[speech.end():]
    return body, body != line


def _instruction(line: str, edited: bool) -> Instruction | None:
    body, envelope = _body(line)
    if not body or body.startswith(("@", "＠")) or _BLOCK.search(body):
        return None
    stamp = _STAMP.search(body)
    if stamp:
        if edited and body[:stamp.start()].strip() == "原定":
            task = body[stamp.end():].strip()
            if re.fullmatch(r"(?:提交|交|上传|递交|上交|发送)[\w·《》-]{2,36}", task):
                return Instruction(task, body, stamp[0])
        if _STAMP.search(body, stamp.end()) or not re.search(r"^(?:之前|前)", body[stamp.end():].lstrip()):
            return None
        before = body[:stamp.start()].rstrip()
        suffix = re.sub(r"^\s*(?:之前|前)\s*", "", body[stamp.end():])
        before = before.removesuffix("在").removesuffix("于")
    else:
        if not edited:
            return None
        before, suffix = "", body
    request = _REQUEST.search(before)
    subject = ""
    if request:
        subject = before[:request.start()]
        if before[request.end():]:
            return None
        if _TARGET.fullmatch(subject):
            subject = ""
    elif before:
        return None
    if not stamp:
        suffix = _REQUEST.sub("", suffix, count=1) if _REQUEST.match(suffix) else suffix
    verb = _VERB.match(suffix)
    if not verb or not (subject or suffix[verb.end():]):
        return None
    if not edited and not (envelope or subject or verb[0] == "完成"):
        return None
    if subject and (not re.fullmatch(r"[\w·《》“” -]{1,50}", subject)
                    or re.search(r"(?:老师|同学|人员|专员|委员|组长|管理员|他|她|我|你|说|转告|告诉|要求)$", subject)):
        return None
    if re.search(r"[，,|：:]|负责|代交|由.+代", suffix):
        return None
    if subject and suffix == verb[0]:
        title = suffix + subject
    else:
        title = subject + suffix
    return Instruction(title, body, stamp[0] if stamp else "")


def _table(line: str) -> Instruction | None:
    cells = [s.strip() for s in line.split("|")]
    if len(cells) != 3 or not _TARGET.fullmatch(cells[1]) or _BLOCK.search(line):
        return None
    stamp = _STAMP.search(cells[2])
    if not stamp or not cells[2].startswith(("截止", "最晚")) or stamp.end() != len(cells[2]):
        return None
    title = cells[0].removeprefix("请")
    if not _VERB.match(title):
        return None
    return Instruction(title, line, stamp[0])


_ACTOR = re.compile(r"^(?:请|麻烦)?(?P<who>你|我|他|她)(?:也|还|再)?(?:负责|要|来|会|需要|得)?")
_ASSIGNED = re.compile(r"^(?:[\w·]{1,10}要求你(?:负责)?|你(?:也|还)(?:需要|要|得|负责))")
_UNASSERTED = re.compile(r"不|未|没|以前|去年|曾经|上次|如果|假如|是否")


def _responsibility(line: str, verbs: re.Pattern[str]) -> Binding | None:
    """Select a reader-owned action, keeping the other participant out of its citation."""
    clauses = re.split(r"(?=[，,])", line)
    owners: list[tuple[str, str, str]] = []
    for clause in clauses:
        original = clause
        clause = clause.lstrip("，, ").rstrip()
        actor = _ACTOR.match(clause)
        if not actor:
            if not owners or not clause.startswith(("别", "不要", "请勿")):
                return None
            who, span, action = owners[-1]
            owners[-1] = who, span + original, action + original
            continue
        action = clause[actor.end():]
        core = action.removeprefix("去")
        verb = verbs.search(core) if core.startswith(("把", "将")) else verbs.match(core)
        if not verb or _BLOCK.search(action) or action.endswith(("吗", "么")):
            return None
        owners.append((actor["who"], clause, action))
    mine = [pair for pair in owners if pair[0] == "你"]
    if len(mine) != 1 or len(owners) < 2:
        return None
    _, clause, action = mine[0]
    spans = (clause, action, line)
    return Binding(action, spans, rf"(?:请你?|你)?{re.escape(_key(action))}")


def may_resolve(text: str) -> bool:
    # All precise stamps contain a clock separator. Do not maintain a second
    # vocabulary of amendment verbs in the caller.
    return (":" in text or "：" in text or "你" in text or "请把" in text or "请将" in text or "截止" in text
            or "赶在我" in text or any(term in text for term in _UNCERTAIN))


_OBJECT_EDIT = re.compile(
    r"^(?:(?:刚通知|更正|更新|最新通知)[，,：:])?(?P<subject>[\w·-]{2,45}?)(?:的)?"
    r"(?:(?P<cancel>不用|无需|不必|不再)(?:再)?|(?:截止(?:时间|日期)?)?(?:改为|调整至|改在|改到))"
    r"(?P<detail>[^，,]{1,60})(?:[，,](?P<note>[^，,]{1,24}))?$")
_NEW_STAMP = re.compile(rf"(?:{_DATE})(?:{_CLOCK}|早上|上午|下午|晚上|中午)")


def _object_changes(lines: list[str], changes: dict[str, Binding | None]) -> None:
    """Resolve an edit against already seen transfers, not the last row of the list."""
    active: dict[str, dict[str, tuple[str, str]]] = {}
    for line in lines:
        if line in changes:
            continue
        row = TRANSFER.fullmatch(line)
        if row and not COMPLEX_ROW.search(line):
            active.setdefault(_key(row["object"]), {})[line] = row["verb"], _key(row["target"])
            continue
        if not active or not (edit := _OBJECT_EDIT.fullmatch(_key(line))):
            continue
        group = active.get(edit["subject"], {})
        detail, note = edit["detail"], edit["note"] or ""
        stamp = _NEW_STAMP.match(detail)
        if not edit["cancel"] and not stamp:
            continue
        route = detail[stamp.end():] if stamp else detail.removesuffix("了")
        if not route and edit["cancel"]:
            continue
        if note and not re.fullmatch(r"(?:这[一]?(?:项|件事)|其他项目)?(?:已)?(?:取消|撤回|照常)|(?:收件人|地点|地址)(?:不变|还是.+)", note):
            continue
        matches = [key for key, (verb, target) in group.items()
                   if (not route or route == verb + target or (verb.startswith("放") and route == "放到" + target))
                   and ("还是" not in note or note.endswith("还是" + target))]
        if len(matches) != 1:
            continue
        original, = matches
        if edit["cancel"]:
            changes[original] = None
            group.pop(original)
        else:
            old = TRANSFER.fullmatch(original)
            title = old["action"]
            when = stamp[0]
            clock = re.search(r"\d{2}:\d{2}$", when)
            when = when[:clock.start()] + " " + when[clock.start():] if clock else when
            changes[original] = Binding(title, (original, title), re.escape(_key(title)),
                                        timing=when if clock else "", planned="" if clock else when)
        changes[line] = None


def resolve(lines: list[str], changes: dict[str, Binding | None], verbs: re.Pattern[str]) -> None:
    if any("改" in s or "不用" in s or "撤回" in s or "取消" in s or "调整" in s or "无需" in s for s in lines):
        _object_changes(lines, changes)
    counts = Counter(lines)
    for index, line in enumerate(lines):
        if line in changes or counts[line] != 1:
            continue
        transfer = TRANSFER.fullmatch(line)
        if transfer and COMPLEX_ROW.search(line):
            if _BLOCK.search(line):
                changes[line] = None
            continue
        assigned = _ASSIGNED.match(line)
        if "你" in line:
            if ("，" in line or "," in line) and (owned := _responsibility(line, verbs)):
                changes[line] = owned
                continue
            if assigned and (_UNASSERTED.search(assigned[0]) or _BLOCK.search(re.split("[，,]", line, maxsplit=1)[0])):
                changes[line] = None
                continue
        if "赶在我" in line and _handoff(lines, index, changes, counts):
            continue
        if "|" in line:
            if row := _table(line):
                changes[line] = row.bind(line, row.cutoff)
            continue
        request = line[assigned.end():] if assigned else line
        parts = [p.strip() for p in re.split("[，,]", request)]
        if not transfer and not assigned and len(parts) == 1 and not _STAMP.search(line) and not _REQUEST.match(line):
            continue
        # In a closed/open pair the exemption belongs to its own object.
        restriction = ""
        if len(parts) == 2 and re.search(r"不用交|免交|无需交|不再交|不用提交|取消", parts[0]) and re.search("仍须|仍需|仍然须|仍然需", parts[1]):
            restriction = parts.pop(0).removesuffix("了")
        revisions = []
        base = ""
        # Bind a trailing cutoff to its action before applying a later correction.
        if len(parts) == 2 and index + 1 < len(lines) and _revision(lines[index + 1]):
            original = re.fullmatch(r"截止(?:时间)?[：:]?\s*(.+)", parts[1])
            if original and _STAMP.fullmatch(original[1]):
                base = original[1]
                parts.pop()
        if len(parts) > 1:
            if _PENDING.fullmatch(parts[-1]):
                # No old candidate survives a declared unresolved conflict.
                if any(_VERB.search(p) for p in parts[1:-1]):
                    continue
                revisions.append(Revision("", "", True))
                parts = parts[:1]
            elif revision := _revision(parts[0]):
                revisions.append(revision)
                parts.pop(0)
            elif revision := _revision(parts[-1]):
                revisions.append(revision)
                parts.pop()
                if len(parts) == 2 and parts[-1].startswith(("原定", "截止")) and (old := _STAMP.search(parts[-1])):
                    base = old[0]
                    parts.pop()
        if len(parts) != 1:
            continue
        end = index + 1
        while end < len(lines) and (revision := _revision(lines[end])):
            if lines[end] in changes or counts[lines[end]] != 1:
                break
            revisions.append(revision)
            end += 1
        if transfer:
            task = Instruction(transfer["action"], transfer["action"], transfer["day"] or transfer["due"])
        else:
            task = _instruction(parts[0], bool(revisions) or bool(assigned))
        if not task:
            continue
        cutoff = task.cutoff or base
        for revision in revisions:
            cutoff = revision.apply(cutoff)
        if cutoff or assigned:
            prior = lines[index-1] if index else ""
            heading = prior if re.fullmatch(r"[\w·]{2,16}", prior) and not _BLOCK.search(prior) else ""
            if cutoff == "截止时间待确认" and end < len(lines) and re.fullmatch(
                    r"[\w·]{2,18}(?:无需|不用|不必)[\w·]{1,8}", lines[end]):
                restriction = lines[end]
            decision = task.bind(line, cutoff, heading, restriction)
            if transfer:
                decision = replace(decision, spans=(line, transfer["action"]))
                if transfer["day"] == cutoff:
                    decision = replace(decision, timing="", planned=cutoff)
            if end > index + 1:
                # The document reader uses the final cited clause to recover
                # the paragraph that supplied the correction. Keep the short
                # action spans too, for models citing just the instruction.
                chain = "。".join(lines[index:end])
                decision = replace(decision, spans=(chain, *decision.spans))
            changes[line] = decision
            changes.update(dict.fromkeys(lines[index+1:end]))
