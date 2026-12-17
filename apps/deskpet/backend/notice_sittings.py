"""Identify a named occurrence without inferring a clock from its label."""
import re

_NAMED = re.compile(r"(?P<day>\d{4}-\d\d-\d\d|今天|明天|后天|[下本这]?周[一二三四五六日天]) "
                    r"(?P<session>[\w·]{1,6}?场)(?P<event>[\w·]{1,8}时)")


def named_sitting(value: str | None) -> re.Match | None:
    return _NAMED.fullmatch(value or "")
