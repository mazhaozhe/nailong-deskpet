"""Resolve calendar omissions inside a revision chain, never from wall time."""
from datetime import date

import pytest

from apps.deskpet.backend.notice_rules import parse_notice_by_rules


@pytest.mark.parametrize("start,change,expected", [
    ("2032年4月11日18:00", "延期至4月15日16:00", "2032-04-15 16:00"),
    ("2032年12月29日18:00", "延期至1月6日11:25", "2033-01-06 11:25"),
    ("2032年1月2日18:00", "提前到12月31日16:00", "2031-12-31 16:00"),
    ("2032-04-11 18:00", "调整为04-15 16:00", "2032-04-15 16:00"),
    ("2032年2月17日18:00", "延期至29日12:20", "2032-02-29 12:20"),
])
def test_revision_inherits_year_only_from_its_own_cutoff(start, change, expected):
    row, other = parse_notice_by_rules(f"请于{start}前提交设计稿。{change}。请上传票据。").items
    assert row.deadline_hint.strftime("%Y-%m-%d %H:%M") == expected
    assert other.deadline_hint is None


def test_original_plan_without_polite_prefix_is_not_lost():
    row, = parse_notice_by_rules("原定4月17日18:00交草稿，现改到18日12:00。",
                                 reference_date=date(2031, 4, 1)).items
    assert "草稿" in row.text and row.deadline_hint.strftime("%Y-%m-%d %H:%M") == "2031-04-18 12:00"


def test_revisions_do_not_restore_a_disputed_deadline():
    row, = parse_notice_by_rules("请在2032年2月10日18:00前提交周报。调整为2月12日11:00。最终时间待确认。").items
    assert not row.deadline_hint and "待确认" in row.time_hint
