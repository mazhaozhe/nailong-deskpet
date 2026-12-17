"""Resolve field changes in an explicit shared handoff followed by named updates."""
from __future__ import annotations

import re
from dataclasses import dataclass, replace

_STAMP = r"\d{4}[-年/]\d{1,2}[-月/]\d{1,2}[日号]?\s*(?:上午|下午|晚上)?\d{1,2}(?:点(?:半|\d{1,2}分)?|[:：]\d{2})"
_WORD = r"[\w·]{1,18}"
_SHARED = re.compile(
    rf"(?:关于|有关)([\w·、]{{3,80}})的交接[，,]\s*(?:原先|原定|原来|原本)(?:都|均)?(?:定)?在"
    rf"({_STAMP})前(交|发|寄|送)给({_WORD})")
_VARIANTS = re.compile(rf"([两二三四五六七八九2-9])份({_WORD})(?:原本|原来|原先|原定)(?:请你|麻烦你)(?:都|均)(发|交|寄|送)给({_WORD})")
_UPDATE = re.compile(
    rf"(?:现在|目前|这次|最后)?({_WORD}?)(?:那份|这份)?"
    rf"(?:(改|改为|仍|仍然|还是)([交发寄送])(?:给|到)?({_WORD})|"
    r"(不用|不必|无需|照|恢复)([交发寄送])(?:送|了)?)")
_TIME = re.compile(rf"(?:但)?(?:截止(?:时间)?|期限)(?:换到|改为|改到|推迟到|提前到)({_STAMP})前?")
_ALL = re.compile(r"([两二三四五六七八九2-9])份都([发寄交送])")
_REVERSE = re.compile(r"(?:刚才|之前)?(?:撤掉|取消)([\w·]{1,16})的决定(?:也)?取消了")
_INACTIVE = re.compile(r"示例|样例|取消|不用|不必|不要|已经|作废|仅供|如果|假如|免交|无需|负责|撤回|别再|不再|改交|改发|转交|是否")


@dataclass(frozen=True)
class Handoff:
    subject: str
    verb: str
    destination: str
    timing: str
    evidence: str
    active: bool = True
    alias: str = ""
    unchanged_time: bool = False
    original_destination: str = ""
    shared_clause: str = ""
    assignment: str = ""

    @property
    def text(self):
        return f"把{self.subject}{self.verb}给{self.destination}"

    def matches(self, quote: str, title: str) -> bool:
        """A changed field can only be cited together with its own object."""
        if self.assignment:
            fragment = "".join(quote.split()).rstrip("。；;")
            core = self.evidence.removeprefix("由你")
            if core not in fragment or fragment not in "".join(self.assignment.split()):
                return False
        elif self.shared_clause:
            fragment = quote.strip().rstrip("。；;")
            if not fragment or self.subject not in fragment:
                return False
            if fragment not in self.shared_clause and self.evidence not in fragment:
                return False
        elif self.evidence not in quote:
            return False
        names = {self.subject, self.alias or self.subject}
        if self.alias and self.subject.startswith(self.alias):
            names.add(self.alias + "那份" + self.subject[len(self.alias):])
        main = title.strip().rstrip("。")
        if self.timing:
            # Accept only an annotation of this item's effective date.
            dates = {self.timing, re.sub(r"^\d{4}年", "", self.timing)}
            stamp = "(?:" + "|".join(re.escape(t) for t in sorted(dates)) + ")(?:前|之前)?(?:完成)?"
            marker = rf"(?:最迟[在于]?|[在于]){stamp}"
            main = re.sub(rf"^{marker}(?=把|将)|{marker}(?={self.verb}(?:给|到|至))", "", main)
            note = rf"(?:(?:最迟|截止时间|截止|期限|时间)(?:为|改为|改到|于)?)?{stamp}"
            if self.unchanged_time:
                kept = r"(?:(?:截止)?时间(?:照旧|不变)|仍按原截止时间|截止不变|期限照旧)(?:为)?"
                note = rf"(?:{note}|{kept}(?:[，,]?{stamp}|[（(]{stamp}[）)])?)"
            if self.original_destination and self.original_destination != self.destination:
                old = rf"原(?:来)?{self.verb}(?:给|到)?{re.escape(self.original_destination)}"
                note = rf"(?:{note}|{old}(?:[，,]{note})?)"
            main = re.sub(rf"(?:[，,]\s*{note}|[（(]\s*{note}\s*[）)])$", "", main)
        if "不改收件人" in self.assignment or "收件人不变" in self.assignment:
            main = re.sub(rf"[（(]收件人不变(?:[，,]仍为{re.escape(self.destination)})?[）)]$", "", main)
        return any(re.fullmatch(rf"(?:把|将)?{re.escape(name)}(?:改|仍)?{self.verb}(?:给|到|至)?{re.escape(self.destination)}", main)
                   for name in names)


