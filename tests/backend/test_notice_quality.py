import pytest

from apps.deskpet.backend.notice_rules import parse_notice_by_rules


@pytest.mark.parametrize("text,expected,discarded", [
    ("群公告。大家辛苦了！旧地图仅供参考。请上传实验报告，格式为 PDF。",
     [("上传实验报告", None, None)], ("旧地图", "群公告")),
    ("请补齐姓名、学号和电话号码，并发到课程群。谢谢配合。",
     [("补齐姓名、学号和电话号码", None, None)], ("谢谢",)),
    ("原定在南门集合，现已取消。通知日期 2026 年 12 月 7 日。请在下周三之前买好车票。下周四去火车站乘车。",
     [("买好车票", None, "2026-12-16 之前"), ("火车站乘车", None, "2026-12-17")], ("南门", "通知日期")),
    ("消息日期2026年12月7日。明天傍晚六点我下课，一出教室就会把名单发给老师。你把紧急联系人补全，赶在我下课前私发给我。我的那页已经交了。",
     [("紧急联系人补全", "2026-12-08T18:00:00+08:00", None)], ("发给老师", "已经交了")),
    ("通知日期2026年12月7日。借用登记单仍用上学期的空白表。我这周五下午四点会从图书馆前台取走，你把签过字的纸质登记单先留在前台就行。",
     [("纸质登记单先留在图书馆前台", "2026-12-11T16:00:00+08:00", None)], ("我这周五",)),
    ("请在 2027年1月5日下午六点半前交回借用单。具体几点来领取还没通知。",
     [("交回借用单", "2027-01-05T18:30:00+08:00", None)], ("领取",)),
    ("旧照片看看就行。报名已结束，不用回复。辅导员会把地点更新到群公告。", [], ()),
], ids=["campus", "comma-list", "travel", "class-dismissal", "handoff", "chinese-clock", "no-action"])
def test_rule_checklist_from_mixed_daily_notices(text, expected, discarded):
    items = parse_notice_by_rules(text).items
    assert len(items) == len(expected), [item.text for item in items]
    for item, (action, deadline, hint) in zip(items, expected):
        assert action in item.text
        assert (item.deadline_hint.isoformat() if item.deadline_hint else None) == deadline
        assert item.time_hint == hint
    for word in discarded:
        assert all(word not in item.text for item in items)


@pytest.mark.parametrize("text,expected", [
    ("各组请在2027年1月8日15:30前上传工单，压缩包用组名命名。去年那份只供参考。",
     [("上传工单", "2027-01-08T15:30:00+08:00", None)]),
    ("我明天下午四点得去取体检报告。医生已经把结果录进系统了。",
     [("取体检报告", None, "明天 16:00")]),
    ("通知日期 2027年1月4日。老师说下周一之前补交实验报告，文件发到平台。其他小组已经交了。",
     [("补交实验报告", None, "2027-01-11 之前")]),
    ("不用再提交纸质版，只需提交电子版并发送给办公室。",
     [("提交电子版并发送给办公室", None, None)]),
    ("如果周末下雨，记得订室内场地。晴天照原计划。",
     [("如果周末下雨，记得订室内场地", None, None)]),
    ("通知日期2027年1月4日。医生周五下午三点来取。请在他来取前把回执放在前台。",
     [("把回执放在前台", "2027-01-08T15:00:00+08:00", None)]),
    ("麻烦发给我可编辑版。\n截止时间：2027-01-09 21:30\n谢谢。",
     [("发给我可编辑版", "2027-01-09T21:30:00+08:00", None)]),
    ("会议室已经订好了。Please bring the signed form. The slides are for reference only.",
     [("bring the signed form", None, None)]),
    ("请上传课件，最迟2027-02-03 20:30。",
     [("上传课件", "2027-02-03T20:30:00+08:00", None)]),
    ("通知日期2027年2月1日。原定去A区签到，已经取消，改为周三下午两点在B区签到。",
     [("在B区签到", None, "2027-02-03 14:00")]),
    ("老师只是展示了去年的封面，大家无需提交旧模板。请知悉。", []),
    ("下周二要去体检。医院那边什么时候出报告还没说。",
     [("去体检", None, "下周二")]),
    ("请在2027-02-01 18:00前交表，同时在2027-02-02 20:00前缴费。",
     [("交表", "2027-02-01T18:00:00+08:00", None), ("缴费", "2027-02-02T20:00:00+08:00", None)]),
    ("我下班后去买好礼物。广告说今天晚上八点开售，链接看看就行。",
     [("买好礼物", None, "下班后")]),
    ("请上传志愿者授权书。文件名按班级和姓名命名。模板已经放在群文件，参考旧照片即可。",
     [("文件名按班级和姓名命名", None, None)]),
    ("通知日期2027年1月4日。我明天下午六点下课。你在自己下课前回复座位号。",
     [("回复座位号", None, "下课前")]),
    ("如果暴雨预警升级，请在2027年1月8日19:00前通知各组取消。",
     [("如果暴雨预警升级", None, "2027-01-08 19:00 之前")]),
], ids=["team", "personal", "reported-request", "no-paper", "conditional", "collection", "deadline-line",
        "mixed-languages", "latest", "same-sentence-revision", "empty", "health", "two-cutoffs", "after-work",
        "adjacent-format", "different-owner", "conditional-cutoff"])
