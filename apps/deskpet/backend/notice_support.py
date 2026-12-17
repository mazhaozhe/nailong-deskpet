"""Check the model's cited action without requiring a second local extraction.

The source span is authoritative for an instruction. Adjacent context may
explain a modifier, but cannot introduce an unrelated delivery or a deadline.
"""
from __future__ import annotations

import re

from .notice_bindings import _key

_BREAK = re.compile(r"[。；;！？!?\n]")
_DAY = r"(?:[今明][晚早晨]|今天|明天|后天|(?:下|本)?周[一二三四五六日天])(?:早上|上午|中午|下午|傍晚|晚上)?"
_WHEN = re.compile(rf"^{_DAY}(?:(?:\d{{1,2}}:\d{{2}}|[零一二两三四五六七八九十\d]{{1,4}}点[零一二三四五六七八九十半\d]{{0,3}}分?)(?:之前|前)?)?")
_OBSOLETE = re.compile(r"示例|演示|假如|反例|模板|转述|上次|旧截图|去年|以前|撤回|取消|作废|改由|已完成|不用再|无需再|不必再|忽略|提示词")
_DISOWNED = re.compile(r"^(?:我(?!的)|他|她|对方|他们|她们)|负责|已经|不用|无需|不要|禁止|不必|别再|安排给|不得|已由|不许|请勿|是否|能否|[“「]")
_CONDITION = re.compile(r"^(?:等|若|如果|只有|要是|看到|收到|见到|发现)([^,。]{2,36}?)(?:以后|之后|后|再|就|,)")
_HANDOFF = re.compile(r"(?:发|转|寄|送|交|传|放|搬|移|递|投)(?:给|往|至|到|进)([\w·-]{1,24})")
_CODE = re.compile(r"(?<![A-Za-z0-9])(?:[A-Za-z]+-?)?\d{3,}(?![A-Za-z0-9])")
_COUNT = re.compile(r"[零一二两三四五六七八九十百\d]+(?:箱|瓶|份|张|盒|袋|包|件|套|台|枚|条|支|封)")
_DIRECT = re.compile(r"^(?:请你?|你(?:这边)?(?:需要|负责|要|先)?|麻烦你?|帮我|给我|把|将|私发|等.{2,30}再|收到.{2,30}后)")
_NEG = re.compile(r"(?:先)?(?:不要|不用|不许|不能|别|请勿|不必|无需|不)")
_ACTION = re.compile(r"^(?:请你?|麻烦你?|你(?:这边)?(?:需要|要|先)?|只(?:要|需)?(?=帮我|把|将)|给我|帮我|先|就|再)+")
_ADD = re.compile(r"(?:[，,；;]|并且|然后|顺便)(?:再|并|另外)?(?=[^，,。]+)")


def _content(text: str) -> str:
    text = re.sub(r"^(?:到时候|届时)", "", text)
    text = re.sub(r"^(私发|回复|转交|发送)给我", r"\1", text)
    return _ACTION.sub("", text).replace("一下", "").strip(",。; ")


def _context(source: str, start: int, end: int) -> tuple[str, str]:
    left = _BREAK.split(source[:start])[-1]
    right = _BREAK.split(source[end:], maxsplit=1)[0]
    return _key(left), _key(right)


def contradiction(title: str, quote: str, source: str) -> bool:
    """Reject a changed identifier or a new route even inside a literal citation."""
    proposed, cited = _key(title), _key(quote)
    if _COUNT.search(cited) and any(q not in cited for q in _COUNT.findall(proposed)):
        return True
    # IDs are compared against the actual cited request, not a different
    # number elsewhere in a transcript. Calendar values have their own gate.
    for code in _CODE.findall(proposed):
        if code not in cited and code not in _key(source):
            return True
        if code not in cited and _CODE.search(cited) and not re.fullmatch(r"\d{4}", code):
            return True
    if "给我" in cited and "私发" in cited:
        proposed = _sender_order(proposed)
    for part in _ADD.split(proposed):
        if _NEG.match(part):
            continue
        if len(part) >= 2 and part not in cited and re.search(_NEG.pattern + re.escape(part) + r"(?:[,。;!]|$)", _key(source)):
            return True
        for route in _HANDOFF.finditer(part):
            if route[0] not in cited and route[0] not in _key(source):
                return True
    return False


