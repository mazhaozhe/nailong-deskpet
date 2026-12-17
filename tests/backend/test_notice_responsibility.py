"""Source order, recipient and deadline must be resolved independently."""
from datetime import date

import pytest

from apps.deskpet.backend.notice_actions import NoticeEvidence
from apps.deskpet.backend.notice_rules import parse_notice_by_rules


def items(source):
    return parse_notice_by_rules(source, reference_date=date(2026, 12, 18)).items


@pytest.mark.parametrize("source,expected", [
    ("你把样衣寄给裁缝，我把卷尺寄给仓库，别装反了。", "把样衣寄给裁缝"),
    ("我把卷尺寄给仓库，你把样衣寄给裁缝。", "把样衣寄给裁缝"),
    ("请你提交支出表，我负责提交预算表。", "提交支出表"),
    ("她负责归还电脑，你负责归还键盘，我负责归还鼠标。", "归还键盘"),
    ("你要上传正面，他会上传反面。", "上传正面"),
    ("我来上传反面，你也要提交申请表。", "提交申请表"),
    ("你要把图纸交给我，我再把合同交给财务。", "把图纸交给我"),
])
def test_distinct_owners(source, expected):
    row, = items(source)
    assert row.text == expected
    assert expected in row.action_evidence


def test_other_owners_cannot_supply_a_model_citation():
    source = "你把稿件寄给作者，我把样书寄给编辑"
    evidence = NoticeEvidence(source)
    assert evidence.resolve_action("你把稿件寄给作者", "把稿件寄给作者")
    assert not evidence.resolve_action("我把样书寄给编辑", "把样书寄给编辑")
    assert not evidence.resolve_action(source, "把样书寄给编辑")
    assert not evidence.resolve_action("你把稿件寄给作者", "把稿件寄给编辑")


@pytest.mark.parametrize("edit", [
    "刚通知，提交清单取消", "最新通知：取消提交清单", "更正，取消提交清单", "刚收到通知，提交清单作废",
])
def test_withdrawal_is_an_event_for_one_action_only(edit):
    tasks = items(f"你要提交清单。你也要提交清单附件。{edit}。")
    assert [r.text for r in tasks] == ["提交清单附件"]


def test_later_explicit_request_can_reopen_just_one_task():
    tasks = items("请提交清单。请提交回执。刚通知，提交清单取消。请提交清单。")
    assert [r.text.removeprefix("请") for r in tasks] == ["提交回执", "提交清单"]


@pytest.mark.parametrize("source", [
    "后勤组要求你上传凭条。两个群分别说今天六点截止和明天八点截止，都别当准。",
    "请提交付款单。一个版本写12月21日18:00截止，另一个版本写12月22日09:00，时间还没定。",
    "请在12月21日18:00前提交凭条。两条消息说周五九点和周六十点截止，都不作准。",
    "值班室要求你提交钥匙清单。最后时间另行通知。",
])
def test_disputed_schedule_is_not_a_disputed_obligation(source):
    row, = items(source)
    assert row.needs_review and "待确认" in row.time_hint
    assert row.deadline_hint is None and row.text.startswith(("提交", "上传"))


@pytest.mark.parametrize("source", [
    "组长要求你不要上传这份凭条。", "示例：管理员要求你提交清单。", "如果你把纸条交给前台，我就去拿包。",
    "他要求她提交清单。", "他们说需要等你提交清单才能开始。", "你要提交报告吗？",
    "我把表发给你，你不用再发给我。", "之前的通知取消了，没人要求你上传凭条。",
])
def test_mere_mention_or_prohibition_does_not_create_a_task(source):
    assert not items(source)


@pytest.mark.parametrize("source", [
    "没有人要求你提交工牌。", "没人要求你上交钥匙。", "不是要求你上传照片。",
    "如果要求你提交合同。", "她并未要求你交回原件。", "去年要求你提交照片。",
])
def test_reported_instructions_require_positive_authority(source):
    assert not items(source)


@pytest.mark.parametrize("source,word", [
    ("你去领取展牌，我去取快递。", "领取展牌"),
    ("你整理会议记录，我来准备发言稿。", "整理会议记录"),
    ("请你下载合同，我负责付款。", "下载合同"),
    ("你核对申请表，我负责上传扫描件。", "核对申请表"),
    ("请你把车票寄给同事，别寄到家里，我把报销单交给会计。", "别寄到家里"),
])
def test_scope_uses_the_full_action_vocabulary_and_keeps_local_limits(source, word):
    task, = items(source)
    assert word in task.text and "我" not in task.text


def test_correction_and_restoration_use_identical_identity_in_all_blocks():
    from apps.deskpet.backend.notice_document_agent import DocumentCandidate, _last_explicit_cancellations
    blocks = [DocumentCandidate(str(i), text, "other", str(i), text)
              for i, text in enumerate(("请提交合同", "请交回工牌", "更新，提交合同取消", "你也要提交合同"))]
    assert _last_explicit_cancellations(blocks[:-1]) == {"提交合同"}
    assert not _last_explicit_cancellations(blocks)


_LIST = "明早请把工具包放进左柜。\n请在 2027-01-05 12:00 前把照片发给小何。"