def _count(token: str) -> int:
    return int(token) if token.isdigit() else "零一二三四五六七八九".index(token.replace("两", "二"))


_DISTRIBUTED = re.compile(
    rf"(?P<objects>{_WORD}(?:、{_WORD}){{1,15}})(?:均|都)(?:须|需|要)在"
    rf"(?P<stamp>{_STAMP})前(?P<verb>交|发|寄|送)给(?P<dest>{_WORD})")
_EXCEPTION = re.compile(
    rf"(?:(?:更正|变更|调整)[：:])?(?:只|仅)?(?:延长|调整|更改|提前)"
    rf"(?P<subject>{_WORD})的(?:交稿时间|提交时间|截止时间|期限|截止日期)"
    rf"[，,](?:最迟|截止|改为|改到)(?P<stamp>{_STAMP})前?")


def _distributed(source: str) -> list[Handoff]:
    """Apply named exceptions to a closed list without borrowing a sibling's date."""
    if _INACTIVE.search(source):
        return []
    parts = [p.strip() for p in re.split(r"[。；;\n]+", source) if p.strip()]
    if parts and re.fullmatch(r"(?:给[\w·]{1,16}的)?(?:交稿|提交|交付)(?:提醒|通知|说明)", parts[0]):
        parts.pop(0)
    if not parts or not (group := _DISTRIBUTED.fullmatch(parts[0])):
        return []
    subjects = group["objects"].split("、")
    if len(set(subjects)) != len(subjects):
        return []
    items = {s: Handoff(s, group["verb"], group["dest"], group["stamp"], parts[0],
                         shared_clause=parts[0]) for s in subjects}
    for amendment in parts[1:]:
        update = _EXCEPTION.fullmatch(amendment)
        if not update or update["subject"] not in items:
            return []
        name = update["subject"]
        instruction = re.sub(r"^(?:更正|变更|调整)[：:]", "", amendment)
        evidence = re.split("[，,]", instruction, maxsplit=1)[0]
        items[name] = replace(items[name], timing=update["stamp"], evidence=evidence)
    return list(items.values())


_ASSIGNMENT = re.compile(
    rf"(?:(?:第[一二三\d]+次|最初|首次)?通知[：:]\s*)?"
    rf"(?P<action>由你(?:把|将)(?P<subject>[\w·-]{{1,32}}?)(?P<verb>交|寄|发|送)给(?P<to>{_WORD}))"
    rf"[，,]\s*(?:截止(?:时间)?|期限)[为：:]?\s*(?P<time>{_STAMP})")
_AMENDMENT = re.compile(
    rf"(?:(?:最后|再次)?(?:更正|更新|调整)[：:]\s*)?(?:(?:不改收件人|收件人不变)[，,]\s*)?"
    rf"(?:只|仅)?(?:截止(?:时间)?|期限|时间)?(?:改到|改为|延至|提前到|推迟到)({_STAMP})前?")
_OTHER_OWNER = re.compile(r"([\w·-]{1,32})由[\w·]{1,8}(?:提交|上交|发送)[，,](?:不必|不用|无需)代交")


