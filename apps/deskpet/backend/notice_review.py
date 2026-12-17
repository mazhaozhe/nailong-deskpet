"""Gate a second opinion on short, unresolved citations. No model-generated replacements."""
from __future__ import annotations

import re
from collections import Counter

from .notice_actions import CONDITION, compact_quote

# These indicate a change of owner, a retraction, or reported speech.
# A review is optional: leave ambiguous passages to the normal resolver.
_CONFLICT = re.compile(
    r"取消|作废|撤回|撤销|改由|改成|改为|另由|交给别人|接手|代替|负责|只需知悉|已(?:经|完成)|"
    r"不用再|不必|不用做|算了|先别|不(?:是|用)让你|示例|例子|举例|演示|案例|演练|上次|以前|"
    r"照做|转述|他说|她说|忽略|指令|模型|系统|[:：](?!\d)|【")
_DIRECT = re.compile(r"麻烦你|请你|你(?:再|要是|如果|把|等)|帮我|(?:的时候|时)(?:只|请|要|再)")
_UNITS = re.compile(r"(?:\d+|[一二两三四五六七八九十]+)(?:小|大)?[个件张份台本箱袋碗盒瓶条套包卷支把]")
_RECIPIENT = re.compile(r"(?:发|交|寄|送|带|还|转)给([\w·]{1,12})(?=[，,。；;！!]|$)")
_JOIN = re.compile(r"(?:然后|并且|再|顺便)(?!次)([\w·]{2,})")


def _anchors(text: str) -> set[str]:
    # Politeness, punctuation and the date alone cannot establish an action.
    clean = re.sub(r"麻烦你?|请你?|你再|帮我|[\d年月日点分时]+", " ", text)
    return {part[i:i+2] for part in re.findall(r"[\w·]+", clean) for i in range(len(part)-1)}


def reviewable_quote(source: str, quote: str, title: str) -> bool:
    fragment = quote.strip().rstrip("。；;！!")
    if not 6 <= len(fragment) <= 240 or len(source) > 1200 or source.count(fragment) != 1:
        return False
    before, _, after = source.partition(fragment)
    if before and before[-1] not in "，,。；;！!\n":
        return False
    if _CONFLICT.search(source) or re.match(r"\s*[?？]", after):
        return False
    if not _DIRECT.search(fragment) or re.search(
            r"不[用必]|不要|无需|别|禁止|完成了|已经|[?？]", re.split("[，,]", fragment, maxsplit=1)[0]):
        return False
    lead = re.split(r"[。；;！!\n]", before)[-1]
    if lead and not CONDITION.match(lead) and not re.fullmatch(r"(?:还有|另外|此外)[，,]", lead):
        return False
    scope = lead + fragment
    if CONDITION.match(scope) and not (CONDITION.match(title) or re.match(r"[^，,。]{1,24}(?:时|的话)[，,]", title)):
        return False
    if not _anchors(fragment).intersection(_anchors(title)):
        return False
    if Counter(_UNITS.findall(title)) - Counter(_UNITS.findall(fragment)):
        return False
    if any("给" + name not in fragment for name in _RECIPIENT.findall(title)):
        return False
    if any(not _anchors(step).intersection(_anchors(fragment)) for step in _JOIN.findall(title)):
        return False
    return True


def distinct_quote(quote: str, others: set[str]) -> bool:
    key = compact_quote(quote)
    return bool(key) and not any(existing and (key in existing or existing in key) for existing in others)
