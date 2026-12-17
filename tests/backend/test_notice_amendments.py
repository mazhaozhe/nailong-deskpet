"""Contract for field-scoped corrections, handoffs and uncertain cutoffs."""
from datetime import date, datetime

import pytest

from apps.deskpet.backend.notice_actions import NoticeEvidence
from apps.deskpet.backend.notice_projection import project
from apps.deskpet.backend.notice_records import collect_records
from apps.deskpet.backend.notice_rules import parse_notice_by_rules
from apps.deskpet.backend.schemas import NoticeParseResponse


def preview(source):
    return project(NoticeParseResponse(data=parse_notice_by_rules(source), mode="rules"),
                   now=datetime.fromisoformat("2028-02-28T23:26:00+08:00"), source_text=source)


WORK = "《蓝天》英文稿，请你把第 3 页的 red 换成 blue，明天 14:00 前把改好的 PDF 发给排版组。"


@pytest.mark.parametrize("updates,page,word,stamp", [
    ("更正，是第 8 页。再更正，替换词用 green，交稿改到后天 11:30 截止。", 8, "green", "2028-03-01 11:30"),
    ("更正，换成 green。", 3, "green", "2028-02-29 14:00"),
    ("更正，截止改为后天 09:00。", 3, "blue", "2028-03-01 09:00"),
])
def test_delivery_changes_only_named_fields(updates, page, word, stamp):
    result = preview(WORK + updates)
    meta, = result.item_meta
    item, = result.data.items
    assert all(s in meta.action_text for s in ("《蓝天》", f"第{page}页", "red", word, "PDF", "排版组"))
    assert "明天" not in meta.action_text and "后天" not in meta.action_text
    assert item.time_hint == stamp + " 之前" and item.deadline_hint is None
    assert meta.time_facts[0].role == "deadline"
    evidence = NoticeEvidence(WORK + updates)
    assert evidence.resolve_action(item.action_evidence, item.text)
    assert not evidence.resolve_action(item.action_evidence, item.text.replace(word, "white"))


def test_cancel_does_not_leak_previous_cutoff_or_bind_another_task():
    result = preview(WORK + "更正，是第 7 页。交稿取消，不用改了。请上传考勤表。")
    assert [m.action_text for m in result.item_meta] == ["请上传考勤表"]
    assert not result.item_meta[0].time_facts


def test_uncertain_deadline_and_event_are_independent():
    source = "你如果想参展，就把照片交给策划组。展期定在四月七日，交件截止另行通知。"
    raw, = parse_notice_by_rules(source).items
    assert raw.time_hint == "展期四月七日；截止另行通知"
    result = preview(source)
    item, = result.data.items
    assert item.needs_review and not item.deadline_hint
    assert item.time_hint == "2028-04-07 展期；截止另行通知"


def parse_blocks(*blocks):
    records = collect_records(blocks)
    return [item for block in blocks for item in parse_notice_by_rules(
        block, reference_date=date(2028, 2, 28), records=records).items], records


def test_unique_reference_updates_destination_and_day_even_across_blocks():
    items, records = parse_blocks(
        "B2 封面\n请你把「明」字的首笔加粗。\n明天 13:20 前将底稿发给编辑部。\nB4 摘要\n管理员在明天 11:00 前交稿。",
        "复核\nB2\n首笔加粗照办，改交设计组，不再发编辑部。\n交稿时间顺延一天，钟点不变。\nB4 不变。")
    item, = items
    assert all(s in item.text for s in ("B2", "明", "首笔加粗", "底稿", "设计组"))
    assert "编辑部" not in item.text and records.origins[item.action_evidence] == (0, 1)
    assert item.deadline_hint.isoformat() == "2028-03-01T13:20:00+08:00"


def test_table_owner_time_and_scope_are_local():
    items, _ = parse_blocks("时段 | 经手人 | 北区分工\n明早 | 你 | 把 3 只木箱按编号排成一列\n司机 | 给车辆加油",
                            "区号 | 执行说明\n东区 | 原工单撤销。\n西区 | 后天下午请你把书箱移到西区门口。")
    assert len(items) == 2
    assert "北区" in items[0].text and "3 只木箱" in items[0].text and "司机" not in items[0].text
    assert "书箱" in items[1].text
    assert [i.time_hint for i in items] == ["2028-02-29 早上", "2028-03-01 下午"]


