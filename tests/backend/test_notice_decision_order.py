"""Corrections and explicit abstentions outrank local recovery."""
from apps.deskpet.backend.notice_rules import parse_notice_by_rules
import pytest


def cards(text):
    return parse_notice_by_rules(text).items


@pytest.mark.parametrize("text", [
    "请把前者送到办公室。", "请把后者交给管理员。",
    "麻烦把迎新会的名单填到网盘。更正，网盘锁了，不用填了。",
    "证件有临时版和正式版。请把前者寄给秘书。最后两版都不用寄了。",
])
def test_final_decision_cannot_be_undone_by_a_recovery_pass(text):
    assert not cards(text)


def test_a_conditional_precise_time_has_priority_over_the_trigger():
    card, = cards("如果备用车道开放，请于2027年3月18日17:00前发地址。")
    assert card.time_hint == "2027-03-18 17:00 之前"
    assert not card.deadline_hint and card.needs_review


def test_adjacent_task_does_not_disable_grammatical_recovery():
    rows = cards("麻烦把遮阳帘卷到一半。请提交交班记录。")
    assert len(rows) == 2
    assert "遮阳帘" in rows[0].text and "交班记录" in rows[1].text


def test_late_restriction_only_applies_to_one_delivery():
    rows = cards("请提交发票。你负责把带红章那份投给会计部。我负责打印。会计部只收电子版。")
    assert len(rows) == 2 and "会计部只收电子版" in rows[-1].text
    assert "只收" not in rows[0].text


@pytest.mark.parametrize("trigger", ["等同事把会场图发来", "等设备复位"])
def test_waiting_clause_belongs_only_to_first_direct_request(trigger):
    first, second = cards(f"{trigger}，你先核对一下出口，把路线私发给我。请提交周报。")
    assert first.time_hint == trigger and first.deadline_hint is None
    assert "出口" in first.text and "路线" in first.text
    assert second.time_hint is None and second.deadline_hint is None
