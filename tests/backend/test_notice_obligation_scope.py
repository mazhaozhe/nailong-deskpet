"""Public regressions for the obligation and its local qualifier."""
from datetime import date

import pytest

from apps.deskpet.backend.notice_actions import NoticeEvidence
from apps.deskpet.backend.notice_rules import parse_notice_by_rules


@pytest.mark.parametrize("message", [
    "报名入口还留着是因为海报没换，大家不用再登记，也不必在门口等。",
    "报名链接还挂着是因为页面没更新，大家不用再填，也不用到现场排队。",
    "报名页面仍然显示，大家无需提交，也不用再回复。",
    "木架上的工具箱不用带回车库，里面的零件别动。",
    "示例：木架上的工具箱也帮我带回车库，里面的零件别动。",
])
def test_no_obligation(message):
    assert not parse_notice_by_rules(message).items
    assert not NoticeEvidence(message).supports(message.rstrip("。"))


@pytest.mark.parametrize("obj,move,limit", [
    ("木架上的工具箱", "带回车库", "里面的零件别动"),
    ("车座下面那个小包", "拿回屋里", "里面的东西别动"),
    ("楼下的纸箱", "送到仓库", "里面的文件不要拆"),
])
def test_only_the_contents_are_restricted(obj, move, limit):
    quote = f"{obj}也帮我{move}，{limit}"
    source = f"对了，{quote}。"
    title = f"把{obj}帮我{move}，{limit}"
    evidence = NoticeEvidence(source)
    assert evidence.resolve_action(quote, title)
    assert not evidence.resolve_action(quote, title.replace(move, "送到别处"))
    item, = parse_notice_by_rules(source).items
    assert all(field in item.text for field in (obj, "帮我", move, limit))


def test_distinct_sibling_and_local_limit():
    source = "郊游分工改了。你把阳台上的毯子拿出来晒在露台上就好。还有，木架上的工具箱也帮我带回车库，里面的零件别动。"
    first, second = parse_notice_by_rules(source).items
    assert "毯子" in first.text and "露台" in first.text
    assert "工具箱" in second.text and "别动" in second.text


def test_morning_is_a_schedule_not_a_deadline():
    item, = parse_notice_by_rules("明早请把展板放到西厅。", reference_date=date(2026, 12, 31)).items
    assert item.time_hint == "2027-01-01 早上"
    assert item.deadline_hint is None


def test_positive_request_after_exemption():
    item, = parse_notice_by_rules("纸质版无需提交。请把电子版发给小林。").items
    assert "电子版" in item.text and "小林" in item.text


@pytest.mark.parametrize("prefix", ["他昨天说", "以前", "假如", "示例：", "小周说"])
def test_reported_request_does_not_become_a_personal_errand(prefix):
    assert not parse_notice_by_rules(prefix + "那本图册也帮我带回书房，里面的便签别动。").items


def test_fronted_person_is_not_the_object():
    assert not parse_notice_by_rules("小王也帮我带回大厅，里面的材料别动。").items


def test_exemption_does_not_erase_positive_imperative():
    item, = parse_notice_by_rules("请把文件带到前台，大家不用再登记，也不必排队。").items
    assert "带到前台" in item.text


def test_anchor_preserves_numeric_material_and_ambiguity():
    from apps.deskpet.backend.notice_bindings import SourceIndex

    text = "请上传Ａ-０７，数量 1.5 份。\n第二行：请上传Ａ-０７。"
    index = SourceIndex(text)
    hit, = index.locate("请上传A-07,数量1.5份")
    assert text[slice(*hit)] == "请上传Ａ-０７，数量 1.5 份"
    assert len(index.locate("请上传A-07")) == 2
    for changed in ["请上传A07", "数量15份", "数量1. 6份", "请上传A-07,数量1.5份第二行"]:
        assert not index.locate(changed)


@pytest.mark.parametrize("prefix", ["你", "帮我", "请", "别忘了", "请你"])
def test_scoped_direct_request_also_keeps_a_restriction(prefix):
    core = prefix + "把桌上的信封带回办公室"
    note = "里面的照片别动"
    source = core + "，" + note + "。"
    item, = parse_notice_by_rules(source).items
    assert "带回办公室" in item.text and note in item.text
    assert NoticeEvidence(source).resolve_action(core, "把桌上的信封带回办公室")
    assert not NoticeEvidence(source).resolve_action(core, "把桌上的信封带回卧室")


@pytest.mark.parametrize("src", [
    "报名链接还没关闭，大家不需要再登记，也不用到现场。",
    "登记入口还开着，大家都不必填了。",
    "报名表不用再填，也不用提交了。",
    "请别把画册带回来，里面的照片不用动。",
    "旧通知：你把桌上的信封带回办公室，里面的照片别动。",
    "她把文件交给你了，大家无需再回复。",
])
def test_background_does_not_license_a_new_action(src):
    assert not parse_notice_by_rules(src).items