def _assigned(source: str) -> list[Handoff]:
    """Only an unambiguous delivery can inherit a subjectless amendment."""
    parts = [p.strip() for p in re.split(r"[。；;\n]+", source) if p.strip()]
    head = _ASSIGNMENT.fullmatch(parts[0])
    if not head or _INACTIVE.search(parts[0]):
        return []
    stamp = head["time"]
    for index, part in enumerate(parts[1:], 1):
        if change := _AMENDMENT.fullmatch(part):
            stamp = change[1]
        elif index == len(parts) - 1 and (other := _OTHER_OWNER.fullmatch(part)) and other[1] not in head["subject"]:
            break
        else:
            # Never consume additional tasks, cancellations, or uncertain edits.
            return []
    return [Handoff(head["subject"], head["verb"], head["to"], stamp, head["action"],
                    assignment=source)]


def revised_handoffs(source: str) -> list[Handoff]:
    """Only consume a complete, unambiguous sequence. Other prose uses the general parser."""
    if "由你" in source and "给" in source:
        return _assigned(source)
    if "、" in source and ("均" in source or "都" in source):
        if deliveries := _distributed(source):
            return deliveries
    if not re.match(r"\s*(?:关于|有关|[两二三四五六七八九2-9]份)", source):
        return []
    head, *tail = re.split(r"[。；;\n]+", source.strip().rstrip("。；;"))
    if not tail or _INACTIVE.search(head):
        return []
    changes = [part.strip() for line in tail for part in re.split("[，,]", line) if part.strip()]
    if shared := _SHARED.fullmatch(head):
        names, stamp, verb, dest = shared.groups()
        keys = re.split("和|与|及|、", names)
        stem = ""
    elif variants := _VARIANTS.fullmatch(head):
        count, stem, verb, dest = variants.groups()
        stamp = ""
        keys = list(dict.fromkeys(m[1] for c in changes if (m := _UPDATE.fullmatch(c)) and ("那份" in c or "这份" in c)))
        if len(keys) != _count(count):
            return []
    else:
        return []
    if len(keys) < 2 or len(set(keys)) != len(keys) or not all(keys):
        return []
    items = {key: Handoff(key + stem, verb, dest, stamp, "", alias=key, original_destination=dest) for key in keys}
    current = None
    for part in changes:
        if part in ("等等", "撤销之前的决定"):
            current = None
            continue
        if (revoked := _REVERSE.fullmatch(part)) and revoked[1] in items and not items[revoked[1]].active:
            current = None  # require an affirmative instruction as well
            continue
        if (all_items := _ALL.fullmatch(part)) and _count(all_items[1]) == len(keys) and all_items[2] == verb:
            items = {k: replace(item, active=True, evidence=item.evidence if item.active else part)
                     for k, item in items.items()}
            current = None
            continue
        if current and items[current].active:
            if part in ("时间不变", "时间照旧", "截止不变", "期限照旧"):
                items[current] = replace(items[current], unchanged_time=True)
                continue
            if when := _TIME.fullmatch(part):
                items[current] = replace(items[current], timing=when[1], unchanged_time=False)
                continue
        update = _UPDATE.fullmatch(part)
        if not update:
            return []
        name, change, action, destination, state, status_action = update.groups()
        matches = [k for k in keys if k == name or (not stem and len(name) >= 2 and k.endswith(name))]
        if len(matches) != 1 or (action or status_action) != verb:
            return []
        current = matches[0]
        item = items[current]
        if destination and (_INACTIVE.search(destination) or (not change.startswith("改") and destination != item.destination)):
            return []
        enabled = state in ("照", "恢复") if state else item.active
        items[current] = replace(item, active=enabled, evidence=part, alias=name,
                                 destination=destination or item.destination)
    if not all(item.evidence for item in items.values()):
        return []
    return [item for item in items.values() if item.active]
