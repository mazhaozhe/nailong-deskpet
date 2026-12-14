"""Archived, redacted DeepSeek fields exercise the real post-processor offline."""
import json
from pathlib import Path

import pytest

from apps.deskpet.backend.models import NoticeParseResult
from apps.deskpet.backend.notice_actions import NoticeEvidence
from apps.deskpet.backend.notice_document_agent import ground_pasted_tasks


def replay(index):
    path = Path(__file__).parents[1] / "fixtures/notice/deepseek-1213.json"
    record = json.loads(path.read_text(encoding="utf8"))["records"][index]
    parsed = NoticeParseResult.model_validate({"items": record["items"]})
    return ground_pasted_tasks(parsed, record["source"], "2026-12-13T11:00:00+08:00")


@pytest.mark.parametrize("index", [0, 2])
def test_name_before_verb_does_not_add_a_second_card(index):
    result, added = replay(index)
    assert added == 0 and len(result.items) == 2
    for name, subject in [("松球", "配音干声"), ("星砂", "片头曲")]:
        assert sum(name in item.text and subject in item.text for item in result.items) == 1
    assert not any("混音版" in item.text for item in result.items)


def test_a_trigger_does_not_create_an_extra_inspection():
    result, added = replay(1)
    assert added == 0 and len(result.items) == 1
    [item] = result.items
    assert all(k in item.text for k in ("刻反", "店家", "一张", "照片"))
    assert item.needs_review


@pytest.mark.parametrize("trigger", ["如果核对时发现数量不对", "你要是检查包装发现有破损", "若收到样品"])
def test_trigger_alone_is_not_an_instruction(trigger):
    text = trigger + "，请把照片发给小柳。"
    evidence = NoticeEvidence(text)
    assert not evidence.resolve_action(trigger, "检查样品")
    assert evidence.resolve_action("请把照片发给小柳", "把照片发给小柳")
    assert evidence.resolve_action(text, "把照片发给小柳")


def test_an_explicit_inspection_remains_actionable():
    evidence = NoticeEvidence("请检查玻璃。若检查玻璃时发现裂纹，请把照片发给值班员。")
    assert evidence.resolve_action("检查玻璃", "检查玻璃")
    assert evidence.resolve_action("把照片发给值班员", "把照片发给值班员")


@pytest.mark.parametrize("proposal, expected", [
    ("给阿月发两张红票", True),
    ("给阿星发两张红票", False),
    ("给阿月发两张蓝票", False),
    ("给阿月发一张红票", False),
    ("给阿月寄两张红票", False),
    ("给阿月发两张红票和照片", False),
])
def test_recipient_first_requires_same_object_quantity_verb_and_recipient(proposal, expected):
    from apps.deskpet.backend.notice_document_agent import _same_handoff
    assert _same_handoff("两张红票发给阿月", proposal) is expected
    assert _same_handoff(proposal, "两张红票发给阿月") is expected


@pytest.mark.parametrize("target, proposal, expected", [
    ("凭证单独发给杨老师", "给杨老师单独发凭证", True),
    ("凭证单独发给杨老师", "单独给杨老师发凭证", True),
    ("凭证单独发给杨老师", "给杨老师先发凭证", False),
    ("凭证单独发给杨老师", "给杨老师发凭证", False),
    ("图纸先寄给小黎", "给小黎先寄图纸", True),
    ("图纸先寄给小黎", "给小黎先寄图纸副本", False),
    ("场地图转发给小黎", "给小黎发场地图", False),
])
def test_delivery_modifiers_do_not_change_order_or_scope(target, proposal, expected):
    from apps.deskpet.backend.notice_document_agent import _same_handoff
    assert _same_handoff(target, proposal) is expected


@pytest.mark.parametrize("index", [3, 5, 6, 7, 8, 9])
def test_parenthesized_deadline_keeps_verified_deliveries(index):
    result, added = replay(index)
    assert len(result.items) == 2 and added == 0
    for name, destination, stamp in [("收据", "财务台", "08-09 16:00"), ("门票存根", "票务台", "08-10 11:00")]:
        [card] = [x for x in result.items if name in x.text]
        assert destination in card.text and card.deadline_hint.strftime("%m-%d %H:%M") == stamp


@pytest.mark.parametrize("suffix", ["，截止改为8月10日16点", "，截止改为2028年8月9日16点", "（原交给其他人，时间照旧）", "（原交票务台，现在交到门卫）", "（改交给其他人）", "，不用交了", "（时间照旧，实际交到门卫）", "，再把照片发群里"])
def test_extra_instructions_are_not_date_annotations(suffix):
    source = ("关于账单和存根的交接，原先都定在2027年8月9日16点前交给票务台。"
              "现在账单改交财务台，时间照旧；存根仍交票务台。")
    assert not NoticeEvidence(source).resolve_action("现在账单改交财务台", "把账单交到财务台" + suffix)


def test_inspection_report_can_be_understood_on_its_own():
    result, added = replay(4)
    assert added == 0 and len(result.items) == 2
    [report] = [item for item in result.items if "美工组" in item.text]
    assert all(word in report.text for word in ("掉漆", "插画框", "框号"))
    assert report.needs_review and report.deadline_hint is None
