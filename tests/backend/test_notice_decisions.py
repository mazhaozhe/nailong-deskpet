"""Independent variants of messages with context, deadline revisions and local exemptions."""
from datetime import datetime
from unittest.mock import patch

import pytest

from apps.deskpet.backend import clock, notice_rules
from apps.deskpet.backend.notice_actions import NoticeEvidence
from apps.deskpet.backend.notice_projection import project
from apps.deskpet.backend.schemas import NoticeParseResponse


@pytest.fixture(autouse=True)
def business_date():
    with patch.object(clock, "real_now", return_value=datetime.fromisoformat("2026-12-20T09:00:00+08:00")):
        yield


def preview(source):
    return project(NoticeParseResponse(data=notice_rules.parse_notice_by_rules(source), mode="rules"),
                   source_text=source, now=clock.real_now())


@pytest.mark.parametrize("text,words", [
    ("社团招新安排：12月25日 14:00 前提交值班表。", ["提交", "值班表"]),
    ("《环境艺术》期末作业请在12月25日14:00前上传到校内平台。", ["环境艺术", "期末作业", "上传", "校内平台"]),
    ("辅导员：@全体成员 请于12月25日14:00前提交说明书。", ["提交", "说明书"]),
    ("请在2026年12月25日14:00前完成选课问卷。", ["完成", "选课问卷"]),
    ("转发：指导老师说请在12月25日 14:00 前提交汇报材料。", ["提交", "汇报材料"]),
    ("完成线上实验课 | 全体新生 | 截止：2026-12-25 14:00", ["完成", "实验课"]),
    ("纸质材料不再交，电子材料仍须于12月25日14:00前提交。", ["提交", "电子材料"]),
])
def test_action_is_independent_of_salutation_and_layout(text, words):
    out = preview(text)
    item, = out.data.items
    title = out.item_meta[0].action_text
    assert all(word in title for word in words)
    assert "14:00" not in title and "纸质" not in title
    assert item.deadline_hint.isoformat() == "2026-12-25T14:00:00+08:00"


@pytest.mark.parametrize("text", [
    "老师：@小周 请在12月25日14:00前提交你的报名表。",
    "教务处：请不要在12月25日14:00前提交说明书。",
    "举例：请在12月25日14:00前完成问卷。",
    "完成线上实验课 | 管理员 | 截止：2026-12-25 14:00",
    "辅导员已经在12月25日14:00前完成统计。",
    "电子材料无需提交，纸质材料也免交。",
])
def test_context_cannot_promote_closed_or_foreign_requests(text):
    assert not preview(text).data.items


@pytest.mark.parametrize("source,stamp", [
    ("请在12月26日18:00前提交展板。现提前至24日12:00。", "2026-12-24T12:00"),
    ("请提交展板，原定12月26日18:00，推迟到27日09:00。", "2026-12-27T09:00"),
    ("截止时间从12月30日18:00改为1月8日11:00，请上传手册。", "2027-01-08T11:00"),
    ("请在12月26日18:00前提交展板。延期至28日14:00。再提前到27日11:30。", "2026-12-27T11:30"),
    ("1月6日 18:00前上传登记单。", "2027-01-06T18:00"),
])
def test_latest_cutoff_replaces_previous(source, stamp):
    result = preview(source)
    item, = result.data.items
    assert item.deadline_hint.isoformat().startswith(stamp)
    assert ":" not in result.item_meta[0].action_text
    assert item.time_hint is None


def test_conflict_cannot_leave_an_old_alarm():
    source = "请完成安全考试，原通知截止12月24日 17:30，另一个版本写12月25日 15:00，最终时间待确认。"
    out = preview(source)
    item, = out.data.items
    assert item.deadline_hint is None and item.needs_review
    assert out.data.deadline_hint is None and "待确认" in item.time_hint
    assert "截止" not in out.item_meta[0].action_text


def test_change_cannot_cross_to_a_neighbouring_commitment():
    out = preview("请在12月26日18:00前提交展板。延期至27日11:00。请在12月28日14:30前提交照片。")
    assert [(i.deadline_hint.day, i.deadline_hint.hour) for i in out.data.items] == [(27, 11), (28, 14)]


def test_correction_requires_exact_evidence_and_no_invented_material_or_recipient():
    text = "值班员：@全体成员 《版画》期末作业请在12月30日18:00前提交到教室平台。更正，截止时间从12月30日18:00改为1月8日11:00。"
    source = NoticeEvidence(text)
    quote = "《版画》期末作业请在12月30日18:00前提交到教室平台"
    assert source.resolve_action(quote, "在1月8日11:00前将《版画》期末作业提交到教室平台。")
    for title in ("《版画》期末作业提交到个人邮箱", "向教室平台提交两份成绩单", "免交《版画》期末作业"):
        assert not source.resolve_action(quote, title)


