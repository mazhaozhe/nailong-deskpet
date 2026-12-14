"""Keep the actor, condition and final destination tied to each delivery."""
import pytest

from apps.deskpet.backend.notice_actions import NoticeEvidence
from apps.deskpet.backend.notice_rules import parse_notice_by_rules


def tasks(text):
    return parse_notice_by_rules(text).items


@pytest.mark.parametrize("name,expected", [("小月", 1), ("星雨", 0)])
@pytest.mark.parametrize("day", ["2027年2月8日10点前", "明天中午", "今晚"])
def test_date_never_detaches_from_addressee(name, expected, day):
    source = f"【你是小月】\n小云：{name}，{day}请检查一下门锁。\n星雨：好的。"
    assert len(tasks(source)) == expected
    if not expected:
        assert not NoticeEvidence(source).resolve_action("请检查一下门锁", "检查一下门锁")


def test_two_deliveries_with_a_negative_reminder():
    source = "打包好了，麻烦你把三箱果汁送给小鹿，再把五盒饼干送给小雪，别都搁在小鹿那儿。"
    a, b = tasks(source)
    assert "三箱果汁送给小鹿" in a.text and "小雪" not in a.text
    assert "五盒饼干送给小雪" in b.text and "小鹿" not in b.text


def test_inspection_and_conditional_report():
    source = "你先逐个检查库房的纸箱有没有破损。发现破损的话，把对应的箱号报给值班组。"
    a, b = tasks(source)
    assert "逐个检查" in a.text and "报给" not in a.text
    assert "发现破损的话" in b.text and "箱号报给值班组" in b.text
    assert b.needs_review and b.deadline_hint is None


@pytest.mark.parametrize("text", [
    "发现破损的话，不用把照片发给客服。",
    "发现漏水的话，管理员会把照片发给维修组。",
    "昨天把两张照片送给小花了。",
    "不用把三箱果汁送给小鹿，再把五盒饼干送给小雪的方案也取消了。",
])
def test_negative_or_third_party(text):
    assert not tasks(text)


PLAN = "关于志愿者名册、收条和领用表的交接，原定都在2027年6月8日15:30前交给办公室。"


def test_independent_revisions_use_only_the_last_change_per_field():
    source = (PLAN + "现在收条改交后勤处，时间不变；名册仍交办公室，但截止改到2027年6月9日10点。"
              "领用表改交财务室，截止改为2027年6月11日17点；收条改交财务室。")
    results = tasks(source)
    assert len(results) == 3
    for obj, dest, stamp in [("志愿者名册", "办公室", "06-09 10:00"),
                             ("领用表", "财务室", "06-11 17:00"), ("收条", "财务室", "06-08 15:30")]:
        [card] = [x for x in results if obj in x.text]
        assert dest in card.text and card.deadline_hint.strftime("%m-%d %H:%M") == stamp


def test_reassigned_item_needs_its_own_source_and_destination():
    source = PLAN + "收条改交后勤处，时间照旧；名册仍交办公室；领用表不用交了。"
    evidence = NoticeEvidence(source)
    assert len(tasks(source)) == 2
    assert evidence.resolve_action("收条改交后勤处", "把收条交到后勤处")
    assert not evidence.resolve_action("收条改交后勤处", "把收条交给办公室")
    assert not evidence.resolve_action("名册仍交办公室", "把收条交给后勤处")
    assert not evidence.resolve_action("领用表不用交了", "把领用表交给办公室")


def test_ambiguous_alias_does_not_reassign_two_objects():
    source = "关于访客名册和员工名册的交接，原定都在2027年6月8日15点前交给前台。名册改交门卫，时间不变。"
    assert not any("门卫" in card.text for card in tasks(source))


@pytest.mark.parametrize("tail,expected", [
    ("", ["夏季报价单发给小秦"]),
    ("两份都发，春季改发给小温。", ["春季报价单发给小温", "夏季报价单发给小秦"]),
    ("撤销之前的决定，两份都发，春季改发给小温。春季那份不用发了。", ["夏季报价单发给小秦"]),
    ("春季那份恢复发送，春季改发给小温。", ["春季报价单发给小温", "夏季报价单发给小秦"]),
])
def test_reactivation_is_scoped_to_named_variants(tail, expected):
    source = "两份报价单原来请你都发给小秦。春季那份不用发了，夏季那份照发。" + tail
    assert sorted(x.text.removeprefix("把") for x in tasks(source)) == sorted(expected)


def test_no_reactivation_from_discussion_alone():
    source = "两份报价单原来请你都发给小秦。春季那份不用发了，夏季那份照发。有人提议两份都发，没通过。"
    assert not any("春季" in x.text for x in tasks(source))


@pytest.mark.parametrize("subject,code,attribute", [
    ("露营车", "车号", "漏油"), ("冷藏箱", "箱号", "破损"), ("扫描仪", "编号", "故障"),
])
def test_conditional_report_names_the_inspected_object(subject, code, attribute):
    source = f"请逐个检查库房的{subject}有没有{attribute}。发现{attribute}的话，把对应的{code}报给值班组。"
    first, second = tasks(source)
    assert subject in first.text
    assert all(k in second.text for k in [subject, code, attribute, "值班组"])
    assert second.needs_review


@pytest.mark.parametrize("other", ["车号", "箱号"])
def test_followup_does_not_assume_an_unrelated_subject(other):
    _, report = tasks(f"请检查机器有没有过热。发现过热的话，把对应的{other}报给设备组。")
    assert "机器" not in report.text


def test_ambiguous_inspection_does_not_bind_one_object():
    _, report = tasks("请检查雨棚和车棚有没有破损。发现破损的话，把对应的棚号报给老师。")
    assert "雨棚" not in report.text and "车棚" not in report.text
