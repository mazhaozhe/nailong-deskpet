"""Source contract tests for the final admission gate, independent of model output."""
from apps.deskpet.backend.notice_actions import NoticeEvidence
from apps.deskpet.backend.notice_document_agent import _ground_action, _task_time
from apps.deskpet.backend.models import ChecklistItem
import pytest


def check(source, quote, proposed):
    item = ChecklistItem(text=proposed, category="other", action_evidence=quote)
    return _ground_action(item, [NoticeEvidence(source)])


@pytest.mark.parametrize("src,quote,title", [
    ("今天把折叠垫分开裹好，别压坏拉链。", "把折叠垫分开裹好，别压坏拉链", "把折叠垫分开裹好，别压坏拉链"),
    ("今天要出发了，今晚十点前把定稿传到财务页，别放群里。", "把定稿传到财务页，别放群里", "把定稿传到财务页，不要放群里"),
    ("记得单独联系  给我私发一下寄件编号 382 不用发图", "给我私发一下寄件编号382", "私发寄件编号382，不发图"),
    ("周六早上去市民中心，看到蓝灯再把存根交给前台。", "周六早上去市民中心", "去市民中心"),
    ("你这边要在家接应安装人员，前台只负责开外门。", "你这边要在家接应安装人员", "在家接应安装人员"),
    ("明早把两盒饼干放进茶水柜。白袋不放。", "明早把两盒饼干放进茶水柜。白袋不放。", "明早把两盒饼干放进茶水柜，白袋不放。"),
    ("等客服把快递照片发来，你先量一下书架宽度，把宽度发给我。", "你先量一下书架宽度，把宽度发给我", "等客服把快递照片发来，量一下书架宽度，把宽度发给我"),
])
def test_unique_cited_user_request_needs_no_rule_duplicate(src, quote, title):
    kept = check(src, quote, title)
    assert kept and kept.text == title


@pytest.mark.parametrize("src,quote,title", [
    ("这是反例，今晚把桌布装好。","今晚把桌布装好","把桌布装好"),
    ("明天把桌布装好是去年那条通知。","明天把桌布装好","把桌布装好"),
    ("明早把两瓶消毒液装好，别用玻璃瓶。","把两瓶消毒液装好","把三瓶消毒液装好"),
    ("明早把样品送到南门。","把样品送到南门","把样品送到北门"),
    ("我今晚把两份证件寄给前台。","把两份证件寄给前台","把两份证件寄给前台"),
    ("明晚不用把样品送到大厅。","把样品送到大厅","把样品送到大厅"),
    ("今晚把样品送到大厅。稍后通知，样品交接取消。","把样品送到大厅","把样品送到大厅"),
    ("把样品装进纸袋。把样品装进纸袋。","把样品装进纸袋","把样品装进纸袋"),
    ("要是天晴，就把纸箱搬到外面。","把纸箱搬到外面","把纸箱搬到外面"),
    ("给我私发一下寄件编号 382，我刚才误报了 328。","给我私发一下寄件编号 382","私发寄件编号328"),
    ("今晚把画稿提交到画室，管理员在群里确认。","把画稿提交到画室","把画稿提交到画室，再发到群里"),
])
def test_conflicting_or_unowned_proposal_is_never_a_verified_request(src, quote, title):
    assert not check(src, quote, title)


def test_externally_owned_time_cannot_leak_to_a_dependent_task():
    source = "明早八点是经理审批的时间。等审批消息到了再把通过的那份转给我。"
    item = ChecklistItem(text="等审批消息到了再把通过的那份转给我", category="other",
                         action_evidence="等审批消息到了再把通过的那份转给我",
                         time_hint="明早八点经理审批后转发", time_evidence="明早八点是经理审批的时间")
    due, hint, _ = _task_time(item, [NoticeEvidence(source)], {}, deadline=None)
    assert due is None and hint == "等审批消息到了"


@pytest.mark.parametrize("spoken,time", [
    ("今晚十一点五十之前", "23:50"), ("明天上午九点零五分前", "09:05"),
    ("后天下午三点二十五前", "15:25"), ("明天八点十分前", "08:10"),
])
def test_minutes_survive_extraction_and_projection(spoken, time):
    from datetime import date
    from apps.deskpet.backend import notice_rules
    exact, loose = notice_rules._timing(spoken + "寄出包裹", date(2027, 12, 31))
    assert exact is not None and exact.strftime("%H:%M") == time and loose is None
    alarm, hint = notice_rules._timing(spoken + "寄出包裹", None)
    assert alarm is None and time in hint


@pytest.mark.parametrize("spoken", ["今晚十二点", "明天三点六十", "今晚八点三十左右", "明天八点镇集合"])
def test_ambiguous_clock_is_not_an_alarm(spoken):
    from datetime import date
    from apps.deskpet.backend import notice_rules
    assert notice_rules._timing(spoken + "前寄出包裹", date(2027, 12, 31))[0] is None


def test_uncertain_model_schedule_does_not_destroy_a_located_action():
    src = "今晚九点二十分之前把申请表传到物业端，别放群里。"
    row = check(src, "把申请表传到物业端，别放群里", "把申请表传到物业端，别放群里")
    assert row
    row.time_evidence = "今晚九点二十分之前"
    row.time_hint = "晚上"
    due, hint, _ = _task_time(row, [NoticeEvidence(src)], {}, deadline=None)
    assert due is None and "21:20" in hint


@pytest.mark.parametrize("title", [
    "私发给我登记尾码815，只发三位码，别附截图",
    "给发信人私发登记尾码815，不附截图，只要三位码",
    "私发登记尾码815给发信人，只要三位码",
])
def test_private_handoff_preserves_a_reordered_first_person(title):
    source = "给我私发一下登记尾码815，别附截图，我只要三位码。"
    quote = "给我私发一下登记尾码815"
    assert check(source, quote, title)
    assert not check(source, quote, title.replace("815", "518"))
    assert not check(source, quote, "私发登记尾码815给小姚")
    assert not check(source, quote, "私发登记尾码815，附截图")
    assert not check(source, quote, "私发登记尾码815，只发三位码，别附截图，再发给小李")

