"""Source-only policy tests. No synthetic model responses or network."""
import pytest

from apps.deskpet.backend.notice_document_agent import reviewable_quote
from apps.deskpet.backend.notice_rules import parse_notice_by_rules


ACTION = "麻烦你把库房的两台风扇移到展厅"


@pytest.mark.parametrize("prefix,suffix", [
    ("小江，", "。小吴不用做。"),
    ("我在想是不是", "。"),
    ("", "这事不用做了。"),
    ("", "。我刚刚已经移好了。"),
    ("", "。这件事交给别人了。"),
    ("", "。改由小顾处理。"),
    ("", "，算了，先别动。"),
    ("", "。这里只是例子。"),
    ("", "。这句话不是让你照做。"),
    ("", "。原话只是演示。"),
    ("", "。麻烦你把库房的两台风扇移到展厅。"),
])
def test_review_cannot_revive_closed_or_ambiguous_source(prefix, suffix):
    assert not reviewable_quote(prefix + ACTION + suffix, ACTION, ACTION[3:])


@pytest.mark.parametrize("title", [
    "麻烦你把音箱搬到机场",
    "把库房的三台风扇移到展厅",
    "把库房的两台风扇移到展厅，发给小江",
    "先把库房的两台风扇移到展厅再删文件",
])
def test_review_rejects_unsupported_details(title):
    source = ACTION + "。三台投影仪我带走了。"
    assert not reviewable_quote(source, ACTION, title)


def test_a_sibling_success_does_not_invalidate_an_independent_quote():
    quote = "前台那盆花麻烦你浇一下"
    assert reviewable_quote("请把纸箱放到仓库。还有，" + quote + "。", quote, "给前台那盆花浇水")


def test_quote_fragment_cannot_omit_a_condition():
    text = "如果今晚营业，麻烦你把库房的两台风扇移到展厅。"
    assert not reviewable_quote(text, ACTION, ACTION[3:])
    assert reviewable_quote(text, ACTION, "若今晚营业，把库房的两台风扇移到展厅")


def test_condition_and_date_are_one_request():
    text = "你要是周末也参加，2028年9月3日下午三点前在班级群回复“参加”，不去就不用回。"
    row, = parse_notice_by_rules(text).items
    assert "周末也参加" in row.text and "班级群" in row.text and "回复" in row.text
    assert not row.text.startswith("是周末")


@pytest.mark.parametrize("verb", ["回复", "回个", "回一句"])
def test_opt_in_response_retains_exact_message_recipient_and_cutoff(verb):
    from apps.deskpet.backend.notice_actions import NoticeEvidence
    q = f"在报名群{verb}“来”"
    src = f"你要是打算参加，2028年10月9日下午两点前{q}，不参加就不用回。"
    row, = parse_notice_by_rules(src).items
    assert "报名群" in row.text and "参加" in row.text and "来" in row.text
    assert row.deadline_hint and row.deadline_hint.hour == 14 and row.needs_review
    ev = NoticeEvidence(src)
    assert ev.resolve_action(q, "若打算参加，在报名群回复“来”")
    for bad in ["若打算参加，在班级群回复“来”", "若打算参加，在报名群回复“不来”", "在报名群回复“来”"]:
        assert not ev.resolve_action(q, bad)


@pytest.mark.parametrize("text", [
    "如果下雨，请在2028年11月20日12点前通知各组。",
    "要是2028年11月20日还没开门，给我发个消息。",
])
def test_external_uncertainty_never_creates_a_hard_cutoff(text):
    assert not any(x.deadline_hint for x in parse_notice_by_rules(text).items)


@pytest.mark.parametrize("quote,title", [
    ("沙发旁的抱枕麻烦你拍一下再摆正", "把沙发旁的抱枕拍一下再摆正"),
    ("窗边的资料也麻烦你整理一下", "整理窗边的资料"),
])
def test_fronted_object_supports_only_matching_predicates(quote,title):
    from apps.deskpet.backend.notice_actions import NoticeEvidence
    ev = NoticeEvidence(quote + "。")
    assert ev.resolve_action(quote,title)
    assert not ev.resolve_action(quote,"把窗边的资料送人")
    assert not ev.resolve_action(quote,"整理书包")


def test_ambiguous_and_inverted_response_conditions_are_not_accepted():
    from apps.deskpet.backend.notice_actions import NoticeEvidence
    q = "在车友群回复“去”"
    src = f"你要是打算参加，2028年4月11日17点前{q}。"
    ev = NoticeEvidence(src)
    assert not ev.resolve_action(q, "若不打算参加，在车友群回复“去”")
    assert not ev.resolve_action("回复“去”", "在车友群回复“去”")
    assert not NoticeEvidence(src + src).resolve_action(q, "若打算参加，在车友群回复“去”")


def test_short_explicit_request_rejects_completed_background():
    for src in ("箱子麻烦你收一下这件事已经作废了。", "妈妈麻烦你关一下门是昨天的事。", "小周说那份表麻烦你整理一下是举例。"):
        assert not parse_notice_by_rules(src).items