@pytest.mark.parametrize("source,keywords,when", [
    ("小叶说“等我回来就拍照”。你这边等她传来截图以后，帮我核实一下右上角的编号。",
     ["核实", "右上角的编号"], "等她传来截图以后"),
    ("明早你给库房那三只箱子各贴一张标签就行了别碰门边那只 小林已经收好了",
     ["三只箱子各贴一张标签", "别碰门边那只"], "2028-02-29 早上"),
    ("明天送货司机九点半来取货物。请你赶在司机来取之前，把木箱搬到楼下，给他腾出通道。大箱留着，别搬。",
     ["木箱搬到楼下", "大箱留着", "别搬"], "2028-02-29 09:30 司机来取前"),
    ("旧平面图里那条点线是原来的管道。请你把它标成消防通道。右侧的楼名不要改。",
     ["旧平面图", "点线", "管道", "标成消防通道", "楼名不要改"], None),
])
def test_action_with_local_limits(source, keywords, when):
    result = preview(source)
    meta, = result.item_meta
    item, = result.data.items
    assert all(word in meta.action_text for word in keywords)
    assert item.time_hint == when and item.deadline_hint is None


@pytest.mark.parametrize("source", [
    "旧平面图里那条点线是原来的管道。请你不要把它标成消防通道。右侧的楼名不要改。",
    "明早他给库房那三只箱子各贴一张标签就行了别碰门边那只",
    "你这边等她传来截图以后，不用帮我核实编号。",
])
def test_other_owner_or_prohibition(source):
    assert not preview(source).data.items


def test_distinct_events_use_same_assignment_day_without_guessing_clocks():
    result = preview("后天轮到你，展厅的“画展”每天有早场和晚场。早场开场时、晚场开场时，麻烦你分别记一次画展来了多少人。")
    assert [i.time_hint for i in result.data.items] == ["2028-03-01 早场开场时", "2028-03-01 晚场开场时"]
    assert all("画展来了多少人" in m.action_text for m in result.item_meta)


def test_sittings_keep_source_subject_in_display_title():
    result = preview("明天的《南湾》是循环演出。你在 10:25 和 17:25 各敲一次木鱼。")
    assert [m.action_text for m in result.item_meta] == ["《南湾》敲一次木鱼"] * 2


def test_separate_roles_even_when_storage_hint_has_one_field():
    result = preview("今天傍晚你到北堤清点白色木箱还剩几个。明天中午前把结果报给值班组。")
    meta, = result.item_meta
    assert [(fact.role, fact.value) for fact in meta.time_parts] == [
        ("schedule", "2028-02-28 傍晚"), ("deadline", "2028-02-29 中午 之前")]


@pytest.mark.parametrize("source, due, subject", [
    ("后天轮到你，广场的电影每天有午场和夜场。午场散场时、夜场散场时，请你分别记一次电影来了多少人。",
     ["2028-03-01 午场散场时", "2028-03-01 夜场散场时"], "电影"),
    ("明天的《明月》是循环放映。你在 09:30 和 19:30 各拉一次幕布。",
     ["2028-02-29 09:30", "2028-02-29 19:30"], "《明月》"),
])
def test_file_merge_and_projection_keep_both_occurrences(source, due, subject):
    from apps.deskpet.backend.notice_document_agent import DocumentCandidate, reconcile_tasks
    from apps.deskpet.backend.notice_document_service import _checklist, _local_items

    blocks = [DocumentCandidate("1", source, "other", "第 1 页", source)]
    tasks = _local_items(blocks, {}, None)
    assert len(tasks) == 2
    # Reconcile a partial pass against the complete list from the same document.
    for partial in [tasks[:1], tasks[1:]]:
        combined, count = reconcile_tasks(partial, tasks, blocks)
        assert count == 1 and len(combined) == 2
        result = project(NoticeParseResponse(data=_checklist(combined), mode="rules"),
                         now=datetime.fromisoformat("2028-02-28T21:00:00+08:00"), source_text=source)
        assert sorted(item.time_hint for item in result.data.items) == sorted(due)
        assert all(subject in m.action_text for m in result.item_meta)