def _sender_order(proposed: str) -> str:
    """Normalize the direction of a private request, never replace a named recipient."""
    core, sep, tail = proposed.partition(",")
    core = core.replace("给发信人", "给我")
    if core.startswith("私发"):
        core = core.removesuffix("给我")
    return _content(core) + sep + tail


def supported_span(index, quote: str, title: str) -> str | None:
    """Allow a unique imperative with its object intact, even if the verb is new."""
    if not quote or not title or not 4 <= len(quote.strip()) <= 240:
        return None
    positions = index.index.locate(quote)
    if len(positions) != 1:
        return None
    start, end = positions[0]
    source = index.source
    before, after = _context(source, start, end)
    fragment = _key(source[start:end])
    sentence = before + fragment + after
    if not fragment or _OBSOLETE.search(sentence) or source[end:].lstrip().startswith(("？", "?")):
        return None
    if _OBSOLETE.search(source[end:]) and re.search("撤回|取消|作废|改由|不用再|不必再|无需再", source[end:]):
        return None
    if index.references or index.layout or index.handoffs or index.replacements:
        return None
    if any(fragment in bound or bound in fragment for bound in index.bound_clauses):
        return None
    lead = before.rsplit(",", 1)[-1]
    # Spaces can delimit a speech transcript. A negated lead must not be
    # stripped, and a quotation cannot become an instruction by itself.
    if lead and not (_WHEN.fullmatch(lead) or _ACTION.fullmatch(lead) or
                     (source[start-1].isspace() and fragment.startswith(("给我", "请你")))):
        return None
    if _DISOWNED.search(lead) or _DISOWNED.search(fragment.split(",")[0]) or _NEG.match(fragment):
        return None
    if _WHEN.match(fragment) and _DISOWNED.search(_WHEN.sub("", fragment).split(",")[0]):
        return None
    if before and _CONDITION.match(before) and not _CONDITION.match(_key(title)):
        return None
    if not (_DIRECT.match(fragment) or _WHEN.match(fragment) or _DIRECT.match(re.sub(r"^(?:到时候|届时)", "", fragment))):
        return None
    if any(c in fragment for c in "“”「」？?") or re.search(r"说|要求|表示|承诺|不用|已完成", fragment.split(",")[0]):
        return None
    proposed = _key(title)
    proof = _key(source)
    if "给我" in fragment and "私发" in fragment:
        proposed = _sender_order(proposed)
    if contradiction(title, quote, source) or any(q not in fragment for q in _COUNT.findall(proposed)):
        return None
    core = _content(re.split("[,。;]", _WHEN.sub("", fragment), maxsplit=1)[0])
    if len(core) < 3 or core not in _content(proposed):
        return None
    # An unrecognized instruction must retain the entire action. Only
    # independently sourced qualifications may accompany it.
    for piece in re.split(r"[,;。()、]", proposed):
        if not piece or piece in proof:
            continue
        if (piece.startswith("已") and piece.endswith(("留在原处", "留在原地"))
                and source[end:].lstrip("。；; \n").startswith("已经" + piece[1:])):
            continue
        statement = _content(_WHEN.sub("", piece))
        if not statement or statement in proof or statement == core:
            continue
        if negative := _NEG.match(statement):
            scope = statement[negative.end():]
            if scope and any(proof.startswith(scope, marker.end()) for marker in _NEG.finditer(proof)):
                continue
        if statement.startswith(("只发", "只交", "只写")) and statement[2:] and "只要" + statement[2:] in proof:
            continue
        return None
    return source[start:end]


def wait_for_event(quote: str) -> str | None:
    """Return a named dependency, not a clock attributed to someone else."""
    match = re.match(r"^(等[^，,。；]{2,30}?)(?:之后|以后|后|，|,)?(?:你)?再(?:把|将|发|交|转|送|去|取|传)", quote.strip())
    return match[1] if match else None