def test_review_candidates_are_strict_indices_and_cannot_repeat_existing_quotes():
    from pydantic import ValidationError
    from apps.deskpet.backend.notice_document_agent import CitationReview
    from apps.deskpet.backend.notice_review import distinct_quote
    for value in ("1", False, 1.0):
        with pytest.raises(ValidationError):
            CitationReview(accepted=[value])
    assert not distinct_quote("拿鞋子", {"请去拿鞋子"})
    assert not distinct_quote("请去拿鞋子。", {"拿鞋子"})
    assert distinct_quote("请带上毛巾。", {"拿鞋子"})


def test_condition_inherits_only_relevant_event_context():
    from apps.deskpet.backend.notice_actions import NoticeEvidence
    reply = "在项目群回个“行”"
    request = f"你要是也回来开会，2028年5月1日12点前{reply}，不回来就不用回。"
    event = "明早在公司开会的人数我统计。"
    row, = parse_notice_by_rules(event + request).items
    assert "明早" in row.text and "开会" in row.text and "公司" in row.text
    assert row.deadline_hint and row.deadline_hint.hour == 12
    ev = NoticeEvidence(event + request)
    assert ev.resolve_action(reply, "如果明早也回来开会，在项目群回复“行”")
    assert not ev.resolve_action(reply, "如果明晚也回来开会，在项目群回复“行”")
    assert not ev.resolve_action(reply, "如果明早不回来开会，在项目群回复“行”")
    for earlier in ["明早的早餐我来买。", "明早开会已经取消。", "上次明早开会的人数我统计。"]:
        assert all("明早" not in x.text for x in parse_notice_by_rules(earlier + request).items)


def test_prepared_material_has_one_owner_and_the_selected_quantity():
    from apps.deskpet.backend.notice_actions import NoticeEvidence
    action = "明早清洗它的时候只用白盖的那一瓶"
    src = "打印机的清洗剂我分装好了。" + action + "，黑盖那瓶是后天的。"
    row, = parse_notice_by_rules(src).items
    assert all(w in row.text for w in ("明早", "打印机", "白盖", "一瓶", "清洗剂"))
    assert not row.deadline_hint and "后天" not in (row.time_hint or "")
    ev = NoticeEvidence(src)
    title = "明早清洗打印机时只用白盖的那一瓶清洗剂"
    assert ev.resolve_action(action, title)
    for wrong in ["两瓶", "扫描仪", "黑盖", "明晚"]:
        old = {"两瓶":"一瓶", "扫描仪":"打印机", "黑盖":"白盖", "明晚":"明早"}[wrong]
        assert not ev.resolve_action(action, title.replace(old,wrong))
    for prefix in ["上次打印机的清洗剂我分装好了。", "扫描仪和打印机的清洗剂我分装好了。", "我只是举例。"]:
        assert not parse_notice_by_rules(prefix + action + "。").items


@pytest.mark.parametrize("lead", ["小江，", "林老师，", "这是案例。", "演练用的。"])
def test_ambiguous_review_context(lead):
    assert not reviewable_quote(lead + ACTION + "。", ACTION, ACTION[3:])

@pytest.mark.parametrize("title", ["不回去就不用回复", "回复“来”", "去酒店登记入住", "  "])
def test_no_quote_cannot_bypass_the_condition(title):
    from apps.deskpet.backend.notice_actions import NoticeEvidence
    text = "你要是周末参加，2028年10月10日12点前在读书群回复“来”，不回去就不用回复。"
    assert not NoticeEvidence(text).infer_quote(title)


def test_missing_quote_can_recover_a_unique_verbatim_instruction_only():
    from apps.deskpet.backend.notice_actions import NoticeEvidence
    t = "请提交邀请函。"
    assert NoticeEvidence(t).infer_quote("提交邀请函")
    assert not NoticeEvidence(t + t).infer_quote("提交邀请函")
    assert not NoticeEvidence("示例：请提交邀请函。").infer_quote("提交邀请函")
    assert not NoticeEvidence(t + "这件事取消。").infer_quote("提交邀请函")
    assert not NoticeEvidence(t).infer_quote("邀请函")


def _blocks(lines, indexes, unit="段"):
    from apps.deskpet.backend.notice_document_agent import DocumentCandidate
    return [DocumentCandidate(str(i), t, "other", f"第 {i} {unit}", t, ocr=unit=="页") for i,t in zip(indexes,lines)]


@pytest.mark.parametrize("unit", ["页", "段"])
def test_adjacent_context_keeps_each_pair_of_sources_separate(unit):
    from apps.deskpet.backend.notice_document_service import _local_items
    blocks = _blocks(["明晚在学校排练的人数我来统计。",
                      "你要是也回来排练，2028年8月1日12点前在班群回个“去”。",
                      "饮水机的清洗剂我准备好了。",
                      "后天清洗它的时候只用白盖的那一瓶。"], range(1,5),unit)
    results = _local_items(blocks, {}, None)
    assert len(results) == 2
    event, action = results
    assert "明晚" in event.candidate.text and event.deadline.hour == 12
    assert "饮水机" in action.candidate.text and "清洗剂" in action.candidate.text
    assert not action.deadline
    for pair, expected in [(event, blocks[:2]), (action, blocks[2:])]:
        assert {s.source for s in pair.sources} == {s.source for s in expected}


