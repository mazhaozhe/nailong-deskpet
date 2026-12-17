"""Source-level checks. No client or model response is substituted."""
import pytest

from apps.deskpet.backend.notice_actions import NoticeEvidence
from apps.deskpet.backend.notice_rules import parse_notice_by_rules


ACTION = "由你把A-07巡检表发给周老师"
OLD = "2026年12月17日16:30"
NEW = "2026年12月18日11:00"
NOTE = f"第一次通知：{ACTION}，截止{OLD}。更正：不改收件人，只改到{NEW}；A-08由小杜提交，不必代交。"


def tasks(text):
    return [(x.text, x.deadline_hint.strftime("%m-%d %H:%M") if x.deadline_hint else None)
            for x in parse_notice_by_rules(text).items]


def test_separate_current_time_and_action():
    assert tasks(NOTE) == [("把A-07巡检表发给周老师", "12-18 11:00")]
    source = NoticeEvidence(NOTE)
    resolved = source.resolve_action(ACTION, "把A-07巡检表发给周老师（收件人不变）")
    assert resolved
    assert list(source.time_contexts("只改到" + NEW, resolved))
    assert not list(source.time_contexts("截止" + OLD, resolved))


@pytest.mark.parametrize("wrong", ["把A-08巡检表发给周老师", "把A-07巡检表发给吴老师",
                                   "把A-07巡检表发给周老师和杜老师", "不用把A-07巡检表发给周老师"])
def test_changed_fields_cannot_piggyback_on_true_quote(wrong):
    assert not NoticeEvidence(NOTE).resolve_action(ACTION, wrong)


def test_multiple_revisions_preserve_id_and_verb():
    note = f"由你将S-093检测单寄给赵主任，截止{OLD}。\n期限改为{NEW}。最后更正：只改到2027年01月02日09:30。"
    assert tasks(note) == [("把S-093检测单寄给赵主任", "01-02 09:30")]


@pytest.mark.parametrize("tail", ["取消A-07巡检表，不必发送", "A-07巡检表已经发过了", "改由小郑负责，不用你发"])
def test_closed(tail):
    note = f"第一次通知：{ACTION}，截止{OLD}。更正：{tail}。"
    assert not tasks(note)
    assert not NoticeEvidence(note).resolve_action(ACTION, ACTION[2:])


@pytest.mark.parametrize("subject,channel", [("签到表", "上传到班群"), ("结项材料", "发给助教")])
def test_requirement_and_delivery_form_one_action(subject, channel):
    text = f"原定周三提交{subject}的要求取消。最新通知：{subject}要交，请在{NEW}前{channel}。"
    assert tasks(text) == [(f"把{subject}{channel}", "12-18 11:00")]
    evidence = NoticeEvidence(text)
    assert evidence.resolve_action(text.split("：")[1], f"把{subject}{channel}")


def test_channel_with_own_object_is_independent():
    assert len(tasks("申请单要交，请上传课程表到共享盘。")) == 2


def test_scoped_demonstration_and_real_request():
    example = "这是语音转写演示稿，下面整段只用来测试。\n“第一项，请在2027年7月1日8点前把两瓶墨水送到写字台；更正，是三瓶。”\n演示到此结束。"
    assert not tasks(example)
    assert tasks(example + "请交报名表。") == tasks("请交报名表。") != []


@pytest.mark.parametrize("text", ["小王要交", "明天要交", "申请单谁要交？", "上次的材料要交", "其他人的报告要交"])
def test_implicit_subject_must_be_an_actual_deliverable(text):
    assert not tasks(text)


def test_subject_alone_is_not_proof_of_action():
    assert not NoticeEvidence(NOTE).resolve_action("A-07巡检表", "把A-07巡检表发给周老师")


def test_details_of_one_delivery_are_preserved():
    note = "之前说取消的通知作废。现在恢复收件，请你在2027年5月2日20点前传一段试音片段。只走小程序里的「声匣」入口，群里别发。"
    expected = tasks(note)
    assert len(expected) == 1
    title, deadline = expected[0]
    assert all(word in title for word in ["一段试音片段", "声匣", "群里别发"])
    assert deadline == "05-02 20:00"
    assert NoticeEvidence(note).resolve_action(note[note.index("请你"):], title)


def test_placement_with_unrelated_orphan_time():
    assert tasks("请你把门牌贴到值班室。旧纸条上写着2027年4月2日17点。") == [("把门牌贴到值班室", None)]


