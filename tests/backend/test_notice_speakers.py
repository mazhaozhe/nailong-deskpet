"""Exercise text, citations and recipients without a model or network."""
import pytest

from apps.deskpet.backend.notice_actions import NoticeEvidence, normalize_pasted_prose
from apps.deskpet.backend.notice_rules import parse_notice_by_rules


@pytest.mark.parametrize("negative", ["不要", "不必再", "不用", "别再", "请勿", "无需重新"])
def test_negative_at_end_of_pasted_line(negative):
    text = f"今天的发言顺序沿用上周的安排，旧活动方案已经废止，{negative}\r\n提交旧版活动方案。请把新版报告交给王老师，格式保持不变。"
    tasks = parse_notice_by_rules(text).items
    assert len(tasks) == 1 and "新版报告" in tasks[0].text
    assert not NoticeEvidence(normalize_pasted_prose(text)).supports("提交旧版活动方案")


def test_do_not_merge_a_new_speaker_or_a_list_into_prose():
    prefix = "请将寄件凭证发给宋老师。与此无关的安排可忽略，旧版本的表格只供参考"
    for start in ["孙老师：", "小苏：", "班长：", "一、", "2. "]:
        text = prefix + "\n" + start + "请将修改后的登记表单交给我，别把旧版本混进来。"
        assert normalize_pasted_prose(text) == text


def test_two_speakers_with_the_same_request_keep_their_own_recipient():
    source = "徐老师：请把申请表发给我。\n赵老师：请把申请表发给我。"
    assert not NoticeEvidence(source).speaker_for("请把申请表发给我")
    items = parse_notice_by_rules(source).items
    assert len(items) == 2
    assert "发给徐老师" in items[0].text and "发给赵老师" in items[1].text


def test_speaker_is_not_the_salutation():
    source = "赵老师：小倪，请把回执发给我。小倪：好的。"
    assert NoticeEvidence(source).speaker_for("请把回执发给我") == "赵老师"
    items = parse_notice_by_rules(source).items
    assert len(items) == 1 and "发给赵老师" in items[0].text
    assert not NoticeEvidence("小倪，请把回执发给我。").speaker_for("请把回执发给我")


@pytest.mark.parametrize("source", [
    "小唐：明天见。请把回执发给我。",
    "上次通知：请把回执发给我。",
    "示例：请把回执发给我。",
])
def test_unattributed_request_cannot_inherit_wrong_sender(source):
    assert not NoticeEvidence(source).speaker_for("请把回执发给我")


def test_short_line_negation():
    assert not parse_notice_by_rules("现在不必再\n提交照片。").items
    assert not parse_notice_by_rules("请勿\n提交照片。").items


def test_group_members_addressed_by_name():
    source = "【你是双双】\n林老师：双双，封面先发给我看一下。\n阿秋：双双，目录单独发我一份。"
    items = parse_notice_by_rules(source).items
    assert len(items) == 2
    assert "林老师" in items[0].text and "阿秋" in items[1].text
    assert NoticeEvidence(source).supports("封面先发给我看一下")


def test_named_intro_does_not_reassign_later_speaker():
    source = "小琪，我是夜班的阿苏。请把箱子交给我。\n何老师：请把钥匙交给我。"
    items = parse_notice_by_rules(source).items
    assert len(items) == 2
    assert "阿苏" in items[0].text and "何老师" in items[1].text


def test_original_salutation_cannot_replace_the_sender():
    from apps.deskpet.backend.notice_actions import resolve_recipient
    quote = "麻烦把签字单私发给我"
    assert resolve_recipient("小禾，" + quote, quote, "把签字单私发给小禾") == "把签字单私发给我"
    assert resolve_recipient("小禾，" + quote, quote, "把签字单私发给小红") == "把签字单私发给小红"
    assert resolve_recipient("小禾，" + quote, quote, "把发票私发给小禾") == "把发票私发给小禾"


def test_only_the_new_version_and_final_time_are_active():
    text = ("你那份初版讲义不要再交了，改用我发的定稿版。还是交给教务处，"
            "原定2027年2月7日13点前交，现在推迟到2027年2月8日下午三点前。")
    items = parse_notice_by_rules(text).items
    assert len(items) == 1
    assert all(x in items[0].text for x in ["定稿版", "讲义", "教务处"])
    assert "初版" not in items[0].text
    assert items[0].deadline_hint.isoformat() == "2027-02-08T15:00:00+08:00"
    assert not NoticeEvidence(text).supports("初版讲义")
    assert not parse_notice_by_rules("你手里那份旧版图纸别往外发了。").items


def test_conditional_action_and_followup_are_not_unconditional():
    text = "你签收时清点一下水壶吧。要是少了，再把缺的数量告诉店主，齐了就不用联系。"
    items = parse_notice_by_rules(text).items
    assert len(items) == 2
    assert "清点" in items[0].text and not items[0].needs_review
    assert all(x in items[1].text for x in ["水壶","少了","店主"]) and items[1].needs_review
    assert not parse_notice_by_rules("要是数量齐了，你就不用通知店主。").items


def test_conditional_date_is_not_a_deadline():
    text = "要是2027年5月11日还没停雨，你就给花箱盖上防水布，停雨了就别盖。"
    items = parse_notice_by_rules(text).items
    assert len(items) == 1 and "没停雨" in items[0].text and "防水布" in items[0].text
    assert not items[0].deadline_hint and items[0].needs_review


def test_implicit_pronoun_needs_matching_named_speaker_and_object():
    from apps.deskpet.backend.notice_actions import attribute_handoff
    evidence = "楠楠，封面先发给我看一下。"
    title = "把阿莲要的封面先发给她看一下"
    assert attribute_handoff(title, "阿莲", evidence) == "把封面先发给阿莲看一下"
    assert attribute_handoff(title, "阿良", evidence) == title
    assert attribute_handoff(title, "阿莲", "楠楠，账单先发给我看一下。") == title
    assert attribute_handoff(title, "阿莲", "请把她的封面先发给我看一下。") == title


def test_ignore_explicit_other_addressee_in_a_group():
    text = "【你是小刘】\n吴老师：小张，请把音轨发给我。\n吴老师：小刘，请把照片发给我。"
    items = parse_notice_by_rules(text).items
    assert len(items) == 1 and "照片" in items[0].text and "吴老师" in items[0].text
    evidence = NoticeEvidence(text)
    assert not evidence.supports("请把音轨发给我")
    assert not evidence.resolve_action("请把音轨发给我", "把音轨发给吴老师")
    assert evidence.supports("请把照片发给我")


def test_addressed_group_does_not_confuse_a_time_with_a_person():
    source = "【你是小刘】\n吴老师：今天，请把稿子发给我。"
    assert any("稿子" in row.text for row in parse_notice_by_rules(source).items)