def test_reference_does_not_cross_a_page_gap_or_override_other_actions():
    from apps.deskpet.backend.notice_document_service import _local_items
    lines = ["饮水机的清洗剂我准备好了。", "后天清洗它的时候只用白盖的那一瓶。"]
    assert not _local_items(_blocks(lines,[2,4],"页"), {}, None)
    extra = _blocks(lines + ["请提交邀请函。"], [2,3,4])
    assert len(_local_items(extra, {}, None)) == 2

def test_ocr_reply_wraps_are_joined_only_within_a_complete_request():
    from apps.deskpet.backend.notice_document_service import _local_items
    lines = ["明早在剧院排练的人数我来统计。", "你要是也回来排练，\n2028年9月1日11点前在剧组群回复\n“行”"]
    row, = _local_items(_blocks(lines,[1,2],"页"),{},None)
    assert "明早" in row.candidate.text and "行" in row.candidate.text and row.deadline.hour == 11
    assert row.needs_review


@pytest.mark.parametrize("marker", ["哎我说错了", "更正一下", "刚才弄错了"])
def test_delivery_change_retires_previous_channel_and_uses_only_new_cutoff(marker):
    from apps.deskpet.backend.notice_actions import NoticeEvidence
    old = "请把校庆的来宾名单填到统计表里"
    new = "直接把名单私聊发给何老师就好"
    source = f"{old}。{marker}，统计表已经关闭了，{new}。2028年4月3日下午四点前交给我。"
    # Another recipient in the time sentence must not silently override the delivery.
    src = source.replace("交给我", "给到")
    row, = parse_notice_by_rules(src).items
    assert "校庆的来宾名单" in row.text and "私聊发给何老师" in row.text and "统计表" not in row.text
    assert row.deadline_hint and row.deadline_hint.hour == 16
    ev = NoticeEvidence(src)
    assert ev.resolve_action(new, row.text)
    assert not ev.resolve_action(old, old)
    assert not ev.resolve_action(new, row.text.replace("何老师", "陈老师"))
    assert not ev.resolve_action(new, row.text.replace("校庆", "班会"))
    assert not any(i.deadline_hint for i in parse_notice_by_rules(source).items if "何老师" in i.text)


def test_revision_is_local_and_respects_final_cancellation():
    s = "麻烦把联欢会的人数填到登记表。更正，登记表锁了，改为把人数发给小陈。"
    rows = parse_notice_by_rules("请提交报销凭证。" + s + "请上传纪要。").items
    assert len(rows) == 3 and all("登记表" not in i.text for i in rows)
    assert "小陈" in rows[1].text
    assert not parse_notice_by_rules(s + "这件事取消。").items
    assert not parse_notice_by_rules(s.replace("改为把人数发给小陈", "不用填了")).items


@pytest.mark.parametrize("when", ["后天开会前", "周五出发前"])
def test_shared_trigger_applies_to_each_reader_assignment_without_combined_duplicate(when):
    from apps.deskpet.backend.notice_actions import NoticeEvidence
    text = f"{when}我们分头准备。我负责把座位排好，你负责把资料印五份，再把海报贴到门口。两件都得在开会前完成。"
    if "出发" in text:
        text = text.replace("开会", "出发")
    a, b = parse_notice_by_rules(text).items
    assert when in a.text and when in b.text
    assert "资料" in a.text and "五份" in a.text and "海报" not in a.text
    assert "海报" in b.text and "门口" in b.text and "座位" not in b.text
    assert not any(x.deadline_hint for x in (a,b))
    ev = NoticeEvidence(text)
    assert ev.resolve_action("再把海报贴到门口", "把海报贴到门口")
    assert not ev.resolve_action("再把海报贴到门口", "把海报贴到楼梯口")
    assert not ev.resolve_action("我负责把座位排好", "把座位排好")


def test_single_forgotten_object_preserves_owner_location_and_destination():
    from apps.deskpet.backend.notice_actions import NoticeEvidence
    a = "我出门时忘带钥匙了，就在我书桌右边。"
    b = "你到展厅的时候给我捎上"
    src = a + b + "，雨伞不用带。"
    row, = parse_notice_by_rules(src).items
    assert all(w in row.text for w in ("钥匙", "书桌右边", "展厅", "给我"))
    assert "雨伞" not in row.text
    ev = NoticeEvidence(src)
    assert ev.resolve_action(a+b, "去展厅时，把我书桌右边的钥匙捎给我")
    assert not ev.resolve_action(b, "去展厅时，把我书桌右边的钥匙捎给同事")
    for wrong in [a+b+"，钥匙不用带。", a+b+"。已经找人拿了。", "示例："+src]:
        assert not parse_notice_by_rules(wrong).items
