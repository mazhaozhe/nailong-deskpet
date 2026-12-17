"""Connected obligations in independently worded synthetic source notices."""
from datetime import datetime

import pytest

from apps.deskpet.backend.notice_actions import NoticeEvidence
from apps.deskpet.backend.notice_rules import parse_notice_by_rules
from apps.deskpet.backend.notice_projection import project
from apps.deskpet.backend.schemas import NoticeParseResponse


def preview(text):
    result = NoticeParseResponse(data=parse_notice_by_rules(text), mode="rules")
    return project(result, source_text=text, now=datetime.fromisoformat("2028-02-28T17:00:00+08:00"))


@pytest.mark.parametrize("obj,verb,limit", [
    ("海报角落的水印", "擦掉", "别动旁边的小字"),
    ("录音开头的杂音", "删除", "不要动后面的掌声"),
])
def test_affirmative_request_keeps_neighboring_constraint(obj, verb, limit):
    core = f"{obj}，请你{verb}"
    text = core + "。" + limit + "。"
    m, = preview(text).item_meta
    assert obj in m.action_text and verb in m.action_text and limit in m.action_text
    ev = NoticeEvidence(text)
    assert ev.resolve_action(core, verb + obj)
    assert not ev.resolve_action(core, verb + "其他东西")
    assert not ev.resolve_action(limit, "删除其他东西")
    assert not preview(text.replace("请你", "请你不要")).item_meta
    assert not preview("示例：" + text).item_meta


@pytest.mark.parametrize("site,thing,recipient", [
    ("北馆", "蓝色椅子", "会务组"), ("二楼", "大纸箱", "仓管员"),
])
def test_count_and_report_share_one_result_not_two_todos(site, thing, recipient):
    text = f"今天下午你到{site}数一下{thing}还剩几个。明天上午前把这个数报给{recipient}，用于安排运输。"
    result = preview(text)
    m, = result.item_meta
    assert all(part in m.action_text for part in (site, thing, recipient, "安排运输"))
    assert result.data.items[0].time_hint == "2028-02-28 下午；2028-02-29 上午 之前"
    assert not result.data.items[0].deadline_hint
    assert not NoticeEvidence(text).resolve_action(f"明天上午前把这个数报给{recipient}", "把剩余数量报给别人")


def test_independent_report_must_not_be_folded_into_the_count():
    result = preview("今天下午你到北馆数一下蓝色椅子还剩几个。明天上午请把账单发给会务组。")
    assert len(result.item_meta) == 2


def test_reported_speech_is_not_a_fronted_object():
    items = preview("朋友说他很忙，请你转告小郭。别动文件。").item_meta
    assert not any("转告小郭朋友说" in m.action_text for m in items)


@pytest.mark.parametrize("origin,thing,event,action", [
    ("南棚", "花苗", "出圃", "挂上标签做品种标记"),
    ("甲组", "试卷", "印好", "贴上编号方便分发"),
])
def test_trigger_inherits_only_the_matching_subject(origin, thing, event, action):
    text = f"{origin}的{thing}明早{event}，北边要等到后天。{origin}这批一{event}，你就给它{action}。"
    result = preview(text)
    m, = result.item_meta
    assert origin in m.action_text and thing in m.action_text and action in m.action_text
    item, = result.data.items
    assert "2028-02-29 早上" in item.time_hint and event in item.time_hint
    assert not item.deadline_hint
    for invalid in (text.replace("你就给", "我就给"), text.replace("这批一", "那边这批一")):
        assert not any(origin + "的" + thing in i.action_text for i in preview(invalid).item_meta)


@pytest.mark.parametrize("part,mark,recipient", [
    ("扉页", "插图", "编辑小何"), ("展板", "编号", "负责人小秋"),
])
def test_change_only_named_fields_across_three_revisions(part, mark, recipient):
    source = (f"通知日期2027年12月31日。你把{part}的{mark}向上移 3 厘米，今晚八点前给设计组发改好的{part}。"
              f"更正，向下移，距离不变。最晚改成明天下午三点。文件改发给{recipient}。")
    data = preview(source)
    item, = data.data.items
    m, = data.item_meta
    assert all(p in m.action_text for p in (part, mark, "向下移", "3 厘米", recipient))
    assert not any(p in m.action_text for p in ("向上", "设计组", "今晚", "明天"))
    assert item.deadline_hint.isoformat() == "2028-01-01T15:00:00+08:00"
    ev = NoticeEvidence(source)
    quote = f"文件改发给{recipient}"
    assert ev.resolve_action(quote, f"把改好的{part}发给{recipient}")
    assert not ev.resolve_action(quote, f"把改好的{part}发给设计组")
    assert not ev.resolve_action(quote, f"把改好的{part}发给{recipient}和小周")


def test_unrelated_amount_or_destination_does_not_attach_to_a_different_object():
    text = "你把海报的图标向左移 3 厘米，今晚八点前给设计组发改好的传单。更正，向右移，距离不变。"
    assert not any("向右移" in m.action_text and "传单" in m.action_text for m in preview(text).item_meta)


@pytest.mark.parametrize("subject,recipient,event", [
    ("合唱片段", "录音员", "放映"), ("故事录音", "主持人", "播出"),
])
def test_consent_proof_has_its_own_deadline_not_the_activity_time(subject, recipient, event):
    text = (f"要是你愿意把自己的{subject}公开，就在今天 19:20 前把确认码念给{recipient}听，供她核对。"
            f"{event}是后天晚上。")
    r = preview("通知日期2028年2月28日。" + text)
    m, = r.item_meta
    assert all(w in m.action_text for w in ("愿意", subject, recipient, "确认码", "核对"))
    assert all(w not in m.action_text for w in ("19:20", "今天", "后天"))
    assert r.data.items[0].deadline_hint.isoformat() == "2028-02-28T19:20:00+08:00"
    assert r.data.items[0].time_hint == "2028-03-01 晚上 " + event
    assert not preview(text).data.items[0].deadline_hint
    assert "2028-02-28 19:20 之前" in preview(text).data.items[0].time_hint
