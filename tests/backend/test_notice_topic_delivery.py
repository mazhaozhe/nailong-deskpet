"""Topic-first instructions must survive both extraction and reconciliation."""
from dataclasses import replace
from datetime import date

import pytest

from apps.deskpet.backend.models import ChecklistItem, NoticeParseResult
from apps.deskpet.backend.notice_actions import NoticeEvidence
from apps.deskpet.backend.notice_document_agent import (
    DocumentCandidate, ReviewedCandidate, _ground_action, ground_pasted_tasks, reconcile_tasks,
)
from apps.deskpet.backend.notice_rules import parse_notice_by_rules


def parse(text, title):
    result = NoticeParseResult(summary="", items=[ChecklistItem(
        text=title, action_evidence=text, category="deliverable")])
    lineage = []
    output, restored = ground_pasted_tasks(result, text + "。", "2029-06-03T08:00:00+08:00", lineage=lineage)
    assert lineage == ["m0"] and restored == 0
    return output.items[0]


@pytest.mark.parametrize("source,title,subject,where,when", [
    ("大赛的分组名单要在明天 17:25 之前发到评审群", "把大赛的分组名单发到评审群", "分组名单", "评审群", "17:25"),
    ("回执扫描件请于下周二上午九点前交到办公室", "将回执扫描件交到办公室", "回执扫描件", "办公室", "09:00"),
    ("明晚九点三十五前交的是平面图，传到设计区", "把平面图交到设计区", "平面图", "设计区", "21:35"),
    ("今天 16:30 之前提交的是入场表，发到会务组", "将入场表发到会务组", "入场表", "会务组", "16:30"),
])
def test_delivery_binds_object_and_channel_before_time(source, title, subject, where, when):
    card = parse(source, title)
    assert subject in card.text and where in card.text
    assert when in card.time_hint and not card.deadline_hint
    explicit, = parse_notice_by_rules(source, reference_date=date(2029, 6, 3)).items
    assert explicit.deadline_hint.strftime("%H:%M") == when
    evidence = NoticeEvidence(source)
    for wrong in (title.replace(where, "共享群"), title.replace(subject, "预算单")):
        assert not _ground_action(ChecklistItem(text=wrong, category="other", action_evidence=source), [evidence])


def test_storage_and_forbidden_transfer_remain_one_instruction():
    row = parse("另一份缴费单请自行保管，不得外传", "自行保管另一份缴费单，不得外传")
    assert "缴费单" in row.text and "不得外传" in row.text


@pytest.mark.parametrize("marker", ["最终", "实际", "现在统一", "各位"])
def test_discourse_marker_is_not_the_object_of_a_handoff(marker):
    from apps.deskpet.backend.notice_requests import topic_request
    assert topic_request(marker + "请在明天18:10前交到南门") is None


@pytest.mark.parametrize("prefix", ["老师说", "示例", "我负责的", "已经取消的", "如果", "不用提交的"])
def test_descriptions_cannot_create_requests(prefix):
    from apps.deskpet.backend.notice_actions import explicit_request
    assert not explicit_request(prefix + "名单要在明天 17:25 之前发到评审群")


@pytest.mark.parametrize("suffix,count", [("，别预约，也不要通知同事", 1), ("，再取一份样品", 2)])
def test_primary_evidence_and_only_restrictions_do_not_create_duplicates(suffix, count):
    primary = "你把样品袋上的颜色用笔描出来就行"
    full = primary + suffix
    def row(title, evidence, ident):
        block = DocumentCandidate("1", full, "other", "第1页", full)
        item = DocumentCandidate("1", title, "other", "第1页", evidence)
        return ReviewedCandidate(item, (block,), None, False, True, model_id=ident)
    model = row("用笔描出样品袋上的颜色", primary, "m0")
    rule = row(full[1:], full, None)
    cards, added = reconcile_tasks([model], [rule], [model.sources[0]])
    assert len(cards) == count and added == count - 1
    assert cards[0].model_id == "m0"
    if count == 1:
        assert "别预约" in cards[0].candidate.text and "不要通知同事" in cards[0].candidate.text
        assert "用笔描出样品袋上的颜色" in cards[0].candidate.text
        alternate = row("用笔描出样品袋上的颜色（不要预约，也不用通知同事）", primary, "m0")
        revised, added = reconcile_tasks([alternate], [rule], [alternate.sources[0]])
        assert not added and revised[0].candidate.text == alternate.candidate.text
        extended = row("用笔描出样品袋上的颜色，别预约场馆，也不用通知同事", primary, "m0")
        room = DocumentCandidate("1", "场馆还没开。" + full, "other", "第1页", full)
        revised, _ = reconcile_tasks([replace(extended, sources=(room,))],
                                     [replace(rule, sources=(room,))], [room])
        assert revised[0].candidate.text == extended.candidate.text


@pytest.mark.parametrize("source,obj,detail,next_step", [
    ("把巡检表的异常栏补一下，只写门开了两次，别写猜测。写好放到前台。", "异常栏", "门开了两次", "放到前台"),
    ("把借还簿里‘归还人’那一格填一下，只填代号，别填姓名。填完交给组长。", "归还人", "别填姓名", "交给组长"),
])
def test_bare_imperative_with_scoped_detail_and_followup(source, obj, detail, next_step):
    rows = parse_notice_by_rules(source).items
    assert len(rows) == 1
    assert all(x in rows[0].text for x in (obj, detail, next_step))


@pytest.mark.parametrize("source", [
    "示例，把巡检表的异常栏补一下，只写代号。",
    "不用把巡检表的异常栏补一下，只写代号。",
    "把巡检表的异常栏补一下，只写代号。后来取消了。",
])
def test_bare_imperative_respects_exclusions(source):
    assert not parse_notice_by_rules(source).items