def test_shared_relative_trigger_may_use_a_verified_alternate_event_name():
    source = ("明天上课前咱俩分头准备。我负责把教室的音响调好，你负责把讲义双面印十份，再把签到二维码投到教室大屏上。"
              "这两样都得在开课前弄好。")
    ev = NoticeEvidence(source)
    quote = "你负责把讲义双面印十份"
    assert ev.resolve_action(quote, "明天开课前，把讲义双面印十份")
    assert not ev.resolve_action(quote, "明天开课前，把讲义双面印五份")
    assert not ev.resolve_action(quote, "今天开课前，把讲义双面印十份")
    assert not ev.resolve_action(quote, "明天下课前，把讲义双面印十份")


def test_must_not_join_target_across_negated_condition_or_other_owner():
    for source in ("小周说你把书拿回来，里面的书签别动。", "要是方便，你把书拿回来，里面的书签别动。"):
        assert not NoticeEvidence(source).resolve_action("你把书拿回来", "把书拿回来")


def test_deadline_followed_by_collective_obligation():
    source = "如果明天下雨，就取消周末的活动；无论是否下雨，今晚 20:00 前都要发名单给组长。"
    item, = parse_notice_by_rules(source, reference_date=date(2026, 12, 11)).items
    assert "发名单给组长" in item.text
    assert item.deadline_hint.isoformat() == "2026-12-11T20:00:00+08:00"


@pytest.mark.parametrize("suffix", ["就好", "就行", "即可"])
def test_polite_ending_is_optional_but_destination_is_not(suffix):
    action = "把被子拿出来晒在露台上"
    source = "你" + action + suffix
    ev = NoticeEvidence(source + "。")
    assert ev.resolve_action(source, action)
    assert ev.resolve_action(source, action + suffix)
    assert not ev.resolve_action(source, "把被子拿出来晒在阳台上")


@pytest.mark.parametrize("condition,task,limit", [
    ("漆面完全干透", "揭掉两侧的遮盖纸", "旁边的贴纸先别动"),
    ("机器冷却", "取下右边的盖子", "背面的螺丝不要拧"),
])
def test_wait_for_event_retains_trigger_action_and_local_limit(condition, task, limit):
    core = f"等{condition}再请你{task}"
    source = f"{core}，{limit}。"
    ev = NoticeEvidence(source)
    assert ev.resolve_action(core, f"等{condition}，{task}（{limit}）")
    assert ev.resolve_action(core, f"等{condition}后再{task}")
    assert not ev.resolve_action(core, f"等{condition}，{task}（拆掉其他零件）")
    item, = parse_notice_by_rules(source).items
    assert item.time_hint == f"等{condition}" and not item.deadline_hint
    assert task in item.text and limit in item.text


def test_two_explicit_sittings_preserve_distinct_soft_times():
    message = "明天的《清晨》是循环放映。你在 09:10 和 15:20 各敲一次铜锣，小夏管场灯。"
    items = parse_notice_by_rules(message, reference_date=date(2026, 12, 31)).items
    assert [item.time_hint for item in items] == ["2027-01-01 09:10", "2027-01-01 15:20"]
    assert all(item.text == "敲一次铜锣" and not item.deadline_hint for item in items)
    for bad in ("小夏在", "不用在", "我在", "以前你在"):
        assert not parse_notice_by_rules(message.replace("你在", bad)).items


def test_sitting_citation_cannot_invent_context_clock_or_repetitions():
    source = "明天的《春分》是轮流演出。请你在 08:10 和 11:45 各拉一次幕布。"
    quote = "在 08:10 和 11:45 各拉一次幕布"
    ev = NoticeEvidence(source)
    title = "明天的《春分》轮流演出，在 11:45 拉一次幕布"
    assert ev.resolve_action(quote, title)
    for old, new in [("11:45", "11:46"), ("明天", "后天"), ("一次", "两次"),
                     ("春分", "立春"), ("轮流演出", "取消演出")]:
        assert not ev.resolve_action(quote, title.replace(old, new))


def test_single_verified_sitting_does_not_steal_another_sitting():
    from apps.deskpet.backend.notice_document_agent import DocumentCandidate, ReviewedCandidate, reconcile_tasks

    quote = "请你在 08:10 和 11:45 各拉一次幕布"
    block = DocumentCandidate("x", "拉一次幕布", "other", "第1页", quote)

    def at(t, identity=None):
        return ReviewedCandidate(block, (block,), None, False, False, time_hint=t, model_id=identity)

    first, last = "明天 08:10", "明天 11:45"
    merged, added = reconcile_tasks([at(last, "m0")], [at(first), at(last)], [block])
    assert added == 1
    assert {x.time_hint: x.model_id for x in merged} == {first: None, last: "m0"}