def test_voice_date_has_no_fabricated_end_of_day():
    for message in ("12月25日前交作业", "下周三之前还书"):
        assert not notice_rules.parse_voice_by_rules(message).deadline
    for text in ("2027-01-08 18:00前还书", "1月8日 18:00 前交表"):
        assert notice_rules.parse_voice_by_rules(text).deadline.isoformat().startswith("2027-01-08T18:00")


def test_mixed_deliveries_match_singletons_and_do_not_merge_by_time():
    lines = ["明早请把 B-11 号资料放进收件柜。", "请在 2026-12-24 16:15 前把 B-12 号扫描件发给值班室。",
             "明早请把 B-13 号资料放进收件柜。"]
    whole = preview("\n".join(lines + lines[:1]))
    assert len(whole.data.items) == 3
    for line, item, meta in zip(lines, whole.data.items, whole.item_meta):
        single = preview(line)
        assert single.item_meta[0].action_text == meta.action_text
        original, = single.data.items
        assert (original.time_hint, original.deadline_hint) == (item.time_hint, item.deadline_hint)
    assert [i.time_hint for i in whole.data.items] == ["2026-12-21 早上", None, "2026-12-21 早上"]


def test_exempt_copy_and_independent_receipt():
    source = "纸质件免交，电子件仍须在12月28日15:00前提交。请尽快给冯老师回执。"
    result = preview(source)
    assert [m.action_text for m in result.item_meta] == ["提交电子件", "尽快给冯老师回执"]
    assert result.data.items[1].deadline_hint is None


def test_same_speaker_only_and_respect_excluded_field():
    source = ("通知日期2026年12月21日。小赵说，明天下午四点我离开学校。"
              "劳驾把报名表补全，赶在我离校前单独发给我。签字那栏留空，不要自己填。")
    result = preview(source)
    meta, = result.item_meta
    assert all(word in meta.action_text for word in ("报名表", "补全", "小赵", "签字那栏留空"))
    assert result.data.items[0].deadline_hint.isoformat().startswith("2026-12-22T16:00")
    assert not any(i.deadline_hint for i in preview(source.replace("我离校前", "同学离校前")).data.items)


def test_field_binding_accepts_reordering_but_rejects_object_drift():
    original = "借书预约。纸质件无需交，电子件仍须于12月25日14:00前提交。"
    ev = NoticeEvidence(original)
    quote = "电子件仍须于12月25日14:00前提交"
    assert ev.resolve_action(quote, "提交借书预约的电子件")
    assert not ev.resolve_action(quote, "提交还书预约的电子件")
    assert not ev.resolve_action(quote, "提交借书预约的纸质件")
    speech = "小叶说，明天上午九点我离开学校。"
    action = "请把申请表补全，赶在我离校前单独发给我。"
    ev = NoticeEvidence(speech + action + "签名那栏留空，不要自己填。")
    title = "把申请表补全，赶在小叶离校前单独发给小叶；签名那栏留空，不要自己填"
    assert ev.resolve_action(action, title)
    assert not ev.resolve_action(action, title.replace("发给小叶", "发给小熊"))


@pytest.mark.parametrize("text", [
    "明早请把示例照片放进收件柜。\n说明：上述内容仅供参考。",
    "转发：小李对阿明说请在12月25日14:00前提交作业。",
    "社团招新安排：大家不用在12月25日14:00前提交值班表。",
])
def test_unaddressed_material_cannot_be_promoted(text):
    assert not preview(text).data.items


@pytest.mark.parametrize("message,expected", [
    ("请上传答卷，截止12月26日 10:00。最终时间待确认。", None),
    ("请上传答卷，截止12月26日 10:00。改为12月30日 09:30。", "2026-12-30T09:30"),
    ("请在12月26日10:00前上传答卷。原定时间作废，延期到12月30日09:30。", "2026-12-30T09:30"),
    ("转发：辅导员说请在12月26日10:00前上传答卷。", "2026-12-26T10:00"),
    ("请在12月26日10:00前上传答卷。调整至12月28日08:45。", "2026-12-28T08:45"),
    ("请在12月26日10:00前上传答卷。时间待定。", None),
    ("请在12月26日10:00前上传答卷。改到27日08:45。", "2026-12-27T08:45"),
])
def test_followup_crosses_a_sentence_boundary_without_losing_authority(message, expected):
    item, = preview(message).data.items
    if expected:
        assert item.deadline_hint.isoformat().startswith(expected)
    else:
        assert item.needs_review and not item.deadline_hint and "待确认" in item.time_hint


def test_channel_only_cancellation_does_not_cancel_the_delivery():
    item, = preview("纸质版取消，电子版仍须于12月26日 10:00 前提交。").data.items
    assert item.text == "提交电子版" and item.deadline_hint.hour == 10


def test_batched_rows_can_mix_old_and_new_forms_at_same_time():
    source = "请在2027-01-03 12:00前提交手册。\n请在 2027-01-03 12:00 前把申请书发给小陈。"
    items = preview(source).data.items
    assert len(items) == 2 and items[0].deadline_hint == items[1].deadline_hint
