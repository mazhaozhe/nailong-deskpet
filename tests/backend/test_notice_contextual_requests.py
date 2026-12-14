"""Compositional regressions for speaker, deadline and object evidence."""
import pytest

from apps.deskpet.backend.notice_actions import NoticeEvidence
from apps.deskpet.backend.notice_layout import cited_upload
from apps.deskpet.backend.notice_rules import parse_notice_by_rules


def items(text):
    return parse_notice_by_rules(text).items


def test_shared_header_needs_unique_full_action_and_exact_destination():
    source = "请把以下材料上传到交接盘：\n- 入场图\n- 交通图\n统一截止时间为\n2027年1月5日 12:30"
    index = NoticeEvidence(source)
    def match(quote, title):
        return cited_upload(source, index.layout, quote, title)
    assert match("上传到交接盘", "将交通图上传到交接盘") == "交通图"
    assert not match("交接盘", "上传交通图到交接盘")
    assert not match("上传到别的盘", "上传交通图到交接盘")
    assert not match("上传到交接盘", "上传交通图和报价单到交接盘")
    assert not match("上传到交接盘", "删除交通图到交接盘")
    assert not match("上传到交接盘", "上传交通图到交接盘备份")
    assert not match("上传到交接盘", "上传施工图到交接盘")


def test_pseudonyms_and_polite_requests_have_distinct_actors():
    src = "【你是飞鱼】\n黄豆：飞鱼，帮我把票根发来。\n雪松：黄豆，封底请你发给我。\n青柠：飞鱼，能把签收单发给我吗？"
    a, b = items(src)
    assert "票根" in a.text and "黄豆" in a.text
    assert "签收单" in b.text and "青柠" in b.text
    evidence = NoticeEvidence(src)
    assert not evidence.resolve_action("封底请你发给我", "把封底发给雪松")
    assert evidence.speaker_for("能把签收单发给我吗") == "青柠"
    assert not items("【你是飞鱼】\n黄豆：飞鱼，我能把票根发给你吗？")


@pytest.mark.parametrize("message,required", [
    ("帮我跑一趟，从库房把那箱颜料搬到展厅。标签别动。", ["库房", "颜料", "展厅"]),
    ("要提交到服务台的是取件凭证，购物小票不用交。", ["取件凭证", "提交", "服务台"]),
    ("你要是打开后发现瓷盘裂了，就给商家发一张照片。", ["要是", "瓷盘裂了", "商家", "一张照片"]),
])
def test_order_and_scope(message, required):
    [row] = items(message)
    assert all(word in row.text for word in required)
    assert "购物小票" not in row.text
    if "要是" in message:
        assert row.needs_review


@pytest.mark.parametrize("text", [
    "发你看看开机时间，不用过来，也不用手动关机。",
    "我去库房把纸板搬到展厅。", "不要把仪器搬到楼下。",
    "以前要上传到档案区的是登记表。", "示例：要上传到项目区的是回执。",
    "退货单还是不用交给前台。", "你要是没收到，别给客服发照片。",
])
def test_non_requests_do_not_turn_into_cards(text):
    assert not items(text)


def test_reinstatement_binds_new_cutoff_only_to_reactivated_object():
    [row] = items("之前说的‘不交策划书’我收回。策划书还是要交给组长，2027年5月3日中午十二点截止。预算书免交。")
    assert NoticeEvidence("策划书还是要交给组长，2027年5月3日中午十二点截止。").supports("策划书还是要交给组长")
    assert "策划书" in row.text and "组长" in row.text
    assert row.deadline_hint.isoformat() == "2027-05-03T12:00:00+08:00"


def test_shared_count_and_cutoff_do_not_escape_the_list():
    src = "两件事都请你在2027年6月19日15:40前办完：\n把布景图传到素材库\n把演员表发给导演"
    rows = items(src)
    assert len(rows) == 2
    assert all(r.deadline_hint.isoformat() == "2027-06-19T15:40:00+08:00" for r in rows)
    assert not any(r.deadline_hint for r in items(src.replace("两件", "三件")))
    assert not any(r.deadline_hint for r in items(src + "\n请归还钥匙。") if "钥匙" in r.text)


@pytest.mark.parametrize("delta,expected", [
    ("推迟九十分钟", "2028-03-01T01:00"), ("提前两小时", "2028-02-29T21:30"),
    ("往前挪了整整一天", "2028-02-28T23:30"), ("顺延3天", "2028-03-03T23:30"),
    ("延后半小时", "2028-03-01T00:00"),
    ("延后45分钟。现在把期限提前一小时", "2028-02-29T23:15"),
])
def test_relative_reschedule(delta, expected):
    [row] = items("请把展签交给会务组，原定2028年2月29日23:30截止。现在把截止" + delta + "。")
    assert row.deadline_hint.isoformat()[:16] == expected
    assert "原定" not in row.text


def test_inverted_relative_reschedule():
    [row] = items("原本彩排单最晚2027年1月1日下午三点交到前台，现在前台把交件期限往前挪了一天，钟点不变。")
    assert "彩排单" in row.text and "前台" in row.text
    assert row.deadline_hint.isoformat() == "2026-12-31T15:00:00+08:00"


@pytest.mark.parametrize("other", ["演出推迟一天", "不要把截止推迟一天", "如果把截止提前两小时就好了", "截止推迟一天吗？"])
def test_no_offset_from_unrelated_negated_or_question(other):
    [row] = items("请提交收据，2027年12月31日17:00截止。" + other)
    assert row.deadline_hint.isoformat() == "2027-12-31T17:00:00+08:00"
