"""Shared, source-bound titles and citation matching for closed requests."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import timedelta
import re
import unicodedata


def _key(text: str) -> str:
    return "".join(unicodedata.normalize("NFKC", text).split()).rstrip("。;!")


@dataclass(frozen=True)
class Binding:
    title: str
    spans: tuple[str, ...]
    title_pattern: str
    timing: str = ""
    shift: timedelta | None = None

    def matches(self, quote: str, title: str) -> bool:
        citation = _key(quote)
        if not citation or not any(_key(span) == citation for span in self.spans):
            return False
        main = _key(title)
        if self.timing:
            main = re.sub(rf",?(?:最迟|截止|在)?{re.escape(_key(self.timing))}(?:前|交|前交)?$", "", main)
        return main == _key(self.title) or bool(re.fullmatch(self.title_pattern, main))


_WORD = r"[\w·-]{1,24}"
_NUMBER = r"(?:[一二两三四五六七八九十]{1,3}|\d{1,4})[个件张份套箱本支把台瓶袋盒面卷条块枚幅包节罐桶斤]"
_UNSAFE_CONTEXT = re.compile(
    r"示例|举例|样例|演示|上次|去年|以前|作废|取消|免交|撤销|撤回|不要|已经|假如|是否|[?？]")