@pytest.mark.parametrize("header,hard", [
    ("通知日期2028年2月28日。", True),
    ("", False),
    ("通知日期2028年2月28日。通知日期2028年2月27日。", False),
])
def test_bound_cutoff_has_same_authority_at_verification(header, hard):
    from apps.deskpet.backend.notice_document_agent import DocumentCandidate, _relative_dates, _task_time

    source = header + WORK + "更正，截止改为后天 09:00。"
    block = DocumentCandidate("1", source, "other", "测试", source)
    local, = parse_notice_by_rules(source).items
    dates = _relative_dates([block], "2028-02-20T11:30:00+08:00")
    due, hint, _ = _task_time(local, [NoticeEvidence(source)], dates, deadline=local.deadline_hint)
    assert (due, hint) == (local.deadline_hint, local.time_hint)
    if hard:
        assert due.isoformat() == "2028-03-01T09:00:00+08:00"
    else:
        assert due is None and hint == "后天 09:00 之前"


@pytest.mark.parametrize("speaker,expected", [
    ("小陈说“我晚点整理”，这是她自己的备忘。", "等小陈传来图纸之后"),
    ("小陈和小李说“晚点再整理”。", "等她传来图纸之后"),
    ("", "等她传来图纸之后"),
])
def test_waiting_card_resolves_only_one_local_speaker(speaker, expected):
    result = preview(speaker + "你这边等她传来图纸之后，帮我核实右下角的日期。")
    task, = result.data.items
    assert task.time_hint == expected
    assert "等" not in task.text and "日期" in task.text


@pytest.mark.parametrize("received,period,expected", [
    ("2028-02-20", "三月十五日", "2028-03-15"),
    ("2028-12-31", "一月二号", "2029-01-02"),
    ("2028-02-20", "2月29日", "2028-02-29"),
    ("2028-02-20", "二月三十日", None),
    ("2028-05-20", "三月十五日", None),
])
def test_publication_schedule_is_not_the_pending_cutoff(received, period, expected):
    source = f"你如果想参展，就把照片交给策划组。展期定在{period}，交件截止待定。"
    result = project(NoticeParseResponse(data=parse_notice_by_rules(source), mode="rules"),
                     now=datetime.fromisoformat(received + "T20:00:00+08:00"), source_text=source)
    item, = result.data.items
    meta, = result.item_meta
    assert item.deadline_hint is None and item.needs_review
    assert "截止另行通知" in item.time_hint
    if expected:
        assert expected in item.time_hint and meta.time_parts[0].anchor_kind == "received"
        assert meta.time_parts[0].role == "activity" and meta.time_parts[0].precision == "day"
    else:
        assert period in item.time_hint and "time_unresolved" in meta.review_codes


def test_conditional_trigger_preserved_without_assigning_someone_else():
    text = "如果有人来取海报，请你核对票号，别让对方填地址。"
    item, = preview(text).data.items
    assert "核对票号" in item.text and "别让对方填地址" in item.text
    assert item.time_hint == "如果有人来取海报" and not item.deadline_hint
    assert not preview(text.replace("请你", "工作人员会")).data.items


def test_labelled_rounds_inherit_limit_and_exclude_other_owner():
    result = preview("东区的“开放参观”后天分两轮，第一轮 09:10，第二轮 13:45。你每轮都在入口数一次参观人数，别把工作人员算进去。出口归小花。")
    assert [i.time_hint for i in result.data.items] == ["2028-03-01 09:10", "2028-03-01 13:45"]
    assert all(all(k in m.action_text for k in ("开放参观", "入口", "参观人数", "工作人员"))
               and "小花" not in m.action_text for m in result.item_meta)


@pytest.mark.parametrize("message,keep,drop", [
    ("你明早只在信封背面写上编号，正面留白。", ["信封背面", "编号", "正面留白"], "明早"),
    ("语音转文字：明天早上你在手册最后一页盖个红色印张，哎，印章。别盖到附件上。", ["最后一页", "红色印章", "别盖到附件上"], "印张"),
])
def test_located_assignment_and_correction(message, keep, drop):
    result = preview(message)
    meta, = result.item_meta
    assert all(k in meta.action_text for k in keep) and drop not in meta.action_text
    assert result.data.items[0].time_hint == "2028-02-29 早上"


def test_conditional_sign_up_distinguishes_event_from_cutoff():
    result = preview("你如果要参加明天下午的展览，今晚 20:30 前在“报名处”里选好展位，方便老师分配。")
    item, = result.data.items
    assert "展位" in item.text and "报名处" in item.text and "如果" in item.text
    assert item.needs_review and item.deadline_hint is None
    assert item.time_hint == "2028-02-29 下午；2028-02-28 20:30 之前"
