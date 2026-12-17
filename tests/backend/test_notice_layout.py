from apps.deskpet.backend.notice_actions import NoticeEvidence
from apps.deskpet.backend.notice_rules import parse_notice_by_rules


def test_numbered_deadlines_do_not_create_a_task_for_the_heading():
    text = ("请按以下时间交材料，收件人均为张老师。\n\n"
            "① 2027年2月5日 17:00 前\n　交收据\n② 2027年2月6日 13:15 前\n　交申请表")
    items = parse_notice_by_rules(text).items
    assert len(items) == 2
    for row, name, stamp in zip(items, ["收据", "申请表"], ["02-05 17:00", "02-06 13:15"]):
        assert name in row.text and "张老师" in row.text
        assert row.deadline_hint.strftime("%m-%d %H:%M") == stamp
    assert not list(NoticeEvidence(text).time_contexts("2027年2月6日 13:15 前", "交收据"))


def test_shared_upload_list_retains_only_real_bullets():
    text = "请把以下材料上传到共享盘：\n- 月报\n- 值班表\n\n统一截止时间为\n2027年6月2日 12:30"
    items = parse_notice_by_rules(text).items
    assert len(items) == 2
    assert all("共享盘" in item.text and item.deadline_hint.isoformat() == "2027-06-02T12:30:00+08:00" for item in items)
    idx = NoticeEvidence(text)
    assert idx.resolve_action("值班表", "将值班表上传到共享盘")
    assert not idx.resolve_action("值班表", "将月报上传到共享盘")
    assert not idx.resolve_action("上传到共享盘：\n- 值班表", "将值班表上传到共享盘")


def test_return_card_bindings():
    text = "借用单\n物品　两本画册\n去向　归还到三楼资料室\n期限　2027年2月9日 15:00 前\n备注　办公室装修。"
    items = parse_notice_by_rules(text).items
    assert len(items) == 1
    assert "两本画册" in items[0].text and "三楼资料室" in items[0].text
    assert items[0].deadline_hint.isoformat() == "2027-02-09T15:00:00+08:00"


def test_never_expand_old_or_cancelled_bullets():
    for prefix in ["不用上传到共享盘：", "示例：请上传到共享盘：", "上次请上传到共享盘："]:
        rows = parse_notice_by_rules(prefix + "\n- 红表\n- 黄表").items
        assert not any("红表" in row.text or "黄表" in row.text for row in rows)


def _blocks(lines, kind="段", *, gap=0):
    from apps.deskpet.backend.notice_document_agent import DocumentCandidate
    return [DocumentCandidate(str(i), text, "other", f"第 {i + (gap if i > 1 else 0)} {kind}", text, ocr=kind=="页")
            for i, text in enumerate(lines, 1)]


def test_word_list_attributes_heading_and_time_to_the_correct_row():
    from apps.deskpet.backend.notice_document_service import _layout_candidates
    from apps.deskpet.backend.notice_document_agent import merge_document_locally

    lines = ["请按以下时间交材料，收件人均为李老师。", "①2027年6月4日 09:00前", "交笔记", "②2027年6月8日12:30前", "交答卷"]
    items = merge_document_locally(_layout_candidates(_blocks(lines)))
    assert len(items) == 2
    for item, expected in zip(items, [{1,2,3},{1,4,5}]):
        assert {row.source for row in item.sources} == {f"第 {i} 段" for i in expected}
    assert items[1].candidate.source == "第 5 段"
    assert items[1].deadline.isoformat() == "2027-06-08T12:30:00+08:00"
    assert _layout_candidates(_blocks(lines, gap=1)) is None
    pages = ["\n".join(lines[:3]), "\n".join(lines[3:])]
    assert _layout_candidates(_blocks(pages, "页", gap=1)) is None
    second = merge_document_locally(_layout_candidates(_blocks(pages, "页")))[1]
    assert second.needs_review and second.candidate.source == "第 2 页"
    assert "李老师" in second.candidate.text
    assert {row.source for row in second.sources} == {"第 1 页", "第 2 页"}


def test_combined_condition_already_covered_once():
    from apps.deskpet.backend.notice_document_agent import _covers_followup
    main = "开箱时清点水壶"
    condition = "要是水壶少了，把缺的数量告诉店主"
    assert _covers_followup(main + "，若少了把缺的数量告诉店主", condition)
    assert not _covers_followup(main, condition)
    assert not _covers_followup(main + "，若少了把缺的数量告诉仓库", condition)
    assert not _covers_followup(main + "，把缺的数量告诉店主", condition)


def test_version_cross_sentence_quote_requires_object_and_recipient():
    source = "旧版讲稿不要再发了，改用新版。还是发给教务处。"
    evidence = NoticeEvidence(source)
    quote = "改用新版。还是发给教务处"
    assert evidence.resolve_action(quote, "把新版讲稿发给教务处")
    for title in ["把旧版讲稿发给教务处", "把新版讲稿发给班长", "把新版照片发给教务处"]:
        assert not evidence.resolve_action(quote, title)


def test_separate_list_citations_require_the_exact_heading_bullet_and_action():
    from apps.deskpet.backend.notice_document_agent import ExtractedTask, _ground_action

    text = ("请把材料上传到资料库：\n- 嘉宾名单\n- 会场布置图\n\n"
            "统一截止时间为\n2027年6月2日 12:30")
    doc = NoticeEvidence(text)
    quote = "上传到资料库：\n- 会场布置图"
    title = "将会场布置图上传到资料库"

    def verify(citation=quote, action=title, source=doc):
        row = ExtractedTask(text=action, action_evidence=citation, evidence_ids=["1"])
        return _ground_action(row, [source])

    assert quote not in text
    assert not doc.resolve_action(quote, title)
    checked = verify()
    assert checked and checked.action_evidence == "会场布置图"
    assert not verify(quote.replace("上传", "转发"))
    assert not verify(quote.replace("布置图", ""))
    assert not verify(action=title.replace("资料库", "公共群"))
    assert not verify(action=title.replace("布置图", "布置图和账单"))
    assert not verify(action=title.replace("上传", "转发"))
    assert not verify(source=NoticeEvidence(text.replace("嘉宾名单", "会场布置图")))
    assert not verify(source=NoticeEvidence(text.replace("嘉宾名单", "账单\n已取消")))
