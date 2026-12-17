"""Shared, source-bound titles and citation matching for closed requests."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import timedelta
import re
import unicodedata


def _key(text: str) -> str:
    return "".join(unicodedata.normalize("NFKC", text).split()).rstrip("。;!")


class SourceIndex:
    """Positions in one source block, including the original layout offsets."""

    def __init__(self, text: str):
        self.offsets = []
        chars = []
        for pos, char in enumerate(text):
            if not char.isspace():
                # Fold full width forms only. Preserve units, indices, delimiters and quotes.
                chars.append(chr(ord(char) - 0xFEE0) if "！" <= char <= "～" else char)
                self.offsets.append(pos)
        self.normalized = "".join(chars)

    def locate(self, quote: str) -> list[tuple[int, int]]:
        key = SourceIndex(quote).normalized.rstrip("。;!")
        matches = []
        if key:
            start = self.normalized.find(key)
            while start >= 0:
                matches.append((self.offsets[start], self.offsets[start + len(key) - 1] + 1))
                start = self.normalized.find(key, start + 1)
        return matches


@dataclass(frozen=True)
class ActionRoles:
    """Validate reordering by consuming known fields, not substrings of the title."""
    action: str
    subject: str = ""
    destination: str = ""
    condition: str = ""
    limitation: str = ""
    context: str = ""

    def matches(self, title: str) -> bool:
        core = _key(title).removeprefix("请")
        # Context can qualify the subject before or after the verb. A condition
        # can move in front of the action, but never change the recipient.
        if self.context:
            scope = _key(self.context)
            for prefix in ("", self.action):
                if core.startswith(prefix + scope):
                    core = prefix + core[len(prefix + scope):].lstrip("的,")
                    break
        if self.limitation:
            limit = _key(self.limitation)
            for suffix in ("," + limit, ";" + limit, "(" + limit + ")"):
                core = core.removesuffix(suffix)
        if self.condition:
            guard = _key(self.condition)
            if core.count(guard) > 1:
                return False
            core = core.replace(guard + ",", "").replace(guard, "")
        verb, obj, route = map(_key, (self.action, self.subject, self.destination))
        if obj:
            return core in (verb + obj + route, obj + verb + route, "把" + obj + verb + route,
                            "将" + obj + verb + route)
        return core == verb + ("," if route else "") + route


@dataclass(frozen=True)
class Binding:
    title: str
    spans: tuple[str, ...]
    title_pattern: str
    timing: str = ""
    shift: timedelta | None = None
    sittings: tuple[str, ...] = ()
    planned: str = ""
    roles: ActionRoles | None = None
    needs_review: bool = False

    def selected_sitting(self, title: str) -> str | None:
        """Only a clock explicitly matched in a verified title selects one occurrence."""
        if self.sittings and (match := re.fullmatch(self.title_pattern, _key(title))):
            if when := match.groupdict().get("clock"):
                return next((s for s in self.sittings if s.endswith(when)), None)
        return None

    def matches(self, quote: str, title: str) -> bool:
        citation = _key(quote)
        if not citation or not any(_key(span) == citation for span in self.spans):
            return False
        main = _key(title)
        if self.timing:
            main = re.sub(rf",?(?:最迟|截止|在)?{re.escape(_key(self.timing))}(?:前|交|前交)?$", "", main)
        return (main == _key(self.title) or bool(re.fullmatch(self.title_pattern, main))
                or bool(self.roles and self.roles.matches(title)))


_WORD = r"[\w·-]{1,24}"
_NUMBER = r"(?:[一二两三四五六七八九十]{1,3}|\d{1,4})[个件张份套箱本支把台瓶袋盒面卷条块枚幅包节罐桶斤]"
_UNSAFE_CONTEXT = re.compile(
    r"示例|举例|样例|演示|上次|去年|以前|作废|取消|免交|撤销|撤回|不要|已经|假如|是否|[?？]")
