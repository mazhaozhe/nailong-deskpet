"""Minimal pairs for dates, amended instructions and model evidence."""

import pytest

from apps.deskpet.backend.notice_rules import parse_notice_by_rules


def parse(text):
    return parse_notice_by_rules("通知日期2027年1月4日。" + text).items


@pytest.mark.parametrize("day,iso", [
    ("明天", "2027-01-05"), ("周四", "2027-01-07"), ("下周一", "2027-01-11"),
    ("2027年1月8日", "2027-01-08"), ("2027-01-12", "2027-01-12"),
])
@pytest.mark.parametrize("joiner", ["，", "，并", "，然后", ", "])
@pytest.mark.parametrize("time,expected", [
    ("19:30", "19:30"), ("１８：１５", "18:15"), ("下午三点半", "15:30"), ("17点", "17:00"),
])
def test_later_clock_inherits_only_the_day(day, iso, joiner, time, expected):
    items = parse(f"请在{day}上午九点前上传回执{joiner}{time}前缴费。")
    assert [(i.text, i.deadline_hint and i.deadline_hint.isoformat()) for i in items] == [
        ("上传回执", f"{iso}T09:00:00+08:00"), ("缴费", f"{iso}T{expected}:00+08:00")]


@pytest.mark.parametrize("prefix", ["请在明天18:00前", "周五之前", "请于2027年1月9日", "请大家", "明天"])
@pytest.mark.parametrize("negative", ["不用", "不要", "不必", "无需", "请勿", "禁止", "无须"])
def test_negative_after_date_is_not_an_action(prefix, negative):
    assert parse(f"{prefix}{negative}上传旧材料。") == []


@pytest.mark.parametrize("directive", ["不要忘记提交申请", "请别忘记提交申请", "请检查是否已经提交申请"])
def test_negative_word_can_still_be_an_instruction(directive):
    [item] = parse(f"明天18:00前{directive}。")
    assert "提交申请" in item.text


@pytest.mark.parametrize("change", ["延至", "改为", "调整到", "提前至", "更正为"])
@pytest.mark.parametrize("separator", ["。", "，", "\n"])
def test_revision_replaces_the_cutoff_for_only_the_adjacent_action(change, separator):
    items = parse(f"请在明天10:00前缴费。请在周五18:00前上传回执{separator}截止时间{change}周四14:30。")
    assert [(i.text, i.deadline_hint and i.deadline_hint.isoformat()) for i in items] == [
        ("缴费", "2027-01-05T10:00:00+08:00"), ("上传回执", "2027-01-07T14:30:00+08:00")]


def test_revision_without_a_clock_does_not_keep_the_old_clock():
    [item] = parse("请在明天18:00前上传回执。截止时间改为下周一。")
    assert item.deadline_hint is None and item.time_hint == "2027-01-11 之前"


def test_date_scoped_cancellation_keeps_the_other_occurrence():
    [item] = parse("请在周四18:00前交表。请在周五18:00前交表。取消周四18:00前交表。")
    assert item.deadline_hint.isoformat() == "2027-01-08T18:00:00+08:00"


def test_numbered_list_does_not_make_new_calendar_days():
    items = parse("1. 请在明天12:00前提交报告。\n2. 18:00前缴费。")
    assert len(items) == 2
    assert items[1].deadline_hint is None and items[1].time_hint == "18:00"


def test_explicit_zone_is_not_inherited_as_local_time():
    items = parse("请在2027-01-08 10:00 UTC前提交报告，18:00前缴费。")
    assert len(items) == 2
    assert items[1].deadline_hint is None


def test_ambiguous_clock_is_not_silently_removed_from_title():
    [item] = parse("请提交三点建议。")
    assert "三点建议" in item.text


@pytest.mark.parametrize("label", ["示例", "仅供参考", "已作废", "旧通知", "取消", "已取消"])
@pytest.mark.parametrize("prefix", ["", "1. ", "二、"])
def test_excluded_label_cannot_be_stripped_into_a_live_request(label, prefix):
    [item] = parse(f"{prefix}【{label}】请提交旧表。请提交新表。")
    assert "新表" in item.text


@pytest.mark.parametrize("prefix", ["请先不要", "请暂时不要", "请先别", "请暂不", "请大家先不用"])
@pytest.mark.parametrize("time", ["", "明天18:00前", "周五之前"])
def test_postponed_negative_is_not_due(time, prefix):
    assert not parse(f"{time}{prefix}上传合同。")


@pytest.mark.parametrize("verb", ["补交回执", "上传证明", "提交申请", "回复班长"])
@pytest.mark.parametrize("who", ["未提交者", "尚未提交的同学", "未交的同学", "未报名的同学"])
def test_request_only_for_remaining_people(who, verb):
    [item] = parse(f"已提交的同学不用重复提交，{who}请在明天18:00前{verb}。")
    assert who in item.text and verb in item.text
    assert item.needs_review and item.deadline_hint is None
    assert item.time_hint == "2027-01-05 18:00 之前"


def test_negative_after_independent_cutoff_does_not_clear_first_date():
    [item] = parse("请在周三18:00前上传照片，周四18:00前请勿上传照片。")
    assert item.deadline_hint.isoformat() == "2027-01-06T18:00:00+08:00"
    assert "请勿" not in item.text


def test_change_replaces_negated_format():
    [item] = parse("请不要再提交旧表，改交电子版。")
    assert "交电子版" in item.text and "旧表" not in item.text


@pytest.mark.parametrize("change", ["调整到", "延至", "改为", "更正为"])
def test_revised_time_does_not_erase_condition(change):
    [item] = parse(f"如果预警升级，请在明天18:00前通知各组。截止时间{change}周五16:00。")
    assert item.deadline_hint is None and item.time_hint == "2027-01-08 16:00 之前"
    assert item.needs_review and "如果预警升级" in item.text


@pytest.mark.parametrize("notice", [
    "已交的不用交，未提交的同学，请在周四18:00前上传报告。",
    "其余同学无需重复上传，尚未提交的同学，请在周四18:00前上传报告。",
])
def test_comma_after_eligibility_does_not_make_it_mandatory(notice):
    [item] = parse(notice)
    assert "未提交的同学" in item.text and item.needs_review
    assert item.deadline_hint is None and item.time_hint == "2027-01-07 18:00 之前"


@pytest.mark.parametrize("label", ["取消", "已取消", "作废", "已作废"])
def test_cancellation_label_also_retracts_previous_request(label):
    [item] = parse(f"请提交旧表。请提交新表。【{label}】请提交旧表。")
    assert "新表" in item.text


@pytest.mark.parametrize("status", ["待定", "另行通知", "暂未确定"])
def test_unset_deadline_supersedes_the_exact_old_one(status):
    [item] = parse(f"请在周四17:00前交表。截止时间{status}。")
    assert item.deadline_hint is None and item.needs_review and status in item.time_hint
