"""The citation selects an obligation, separate from formatting and timing."""
from datetime import date

import pytest

from apps.deskpet.backend.models import ChecklistItem, NoticeParseResult
from apps.deskpet.backend.notice_actions import NoticeEvidence
from apps.deskpet.backend.notice_document_agent import _ground_action, ground_pasted_tasks
from apps.deskpet.backend.notice_rules import parse_notice_by_rules


def candidate(quote, title):
    return ChecklistItem(text=title, action_evidence=quote, category="other")


def ground(text, quote, title):
    return _ground_action(candidate(quote, title), [NoticeEvidence(text)])


@pytest.mark.parametrize("lead", ["你这边只帮我", "你只要", "请你只", "麻烦你"])
def test_only_limits_which_object_and_preserves_direct_destination(lead):
    quote = lead + "把贴星标的那箱搬到北侧货架，另外两箱留在原处"
    title = "把贴星标的那箱搬到北侧货架，另外两箱留在原处"
    source = "刚才的车是司机自己的。" + quote + "。"
    lineage = []
    result, restored = ground_pasted_tasks(NoticeParseResult(items=[candidate(quote, title)]),
                                          source, "2028-03-01T08:00:00+08:00", lineage=lineage)
    assert not restored and lineage == ["m0"]
    row, = result.items
    assert "星标" in row.text and "两箱留在原处" in row.text
    local, = parse_notice_by_rules(source).items
    assert "两箱留在原处" in local.text
    assert not ground(source, quote, title.replace("北侧", "东侧"))
    assert not ground(source, quote, title.replace("两箱", "三箱"))


@pytest.mark.parametrize("person", ["你", ""])
def test_conditional_request_and_quoted_tail_share_one_gate(person):
    cue = "只有对方回信确认了"
    tail = person + "才去储物间找出两把备用钥匙交给他"
    source = cue + "，" + tail + "。"
    card, = parse_notice_by_rules(source).items
    assert card.time_hint == cue and not card.deadline_hint
    assert "钥匙" in card.text
    proposed = cue + "，才去储物间找出两把备用钥匙交给他"
    assert ground(source, tail, proposed)
    assert not ground(source, tail, proposed.replace("确认了", "拒绝了"))
    assert not ground(source, tail, "去储物间找出两把备用钥匙交给他")


@pytest.mark.parametrize("lead", ["你去", "你到"])
def test_motion_instruction_with_a_schedule_and_unchanged_neighbor(lead):
    quote = lead + "大厅东面挂无字的横幅"
    source = "后天下午，" + quote + "。已经挂着的旗子留在原处。"
    title = quote[1:] + "，已经挂着的旗子留在原处"
    row = ground(source, quote, title)
    assert row and row.text == title
    assert not ground(source, quote, title.replace("东面", "西面"))
    card, = parse_notice_by_rules(source, reference_date=date(2028, 2, 28)).items
    assert "横幅" in card.text and "旗子" in card.text and card.time_hint == "2028-03-01 下午"


@pytest.mark.parametrize("lead", ["你不用", "我会", "他们会", "之前你去过", "举例说", "你是不是", "谁让你"])
def test_disallowed_or_not_addressed_to_the_reader(lead):
    text = lead + "去大厅东面挂无字的横幅。"
    quote = "去大厅东面挂无字的横幅"
    assert not ground(text, quote, quote)
    assert not parse_notice_by_rules(text).items


@pytest.mark.parametrize("text", [
    "你去图书馆看书了吗？", "你去年的收据已经装好。", "你去大厅挂横幅的事取消了。",
    "你到公司的时候我就回家了。", "你去北门是你自己的事。", "你去公园的时候别忘了我。"
])
def test_background_motion_is_not_an_instruction(text):
    assert not parse_notice_by_rules(text).items


@pytest.mark.parametrize("tail", ["另外两箱留在原处", "别通知仓库，也不用联系经理"])
def test_document_join_uses_block_identity_rather_than_title_equality(tail):
    """Historical reconciliation contract. Current API routing is covered in test_v3_routes."""
    from dataclasses import replace
    from apps.deskpet.backend.notice_document_agent import DocumentCandidate, ReviewedCandidate, reconcile_tasks
    from apps.deskpet.backend.notice_document_service import _checklist, _local_items

    action = "你只帮我把条纹箱搬到北门"
    text = action + "，" + tail + "。"
    block = DocumentCandidate("1", text, "other", "第1页", text)
    entry = replace(block, text="明早路过的时候，把条纹箱搬到北门", evidence=action)
    item = ReviewedCandidate(entry, (block,), None, False, True, time_hint="明早路过的时候", model_id="m1")
    local = _local_items([block], {}, None)
    merged, added = reconcile_tasks([item], local, [block])
    result, ids = _checklist(merged), [row.model_id for row in merged]
    assert ids == ["m1"] and added == 0
    assert result.items[0].time_hint == "明早路过的时候"
    assert tail in result.items[0].text


def test_identical_prefix_in_another_block_does_not_merge():
    from dataclasses import replace
    from apps.deskpet.backend.notice_document_agent import DocumentCandidate, ReviewedCandidate, reconcile_tasks

    primary = "你把无字纸袋放到取件台"
    source = DocumentCandidate("1", primary, "other", "第1页", primary)
    second = replace(source, id="2", text=primary + "，别通知仓库", evidence=primary + "，别通知仓库")
    one = ReviewedCandidate(replace(source, text="送无字纸袋到取件台"), (source,), None, False, True)
    two = ReviewedCandidate(replace(second, id="2.1", text="把无字纸袋放到取件台，别通知仓库"), (second,), None, False, True)
    rows, added = reconcile_tasks([one], [two], [source, second])
    assert len(rows) == 2 and added == 1


def test_confirmed_role_in_premise_survives_the_rule_join():
    quote = "你才把水表照片交给他核对，别交合同"
    body = "如果他发来新读数，" + quote
    source = "计量员负责读表。" + body + "。"
    title = "如果计量员发来新读数，就把水表照片交给他核对，别交合同"
    ids = []
    result, added = ground_pasted_tasks(NoticeParseResult(items=[candidate(quote, title)]),
                                        source, "2028-03-01T08:00:00+08:00", lineage=ids)
    assert ids == ["m0"] and not added
    assert result.items[0].text == title
    assert not ground(source, quote, title.replace("计量员", "管理员"))
    assert not ground(source, quote, title.replace("新读数", "旧读数"))
    assert not ground("计量员和门卫负责读表。" + body, quote, title)
    assert not ground(source, quote, title.replace("别交合同", "交合同"))


def test_perfective_particle_in_adjacent_restriction_is_optional():
    quote = "你去礼堂南侧贴新的竖版海报"
    text = "明天上午，" + quote + "。已经贴好的红榜留在原处。"
    title = "去礼堂南侧贴新的竖版海报，已贴好的红榜留在原处"
    assert ground(text, quote, title)
    assert not ground(text, quote, title.replace("红榜", "蓝榜"))
