"""Explicit deadline deltas. A duration never supplies a date on its own."""

import re
from datetime import timedelta

_DELTA = re.compile(
    r"^(?:现在|本次|这次|现|改为)?(?:再|只)?(?:把|将)?(?:交稿|提交|交件|交付|上交)?"
    r"(?:期限|截止(?:时间|日期)?)\s*(?:再|统一)?"
    r"(?P<direction>推迟|延后|顺延|提前|往前挪|往后挪)(?:了)?(?:整整|整)?\s*"
    r"(?P<count>\d{1,4}|半|[零一二两三四五六七八九十]{1,3})\s*(?:个)?(?P<unit>小时|分钟|天|日)"
    r"(?:[，,](?:钟点|时间|时刻|地点|接收的组|收件人)不(?:变|动))?$"
)
_EARLIER = {"提前", "往前挪"}
_DIGITS = "零一二三四五六七八九"


def _quantity(word: str) -> float | None:
    if word.isdecimal():
        return int(word)
    if word == "半":
        return 0.5
    word = word.replace("两", "二")
    if len(word) == 1 and word in _DIGITS:
        return _DIGITS.index(word)
    if re.fullmatch(r"[一二三四五六七八九]?十[一二三四五六七八九]?", word):
        high, _, low = word.partition("十")
        return 10 * _DIGITS.index(high or "一") + _DIGITS.index(low or "零")
    return None


def adjustment(text: str) -> timedelta | None:
    match = _DELTA.fullmatch(text.strip())
    if not match:
        return None
    count = _quantity(match["count"])
    if not count or (count == 0.5 and match["unit"] != "小时"):
        return None
    minutes = count * {"分钟": 1, "小时": 60, "天": 1440, "日": 1440}[match["unit"]]
    return timedelta(minutes=-minutes if match["direction"] in _EARLIER else minutes)