@pytest.mark.parametrize("extra", ["请提交清单。", "取消提交清单。", "以下是补充说明。"])
def test_neighbouring_prose_does_not_change_the_previous_rows(extra):
    plain = items(_LIST)
    assert len(plain) == 2
    mixed = items(_LIST + "\n" + extra)
    assert [(i.text, i.time_hint, i.deadline_hint) for i in mixed[:2]] == [
        (i.text, i.time_hint, i.deadline_hint) for i in plain]


def test_amended_transfer_replaces_only_its_own_cutoff():
    first, second = items(_LIST + "\n更正，改为2027年1月8日16:00。")
    assert not first.deadline_hint and "2026-12-19 早上" in first.time_hint
    assert second.deadline_hint.isoformat().startswith("2027-01-08T16:00")
    assert "小何" in second.text


def test_a_wrapped_deadline_can_be_revoked_without_deleting_the_action():
    first, second = items(_LIST + "\n最终时间待定。")
    assert not second.deadline_hint and second.needs_review
    assert "待确认" in second.time_hint


def test_a_revoked_transfer_does_not_come_back_as_a_rule_supplement():
    remaining, = items(_LIST + "\n更正，取消把工具包放进左柜。")
    assert remaining.text == "把照片发给小何"


def test_multi_line_transfers_do_not_borrow_deadlines_in_either_direction():
    rows = items("请提交清单。\n" + _LIST + "\n明早请把胶带放进右柜。")
    assert len(rows) == 4
    assert not rows[0].time_hint
    assert not rows[3].deadline_hint and rows[3].time_hint == rows[1].time_hint


@pytest.mark.parametrize("text,required", [
    ("你帮我把门后的‘正在录音’小牌翻到背面。别动门把手。", ["正在录音", "翻到背面"]),
    ("你负责把盖了公章那份投给采购部。我负责没盖章的。采购部只收扫描件，不要传原件。", ["公章", "采购部", "只收扫描件", "不要传原件"]),
    ("麻烦把遮阳帘卷到一半，别挡住窗户。", ["遮阳帘", "卷到一半", "别挡住"]),
    ("明天早上，请把旧文件拷到移动硬盘。", ["旧文件", "拷到移动硬盘"]),
    ("请把右门的透明贴揭下来，留在门框旁。", ["透明贴", "揭下来", "留在门框旁"]),
])
def test_dative_and_disposal_frames_do_not_require_a_familiar_verb(text, required):
    task, = items(text)
    assert all(part in task.text for part in required)
    assert "我负责" not in task.text
    if text.startswith("明天"):
        assert task.time_hint == "2026-12-19 早上"


@pytest.mark.parametrize("text", [
    "你把门牌翻了个面，真有意思。", "我问的是你把门牌翻哪去了。", "示例：请把遮阳帘卷到一半。",
    "你帮我把门牌翻到背面了吗？", "你不用把门牌翻到背面。", "你负责把信封投给小张的事已经取消了。",
    "把蓝色纸条翻到背面是他的习惯。", "上次你把遮阳帘卷到一半。", "请把标签贴上去。取消把标签贴上去。",
])
def test_description_question_example_or_retraction_is_not_a_request(text):
    assert not items(text)


@pytest.mark.parametrize("text,trigger,action", [
    ("只有连续三次都低于刻度，才把读数抄到表格里。", "连续三次都低于刻度", "抄到表格"),
    ("等师傅检查完设备，把标牌翻到绿色那面。", "师傅检查完设备", "翻到绿色"),
    ("若那个页面明确提示提交失败，再到窗口找老师补打回执。", "页面明确提示提交失败", "补打回执"),
])
def test_trigger_is_shown_in_a_separate_slot_and_never_becomes_an_alarm(text, trigger, action):
    row, = items(text)
    assert action in row.text and trigger in (row.time_hint or "")
    assert row.deadline_hint is None


def test_detached_period_is_only_for_its_own_request():
    row, other = items("明天上午，请把账单上传到网盘。另请把回执发给小林。")
    assert row.time_hint == "2026-12-19 上午"
    assert not other.time_hint


def test_nonadjacent_changes_have_an_exact_object_and_destination():
    text = """明早请把 AB-12 号水样放进冷藏柜。
请在 2027-01-03 14:00 前把 AB12 号水样发给南站。
请在 2027-01-03 14:00 前把 AB-124 号试纸发给北站。
明早请把最后一包手套放进左柜。
更正，AB-12 号水样不用放进冷藏柜了，这件事取消。
AB12 号水样的截止改为 2027-01-05 17:40，收件人不变。
AB-124 号试纸不用再发给北站，已撤回。
最后一包手套改在 2027-01-04 下午放到左柜。"""
    a, b = items(text)
    assert a.text == "把 AB12 号水样发给南站"
    assert a.deadline_hint.isoformat().startswith("2027-01-05T17:40")
    assert "手套" in b.text and b.time_hint == "2027-01-04 下午" and not b.deadline_hint
    ev = NoticeEvidence(text)
    assert not ev.resolve_action("把 AB-12 号水样放进冷藏柜", "把 AB-12 号水样放进冷藏柜")


def test_named_updates_cannot_choose_between_two_different_routes():
    text = """明早请把红箱放进左柜。
明早请把红箱放进右柜。
红箱不用放进右柜了，这项取消。"""
    left, = items(text)
    assert left.text.endswith("左柜")
    assert len(items(text.split("红箱不用")[0] + "蓝箱不用放进左柜了，这项取消。")) == 2




