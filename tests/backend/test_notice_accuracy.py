import pytest

from apps.deskpet.backend.notice_rules import parse_notice_by_rules


@pytest.mark.parametrize("notice,expected", [
    ("通知日期2026年12月10日。设备编号贴纸只是上次的照片。请在下周二下午五点前把签字版点检单放到研发楼前台。",
     [("签字版点检单放到研发楼前台", "2026-12-15T17:00:00+08:00", None, False)]),
    ("通知日期2026年12月10日。请在明天18:00前提交报名表。最新通知：取消提交报名表。请在下周一12:00前上传签字页。",
     [("上传签字页", "2026-12-14T12:00:00+08:00", None, False)]),
    ("通知日期2026年12月10日。如果馆方发布停馆公告，请在2026年12月11日19:00前通知各组改到线上。",
     [("如果馆方发布停馆公告，通知各组改到线上", None, "2026-12-11 19:00 之前", True)]),
    ("请在2026年12月14日17:00前上传验收表，并在2026年12月15日11:30前缴费。",
     [("上传验收表", "2026-12-14T17:00:00+08:00", None, False),
      ("缴费", "2026-12-15T11:30:00+08:00", None, False)]),
    ("维修人员已经确认预约。旧站点照片仅作参考。请勿发送身份证照片。办公室会更新收件人地址。", []),
    ("通知日期2026年12月10日。门卫明天下午四点来取。你先把门禁卡留在前台。",
     [("门禁卡留在前台", "2026-12-11T16:00:00+08:00", None, False)]),
    ("请在2026年12月14日12:00前把学生名单发给赵老师。请在2026年12月14日19:00前把学生名单发给王老师。",
     [("学生名单发给赵老师", "2026-12-14T12:00:00+08:00", None, False),
      ("学生名单发给王老师", "2026-12-14T19:00:00+08:00", None, False)]),
    ("请在2026-12-14 18:00+02:00前上传社团海报。",
     [("上传社团海报", "2026-12-14T18:00:00+02:00", None, False)]),
    ("通知日期2026年12月10日。原定下周一做设备演示，已经取消。改为下周三上午九点到B201签到。地铁口照片是去年的，看看就行。",
     [("到B201签到", None, "2026-12-16 09:00", False)]),
    ("请提交设备验收表。模板以附件为准。旧截图仅作参考。",
     [("提交设备验收表，模板以附件为准", None, None, False)]),
    ("通知日期2026年12月10日。请在明天12:00前上传报名表，下午三点去A楼301参加复核会。",
     [("上传报名表", "2026-12-11T12:00:00+08:00", None, False),
      ("去A楼301参加复核会", None, "2026-12-11 15:00", False)]),
    ("The sample form is for reference only. Please send the signed consent form to the coordinator. The fee was paid yesterday.",
     [("send the signed consent form to the coordinator", None, None, False)]),
    ("示例：请上传身份证照片。请提交签字页，不需要上传照片。旧模板仅供参考。",
     [("提交签字页，不需要上传照片", None, None, False)]),
    ("一、上传最终设计稿\n截止时间：2026-12-15 14:00\n二、带好纸质签到单\n活动安排：2026-12-16 上午",
     [("上传最终设计稿", "2026-12-15T14:00:00+08:00", None, False),
      ("带好纸质签到单", None, "2026-12-16 上午", False)]),
    ("请上传借用登记单。取消上传借用登记单。改为上传借用登记单，截止2026年12月15日20:00。",
     [("上传借用登记单", "2026-12-15T20:00:00+08:00", None, False)]),
    ("通知日期2026年12月10日。请在下周一晚上十二点半前交回接待手册。工作人员会清点其余物料。",
     [("交回接待手册", None, "2026-12-14 晚上十二点半 之前", True)]),
], ids=["lab-cutoff", "local-cancellation", "conditional", "independent-cutoffs", "context-only", "pickup",
        "different-recipients", "time-zone", "updated-meeting", "adjacent-template", "same-day-two-actions",
        "english-notice", "quoted-example", "time-labels", "cancel-and-reinstate", "ambiguous-midnight"])
def test_fresh_notice_accuracy(notice, expected):
    items = parse_notice_by_rules(notice).items
    assert len(items) == len(expected), [item.text for item in items]
    for item, (content, deadline, time_note, review) in zip(items, expected):
        assert content in item.text
        assert (item.deadline_hint.isoformat() if item.deadline_hint else None, item.time_hint, item.needs_review) == (
            deadline, time_note, review)


@pytest.mark.parametrize("notice,expected", [
    ("通知日期2026年12月10日。请在后天上午十点前提交维修申请，下午四点到物业办公室领取门禁卡。",
     [("提交维修申请", "2026-12-12T10:00:00+08:00", None), ("到物业办公室领取门禁卡", None, "2026-12-12 16:00")]),
    ("请在2026年12月18日17:00前上传队员保险证明，并且在2026年12月19日10:30前缴费。去年收款码已失效。",
     [("上传队员保险证明", "2026-12-18T17:00:00+08:00", None), ("缴费", "2026-12-19T10:30:00+08:00", None)]),
    ("请在2026年12月19日18:00前发送故障视频。最新通知：取消发送故障视频。请带好保修卡。",
     [("带好保修卡", None, None)]),
    ("JPG票据按新要求提交，在2026年12月20日下午五点前上传到报销平台。",
     [("JPG票据按新要求提交", "2026-12-20T17:00:00+08:00", None)]),
    ("说明：管理员已经收齐去年的纸质清单。示例仅供参考。请勿回复这条消息。", []),
], ids=["community-appointment", "team-documents", "cancelled-repair-video", "delivery-channel", "no-request"])
def test_accuracy_followup_samples(notice, expected):
    items = parse_notice_by_rules(notice).items
    assert len(items) == len(expected), [item.text for item in items]
    for item, (content, deadline, time_note) in zip(items, expected):
        assert content in item.text
        assert (item.deadline_hint.isoformat() if item.deadline_hint else None, item.time_hint) == (deadline, time_note)


def test_handoff_quantity_and_dropoff_form_one_action():
    notice = "签好字的纸质借用单交一份，在2027年1月3日（周日）之前留在活动室前台。边上的照片是旧场地。"
    [item] = parse_notice_by_rules(notice).items
    assert all(detail in item.text for detail in ("纸质借用单", "交一份", "活动室前台"))
    assert (item.deadline_hint, item.time_hint) == (None, "2027-01-03 之前")


def test_same_day_followup_retains_its_separate_cutoff():
    items = parse_notice_by_rules("通知日期2027年1月4日。请在明天下午2点前上传文件，然后下午4点前交表。").items
    assert [(item.text, item.deadline_hint.isoformat()) for item in items] == [
        ("上传文件", "2027-01-05T14:00:00+08:00"), ("交表", "2027-01-05T16:00:00+08:00")]


def test_scoped_cancellation_does_not_erase_other_occurrences():
    notice = ("通知日期2027年1月4日。请在周四18:00前提交实验报告。请在周五18:00前提交实验报告。"
              "取消提交实验报告，截止周四18:00的那份。")
    [item] = parse_notice_by_rules(notice).items
    assert item.deadline_hint.isoformat() == "2027-01-08T18:00:00+08:00"


def test_template_instruction_does_not_move_to_unrelated_form():
    notice = "借用登记单还是用上学期那张空白表。入职体检另有流程。请把入职申请表发给人事。"
    [item] = parse_notice_by_rules(notice).items
    assert "空白表" not in item.text and "入职申请表发给人事" in item.text