GROUP = """给你的两张工单，原本都要在2028年2月28日16点前办完。
第402号 把旧桌子送到东门
第420号 把工具交给小林
402号往后挪两天，钟点不动。"""


def test_numbered_offsets_do_not_modify_another_row():
    result = tasks(GROUP)
    assert len(result) == 2
    assert "402" in result[0][0] and "旧桌子" in result[0][0] and result[0][1] == "03-01 16:00"
    assert "420" in result[1][0] and "工具" in result[1][0] and result[1][1] == "02-28 16:00"


def test_index_keys_must_agree_across_title_and_source():
    e = NoticeEvidence(GROUP)
    q = "第420号 把工具交给小林"
    assert e.resolve_action(q, "把工具交给小林（第420号工单）")
    assert not e.resolve_action(q, "把工具交给小林（第402号工单）")
    assert not e.resolve_action(q, "把工具交给小刘（第420号工单）")
    assert not list(e.time_contexts("402号往后挪两天，钟点不动", q))


@pytest.mark.parametrize("wrong", [
    GROUP.replace("402号往后", "408号往后"),
    GROUP.replace("420号", "402号"),
    GROUP.replace("两张", "三张"),
    "仅供参考的示例：" + GROUP,
    GROUP + "工单全部取消。",
])
def test_unresolved_lists_cannot_license_a_shift(wrong):
    assert not NoticeEvidence(wrong).layout
    assert not any(deadline == "03-01 16:00" for _, deadline in tasks(wrong))


BATCH = """派送单 101 是书签，110 是胶水。请你在2027年4月1日10点前把两单都送到东门。
更新，101 不送了。
剩下那单改成2027年3月31日下班前送到，下班时间是18点整。"""


def test_cancel_one_amend_the_survivor():
    items = tasks(BATCH)
    assert len(items) == 1
    title, deadline = items[0]
    assert all(word in title for word in ("110", "胶水", "送到东门"))
    assert "101" not in title and "书签" not in title
    assert deadline == "03-31 18:00"
    e = NoticeEvidence(BATCH)
    quote = "剩下那单改成2027年3月31日下班前送到"
    assert e.resolve_action(quote, "把110号那单胶水送到东门")
    assert not e.resolve_action(quote, "把101号那单书签送到东门")


@pytest.mark.parametrize("source", [
    BATCH.replace("101 不送", "110 不送").replace("110 是胶水", "101 是胶水"),
    BATCH.replace("101 不送", "111 不送"),
    BATCH.replace("下班时间是", "下课时间是"),
    BATCH.replace("两单", "三单"),
])
def test_no_borrowing_from_unresolved_batch(source):
    assert not NoticeEvidence(source).layout
    assert not any(deadline == "03-31 18:00" for _, deadline in tasks(source))


@pytest.mark.parametrize("title", [
    "把110 胶水那一单送到东门", "把派送单110（胶水）送到东门", "把110号那单胶水送到东门",
    "把胶水（110号）送到东门",
])
def test_fields_survive_order_spacing_and_parentheses(title):
    source = NoticeEvidence(BATCH)
    quote = "剩下那单改成2027年3月31日下班前送到"
    assert source.resolve_action(quote, title)


@pytest.mark.parametrize("title", [
    "把110 胶水送到西门", "把110 书签送到东门", "把1101 胶水送到东门",
    "把110 胶水和书签送到东门", "不要把110 胶水送到东门", "把110 胶水送到东门和西门",
])
def test_same_number_does_not_excuse_different_fields(title):
    assert not NoticeEvidence(BATCH).resolve_action("剩下那单改成2027年3月31日下班前送到", title)


def test_collective_action_is_valid_only_for_identified_survivor():
    e = NoticeEvidence(BATCH)
    assert e.resolve_action("把两单都送到东门", "把110胶水那单送到东门")
    assert not e.resolve_action("把两单都送到东门", "把101书签送到东门")
    assert not e.resolve_action("送到东门", "把110胶水那单送到东门")
    assert not e.resolve_action("把两单都送到东门", "把两单都送到东门")


def test_two_independently_verified_annotations():
    e = NoticeEvidence(NOTE)
    title = "把A-07巡检表发给周老师（收件人不变），截止"
    assert e.resolve_action(ACTION, title + NEW + "。")
    assert not e.resolve_action(ACTION, title + OLD + "。")
