"""Independent regression cases for addressed requests and delivery context."""
import pytest

from apps.deskpet.backend.notice_actions import NoticeEvidence
from apps.deskpet.backend.notice_rules import parse_notice_by_rules


def tasks(text):
    return parse_notice_by_rules(text).items


@pytest.mark.parametrize("prefix", ["@云雀 ", "云雀，", "琴师：@云雀 "])
def test_assignment_with_previous_owner_and_deadline(prefix):
    text = "【你是云雀】\n" + prefix + "你来接手小李原先负责的事，2027年8月10日晚上六点前把收据传给小田。小李还负责开车。"
    [item] = tasks(text)
    assert "收据传给小田" in item.text and "小李" not in item.text
    assert item.deadline_hint.strftime("%m-%d %H:%M") == "08-10 18:00"
    assert NoticeEvidence(text).resolve_action("把收据传给小田", "把收据传给小田")


@pytest.mark.parametrize("prefix", ["@青竹 ", "琴师：@青竹 ", "琴师：小李，", "小李，"])
def test_foreign_addressee_inherits_no_deadline(prefix):
    text = "【你是云雀】\n" + prefix + "2027年8月10日18点前请把收据发给小田。"
    assert not tasks(text)
    assert not NoticeEvidence(text).resolve_action("请把收据发给小田", "把收据发给小田")


@pytest.mark.parametrize("text,required", [
    ("【你是燕子】\n燕子，劳驾把白色围巾捎给小月。", ["白色围巾", "捎给小月"]),
    ("下班路上帮我买一盒图钉。", ["下班路上", "帮我", "一盒图钉"]),
    ("到校后再把签字的卡片带给陆老师。", ["到校后", "签字的卡片", "带给陆老师"]),
    ("出门踏青的时候还是得麻烦你带三瓶水，水果就不用带了。", ["出门踏青", "三瓶水"]),
])
def test_timing_and_quantity_stay_with_request(text, required):
    [item] = tasks(text)
    assert all(word in item.text for word in required)
    assert "水果" not in item.text


@pytest.mark.parametrize("text", [
    "我下班路上帮我妹妹买笔。", "我同事到校后再把卡片带给老师。",
    "我说过不用麻烦你带三瓶水。", "只是举例：劳驾把笔捎给老王。",
    "给合唱社的交稿提醒", "老赵下班路上帮我买了盒图钉。",
])
def test_no_request(text):
    assert tasks(text) == []


def test_condition_repeats_identifiable_subject_and_recipient():
    [item] = tasks("门边放了一个装样书的牛皮袋。送货员要是过来，你就把它交给他。不要催。")
    assert all(w in item.text for w in ["装样书的牛皮袋", "交给送货员", "要是过来"])
    assert item.needs_review and item.deadline_hint is None


def test_shared_deadline_can_change_for_one_named_item_only():
    items = tasks("给办公室的交稿提醒\n收据、明细表、现场照片均须在2027年6月9日10:00前交给张老师。\n更正：只延长明细表的交稿时间，最迟2027年6月10日13:00。")
    assert len(items) == 3
    for obj, stamp in [("收据","06-09 10:00"), ("明细表","06-10 13:00"), ("现场照片","06-09 10:00")]:
        [item] = [x for x in items if obj in x.text]
        assert "张老师" in item.text and item.deadline_hint.strftime("%m-%d %H:%M") == stamp


def test_hard_wrapped_delivery_label():
    [item] = tasks("请你把红色围巾送还给\n小许\n最迟送达时间\n2027年10月1日\n上午九点一刻\n地址不变。")
    assert "围巾送还给小许" in item.text
    assert item.deadline_hint.strftime("%m-%d %H:%M") == "10-01 09:15"


@pytest.mark.parametrize("index", range(10))
def test_saved_live_actions_survive_contextual_citations(index):
    import json
    from pathlib import Path
    from apps.deskpet.backend.models import NoticeParseResult
    from apps.deskpet.backend.notice_document_agent import ground_pasted_tasks
    p = Path(__file__).parents[1] / "fixtures/notice/deepseek-everyday.json"
    row = json.loads(p.read_text("utf8"))["records"][index]
    parsed = NoticeParseResult.model_validate({"items": row["items"]})
    result, restored = ground_pasted_tasks(parsed, row["source"], "2026-12-13T10:20:00+08:00")
    assert restored == 0 and len(result.items) == len(row["items"])
    if index in (5, 6):
        assert any("帮我" in i.text and "糯米粉" in i.text for i in result.items)
    if index == 9:
        [card] = result.items
        assert card.deadline_hint.strftime("%m-%d %H:%M") == "11-15 15:15"
        assert "送还给青柠" in card.text
    if index in (3, 4, 7, 8):
        for obj, when in [("拓印稿", "10-20 11:30"), ("拼贴稿", "10-18 14:00")]:
            [card] = [x for x in result.items if obj in x.text]
            assert card.deadline_hint.strftime("%m-%d %H:%M") == when


def test_direct_address_cannot_override_a_different_speaker_or_recipient():
    source = "【你是竹叶】\n竹叶，劳驾把宣传图捎给小周。"
    evidence = NoticeEvidence(source)
    assert not evidence.resolve_action("竹叶，劳驾把宣传图捎给小周", "把宣传图捎给小张")
    assert not evidence.resolve_action("别人，劳驾把宣传图捎给小周", "把宣传图捎给小周")


def test_unrelated_object_in_a_shared_deadline_is_not_evidence():
    source = "发票、保修单均须在2027年10月18日14:00前交给售后组。"
    evidence = NoticeEvidence(source)
    assert not evidence.resolve_action("保修单均须在2027年10月18日14:00前交给售后组", "把发票交给售后组")
    assert not evidence.resolve_action(source, "把发票在2027年10月18日16:00前交给售后组")


@pytest.mark.parametrize("who", ["@海洋 ", "小明，"])
def test_other_recipient_cannot_lose_context_on_embedded_date(who):
    text = "【你是青山】\n" + who + "请先核对件数，2027年10月8日10点前把照片发给老吴。"
    assert not tasks(text)
    assert not NoticeEvidence(text).resolve_action("把照片发给老吴", "把照片发给老吴")


def test_own_delivery_is_not_suppressed_after_a_different_speaker():
    text = "【你是小原】\n园长：@小安 2027年8月14日10点前发名单。\n园长：@小原 2027年8月15日11点前请提交收据。"
    [card] = tasks(text)
    assert "收据" in card.text and card.deadline_hint.strftime("%m-%d %H:%M") == "08-15 11:00"