def test_second_round_daily_actions(text, expected):
    items = parse_notice_by_rules(text).items
    assert len(items) == len(expected), [item.text for item in items]
    for item, (action, deadline, hint) in zip(items, expected):
        assert action in item.text
        assert (item.deadline_hint.isoformat() if item.deadline_hint else None) == deadline
        assert item.time_hint == hint


@pytest.mark.parametrize("text,expected", [
    ("消息日期2026年12月7日。旧截图的交报告时间已经作废。新版说明把收件时间挪到了本周五晚上八点，报告还是交PDF，传到课程平台的实验报告入口。",
     [("PDF", "2026-12-11T20:00:00+08:00", None)]),
    ("2026年12月11日。PDF实验报告按新时间提交，在2026年12月11日（周五）晚上20:00前上传到课程平台。",
     [("PDF实验报告", "2026-12-11T20:00:00+08:00", None)]),
    ("消息日期2026年12月28日。管理员元旦前后调班，签好的纸质借用单在2027年1月3日之前放到活动室前台，交一份就够了。领物料的车改走旧馆那边。下周二去旧馆一楼领布展物料，具体几点管理员还没定。",
     [("纸质借用单", None, "2027-01-03 之前"), ("领布展物料", None, "2027-01-05")]),
    ("通知日期2026年12月14日。门卫这边仍收纸质通行单。签好的那张在12月18日之前留在教学楼值班台，交一份即可。",
     [("纸质通行单", None, "2026-12-18 之前")]),
    ("通知日期2026年12月7日。请在本周五19:30前把最终展示稿发给组长。周四晚上八点那条作废。稿件用PDF，旧封面是去年示例。音响那边要留两支无线麦，周六到二楼器材室领取，具体几点管理员还没通知。",
     [("PDF", "2026-12-11T19:30:00+08:00", None), ("领取两支无线麦", None, "2026-12-12")]),
    ("助教在2026年12月8日（周二）傍晚18:00下课后要交座位表，麻烦在他下课前到课程群回复自己的座位号。",
     [("回复自己的座位号", "2026-12-08T18:00:00+08:00", None)]),
], ids=["shifted-receipt", "subject-first", "materials", "implicit-paper", "pdf-details", "numeric-handoff"])
def test_replay_missed_actions_from_mixed_documents(text, expected):
    items = parse_notice_by_rules(text).items
    assert len(items) == len(expected), [item.text for item in items]
    for item, (action, deadline, hint) in zip(items, expected):
        assert action in item.text
        assert (item.deadline_hint.isoformat() if item.deadline_hint else None) == deadline
        assert item.time_hint == hint


@pytest.mark.parametrize("text,expected", [
    ("请提交 PDF 格式的报告，模板以附件为准。", ["模板以附件为准"]),
    ("请在 12 月 18 日前检查是否已经提交报告。", ["检查是否已经提交报告"]),
    ("记得上交签字版申请，不用提交原件。", ["不用提交原件"]),
    ("下周一要交毕业论文。去超市买牛奶和鸡蛋。", ["交毕业论文", "买牛奶和鸡蛋"]),
    ("下午 3 点去学校接儿子。请录制两分钟的视频。", ["接儿子", "录制两分钟的视频"]),
    ("签字记录已保存。请阅读附件说明。你要把身份证带到前台。", ["阅读附件说明", "带到前台"]),
    ("不用上传照片，记得提交身份证号码。", ["提交身份证号码"]),
    ("需于2027年1月19日前上交签字单。不要忘记填写联系方式。", ["上交签字单", "填写联系方式"]),
])
def test_short_everyday_requests_and_advisories(text, expected):
    items = parse_notice_by_rules(text).items
    assert len(items) == len(expected), [item.text for item in items]
    assert all(fragment in item.text for fragment, item in zip(expected, items))


@pytest.mark.parametrize("text,expected", [
    ("会议调整到2027年1月12日15:00，请各位准时参加。", [(None, "2027-01-12 15:00")]),
    ("通知日期2027年1月4日。请在明天18:00之前提交表A和表B，后天10:00前缴费。",
     [("2027-01-05T18:00:00+08:00", None), ("2027-01-06T10:00:00+08:00", None)]),
    ("请在2027-01-08晚上12:30前提交材料。", [(None, "2027-01-08 晚上12:30 之前")]),
    ("通知日期2027年1月4日。助教明天18:00来取。你先把报告留在前台。",
     [("2027-01-05T18:00:00+08:00", None)]),
])
def test_time_targets_and_ambiguities(text, expected):
    items = parse_notice_by_rules(text).items
    assert [(i.deadline_hint.isoformat() if i.deadline_hint else None, i.time_hint) for i in items] == expected


@pytest.mark.parametrize("last_character", ["玩", "现"])
def test_committed_visit_is_separate_from_transport(last_character):
    notice = ("通知日期2026年12月7日。"
              f"我和小明约定了下周五去东星湖公园{last_character}，但\n是距离有点远，"
              "因此我们应该在下周三之前\n买好车票，然后在下周四去车站乘车。"
              "听说他们约定了下周六去市博物馆。我们原先约好下周六去野生动物园，已经取消。")
    items = parse_notice_by_rules(notice).items
    assert [(item.text, item.deadline_hint, item.time_hint) for item in items] == [
        ("去东星湖公园", None, "2026-12-18"),
        ("买好车票", None, "2026-12-16 之前"),
        ("去车站乘车", None, "2026-12-17"),
    ]
