import pytest
from apps.deskpet.backend.notice_actions import NoticeEvidence
from apps.deskpet.backend.notice_rules import parse_notice_by_rules
from apps.deskpet.backend.notice_document_agent import ground_pasted_tasks
from apps.deskpet.backend.models import NoticeParseResult, ChecklistItem


@pytest.mark.parametrize('quote', ['请上传２份附件。','请上传2份附件','1. 请上传2份附件。'])
def test_quote(quote):
    index = NoticeEvidence('1. 请上传２份附件。')
    assert index.supports(quote)
    assert not index.supports('请上传3份附件')
    assert not NoticeEvidence('请不要上传附件。').supports('上传附件')


def test_publication():
    text = '2028-02-28 展会通知：请于明天 17:00 前在内网上传设计稿；原定今晚提交的模型取消。'
    quote = text.split('：')[1].split('；')[0]
    result = NoticeParseResult(items=[ChecklistItem(text='在内网上传设计稿', category='deliverable',
        action_evidence=quote, time_evidence=text.split('；')[0], deadline_hint='2028-02-29T17:00:00+08:00')],summary='')
    data, restored = ground_pasted_tasks(result, text, '2026-12-11T08:00:00+08:00')
    assert len(data.items) == 1 and restored == 0
    assert data.items[0].deadline_hint.isoformat() == '2028-02-29T17:00:00+08:00'


@pytest.mark.parametrize('text,words', [
    ('示例要求：请上传凭证。实际要求：请提交清单。', ['清单']),
    ('以下只是填写示例。\n请提交示例申请表。\n实际不必执行上述示例。', []),
    ('请交路线图，原定周三18:00的提交流程取消，无须再交。', []),
    ('请上传照片。最新通知：照片不用交。', []),
    ('请交场地图，原定周三18:00的截止时间取消，新的时间待定。', ['场地图']),
    ('请发送文件。后来老师说这件事就算了。', []),
    ('我已交海报，你只需要把凭证交给辅导员。', ['辅导员']),
    ('请于2027年1月1日18:00前上传照片；上传凭证取消。', ['照片']),
    ('更新：未交调查表的人今晚前补交；已交者不用重复提交。', ['调查表']),
    ('请在校内登记姓名，后天09:00前发设备清单。', ['登记','设备清单']),
])
def test_scope(text, words):
    items = parse_notice_by_rules(text).items
    assert len(items) == len(words)
    assert all(word in item.text for word, item in zip(words,items))

def test_assignment_and_example_boundary():
    text = '小安负责报销，你只负责将4张收据发给小高；样本：请登记体温。实际截止为2027年6月1日17点。'
    items = parse_notice_by_rules(text).items
    assert len(items) == 1 and '小高' in items[0].text and '报销' not in items[0].text
    assert items[0].deadline_hint.isoformat() == '2027-06-01T17:00:00+08:00'
    assert NoticeEvidence(text).supports('你只负责将4张收据发给小高')
    assert not NoticeEvidence(text).supports('请登记体温')
    assert parse_notice_by_rules('提醒一下，别忘了领取纸条。').items
    assert not parse_notice_by_rules('提醒一下，别忘了不要领取纸条。').items


def test_changed_recipient_or_count():
    quote = '请将2张发票发给小杨'
    for title in ['将3张发票发给小杨','将2张发票发给小罗']:
        result = NoticeParseResult(items=[ChecklistItem(text=title, category='deliverable',
            action_evidence=quote)],summary='')
        data, restored = ground_pasted_tasks(result,quote,'2026-12-11T08:00:00+08:00')
        assert restored == 1 and len(data.items) == 1 and title != data.items[0].text

def test_amendment_across_background():
    text = '请于2027年6月2日15:00前上传报表。' + '背景情况仅供阅读。'*100
    text += '补充：截止改为2027年6月4日17:30，另请领取钥匙。'
    items = parse_notice_by_rules(text).items
    assert items[0].deadline_hint.isoformat() == '2027-06-04T17:30:00+08:00'
    assert items[1].deadline_hint is None


def test_wrapped_noun_and_description():
    assert NoticeEvidence("请提交\n报表。").supports("请提交报表")
    assert not NoticeEvidence("签到表明早会在办公室桌上吧。").supports("签到表明早会在办公室桌上吧")
    assert not NoticeEvidence("请上传预算表。").supports("请上传…")


def test_implicit_delivery_not_duplicated():
    result = NoticeParseResult(items=[ChecklistItem(text="把登记表交给老师",category="deliverable")],summary="")
    data, _ = ground_pasted_tasks(result, "登记表明天得在老师桌上。", "2026-12-11T08:00:00+08:00")
    assert len(data.items) == 1 and data.items[0].needs_review


@pytest.mark.parametrize('closing', ['申请已提交。', '宿舍申请不用交。','最新通知：宿舍申请不用再交。'])
def test_model_does_not_revive_a_closed_action(closing):
    quote = '请提交宿舍申请'
    result = NoticeParseResult(items=[ChecklistItem(text='提交宿舍申请', category='deliverable',
                                              action_evidence=quote)],summary='')
    source = quote + '。' + closing
    data, _ = ground_pasted_tasks(result,source,'2026-12-11T08:00:00+08:00')
    assert not data.items
    revived, _ = ground_pasted_tasks(result,source + '重新通知：请提交宿舍申请。','2026-12-11T08:00:00+08:00')
    assert len(revived.items) == 1


def test_no_cancellation_of_multiple_ambiguous_matches():
    text = '请提交加班申请。请提交调休申请。申请已提交。'
    assert len(parse_notice_by_rules(text).items) == 2


def test_handoff_collection_and_multi_revision():
    text = '业务培训示例：请提交隐私材料。不要照做。实际要求：请明天到三楼领通行证。'
    quote = '实际要求：请明天到三楼领通行证。'
    assert NoticeEvidence(text).supports(quote)
    assert not NoticeEvidence(text).supports('请提交隐私材料')
    tasks = parse_notice_by_rules(text).items
    assert len(tasks) == 1 and "通行证" in tasks[0].text
    text = '请提交年报，截止2027年6月1日12:00。更正：截止改为2027年6月2日13:00。再次更正：截止改为2027年6月3日14:00。'
    assert parse_notice_by_rules(text).items[0].deadline_hint.isoformat() == '2027-06-03T14:00:00+08:00'


def test_negated_first_clause_does_not_suppress_second_citation():
    quote = '但请于2027年6月2日13:45前备份签到记录'
    source = '你不用接待访客，' + quote + '。'
    evidence = NoticeEvidence(source)
    assert not evidence.supports('接待访客')
    assert evidence.supports(quote)
    result = NoticeParseResult(items=[ChecklistItem(text='备份签到记录', category='deliverable',
        action_evidence=quote, time_evidence=quote[1:], deadline_hint='2027-06-02T13:45:00+08:00')], summary='')
    data, restored = ground_pasted_tasks(result, source, '2026-12-11T08:00:00+08:00')
    assert restored == 0 and len(data.items) == 1 and not data.items[0].needs_review


def test_wide_citation_resolves_only_one_active_action():
    source = '请于2027年1月8日17:00前上传图纸；上传预算表取消。'
    index = NoticeEvidence(source)
    assert index.resolve_action(source, '上传图纸') == source.split('；')[0]
    assert not index.resolve_action(source, '上传预算表')
    assert not index.resolve_action(source.replace('17:00', '11:00'), '上传图纸')
    assert not index.resolve_action('上传图纸；上传预算表取消', '上传图纸和预算表')
    assert not index.resolve_action('上传图纸；上传预算表取消', '上传图')


def test_mixed_citation_cannot_splice_or_revive_actions():
    for text in ['请提交蓝表；请提交绿表。','请提交蓝表；提交蓝表取消。','示例：请提交蓝表；请提交绿表。']:
        assert not NoticeEvidence(text).resolve_action(text, '提交蓝表')


def test_wrapped_cutoff_in_ocr_is_one_request():
    source = '请于2027年7月5日13:40前\n提交蓝色凭证。'
    idx = NoticeEvidence(source)
    assert idx.supports(source)
    assert idx.supports('提交蓝色凭证')
    assert list(idx.time_contexts(source, '提交蓝色凭证'))
    for prefix in ['前', '请提交照片，明天前', '旧版：2027年7月5日13:40前', '请明天前\n']:
        value = prefix + '\n上传收据'
        assert not NoticeEvidence(value).supports(value)


def test_english_action_uses_same_literal_identity_across_pages():
    from apps.deskpet.backend.notice_document_agent import _same_english_citation
    quote = 'Submit attachment Q'
    assert _same_english_citation('提交附件 Q', quote, quote + '.')
    assert _same_english_citation('提交 attachment Q', quote, quote)
    assert not _same_english_citation('提交 ticket Q', quote, quote)
    assert not _same_english_citation('提交附件 E', quote, quote)
    assert not _same_english_citation('提交附件 Q', quote, 'Upload attachment Q')
    assert not _same_english_citation('提交附件 Q', quote, quote + ' and submit attachment E')


@pytest.mark.parametrize("text,word", [
    ("教材示例：请交证件。各位本次只需把手机号发给班主任。", "手机号"),
    ("群里小梁说：“去年得交押金；交报名费。”这次请各位只带帽子。", "帽子"),
    ("设计源文件请有空时上传到云盘，印刷版由工厂保管，不用送来。", "设计源文件"),
    ("请大家暂时别交年报。最终请在2027年1月7日9点前交到前台。", "前台"),
])
def test_present_request_after_background(text, word):
    rows = parse_notice_by_rules(text).items
    assert len(rows) == 1 and word in rows[0].text
    assert NoticeEvidence(text).supports(rows[0].action_evidence)
    assert '保管' not in rows[0].text


@pytest.mark.parametrize("text", [
    "旧帖写着“提交参赛照；提交报名表”。",
    "他在群里说：“去年交材料；提交电子版。”",
    "这次请大家不要带书。",
    "这次请各位不用寄东西，不用交照片。",
    "纸质附件请暂时不要提交。",
])
def test_no_historic_or_negated_requests(text):
    assert not parse_notice_by_rules(text).items
    assert not NoticeEvidence(text).supports("提交报名表")


def test_split_addressed_deliveries_without_swapping():
    text = '请将北区记录和南区记录分别交给陈老师和季老师。北区的2027年2月6日10点前要到，南区的等审核完成后再交。'
    tasks = parse_notice_by_rules(text).items
    assert len(tasks) == 2
    assert '北区记录' in tasks[0].text and '陈老师' in tasks[0].text
    assert tasks[0].deadline_hint.isoformat() == '2027-02-06T10:00:00+08:00'
    assert all(w in tasks[1].text for w in ['南区记录','季老师','审核完成后'])
    assert tasks[1].deadline_hint is None
    assert len(parse_notice_by_rules('请将红表和绿表一并交给林老师。').items) == 1


def test_followup_handoff_carries_restriction_and_object():
    text = '只有通过初审的学员才需要上传作品。请这部分人于2027年3月4日9点前发给于老师，其他人等通知。'
    tasks = parse_notice_by_rules(text).items
    assert len(tasks) == 1
    assert all(w in tasks[0].text for w in ['通过初审','学员','作品','于老师'])
    assert '等通知' not in tasks[0].text
    assert tasks[0].deadline_hint.isoformat() == '2027-03-04T09:00:00+08:00'
    assert tasks[0].needs_review
    assert NoticeEvidence(text).supports('只有通过初审的学员才需要上传作品')


def test_restored_citation_includes_status_but_keeps_action_separate():
    source = '这项恢复，改为2027年6月1日14点前交给何老师'
    assert NoticeEvidence(source).resolve_action(source, '交给何老师') == source.split('，')[1]
    assert not NoticeEvidence(source).resolve_action(source, '交给刘老师')


def test_revised_handoff_uses_only_the_linked_object():
    text = '实验验收表原要求2027年1月1日12点前提交，后延到1月4日。又改期了，最终请在2027年1月7日9点前交到前台。'
    rows = parse_notice_by_rules(text).items
    assert len(rows) == 1 and '验收表' in rows[0].text and '前台' in rows[0].text
    assert rows[0].deadline_hint.isoformat() == '2027-01-07T09:00:00+08:00'
    assert NoticeEvidence(text).supports('最终请在2027年1月7日9点前交到前台')
    text = '原定周二交的作品册一度取消了。现在这项恢复，改为周五交给林姐。'
    assert '作品册' in parse_notice_by_rules(text).items[0].text


def test_narrow_speaker_resolution():
    source = '老郑：请把报告发给我。小郑：我收到了。'
    assert NoticeEvidence(source).speaker_for('请把报告发给我') == '老郑'
    assert not NoticeEvidence('小明：今天很忙。请把报告发给我。').speaker_for('请把报告发给我')
    assert not NoticeEvidence('小明：请把报告发给我。小红：请把报告发给我。').speaker_for('请把报告发给我')


def test_shared_citation_keeps_recipient_and_object_paired():
    from apps.deskpet.backend.notice_actions import delivery_pair
    quote = '请把红色样本和黄色样本分别寄给董工和叶工'
    assert delivery_pair(quote, '收到回复后再把红色样本寄给董工') == ('红色样本', '董工')
    assert delivery_pair(quote, '把黄色样本寄给叶工，周四前送达') == ('黄色样本', '叶工')
    assert not delivery_pair(quote, '把红色样本寄给叶工')
    assert not delivery_pair(quote, '把两份样本寄给董工和叶工')


def test_unrestricted_timing_is_local_to_one_action():
    idx = NoticeEvidence('表演周三举行。请发送合影，时间不限。请在周四17点前上传申报表。')
    assert idx.unrestricted('请发送合影')
    assert not idx.unrestricted('上传申报表')
    assert not NoticeEvidence('请发送合影。另一个活动时间不限。').unrestricted('发送合影')


@pytest.mark.parametrize('source,quote,title', [
    ('辛苦了，帮我把挂号条放回木盒。','帮我把挂号条放回木盒','把挂号条放回木盒'),
    ('请你把梧桐叶压平晾干。','把梧桐叶压平晾干','压平晾干梧桐叶'),
    ('得请你在明天前帮我熨平西服。','熨平西服','熨平西服'),
    ('要是收货了，就拍一张签收照传给仓库。','就拍一张签收照传给仓库','收货后拍一张签收照传给仓库'),
])
def test_positive_evidence_does_not_require_known_action_verb(source, quote, title):
    assert NoticeEvidence(source).resolve_action(quote,title)


@pytest.mark.parametrize("source", [
    '上次请你把梧桐叶压平晾干。','示例：请你把梧桐叶压平晾干。','请你不要把梧桐叶压平晾干。',
    '我已经帮你把梧桐叶压平晾干。','小王负责帮我把梧桐叶压平晾干。','请你把梧桐叶压平晾干的要求已取消。',
    '有人问能否请你把梧桐叶压平晾干？','以前请你把梧桐叶压平晾干。'
])
def test_weak_citation_with_explicit_blocker(source):
    assert not NoticeEvidence(source).resolve_action('把梧桐叶压平晾干','压平晾干梧桐叶')


def test_colloquial_deadline_and_reschedule():
    from apps.deskpet.backend.notice_rules import quoted_cutoff as extract_cutoff
    old = '2027年4月2日下午三点'
    new = '2027年4月5日晚上九点'
    for source in ['最晚' + new + '归还书籍','最迟别超过'+new,'期限从'+old+'挪到'+new]:
        assert extract_cutoff(source).isoformat() == '2027-04-05T21:00:00+08:00'
    assert not extract_cutoff('展会时间从' + old + '挪到' + new)


def test_allocation_requires_an_explicit_dispatch_request():
    details = '给一组的是五盒彩笔，给二组的是六包纸巾，车费我来付。'
    assert not parse_notice_by_rules(details).items
    assert not parse_notice_by_rules('请不要分开寄。' + details).items
    assert not parse_notice_by_rules('小林负责分开寄。' + details).items
    rows = parse_notice_by_rules('请你分开寄。' + details).items
    assert len(rows) == 2
    assert '一组' in rows[0].text and '五盒彩笔' in rows[0].text
    assert '二组' in rows[1].text and '六包纸巾' in rows[1].text
    assert all('车费' not in row.text for row in rows)


def test_supplement_matches_shared_object_but_not_amount_change():
    from apps.deskpet.backend.notice_document_agent import _shared_object
    assert _shared_object('帮我预留五卷彩色胶带哈', '预留五卷彩色胶带')
    assert not _shared_object('帮我预留五卷彩色胶带哈', '预留四卷彩色胶带')
    assert not _shared_object('刚才请你拿五卷白胶带', '刚才请你拿五卷红胶带')


def test_context_cutoff_requires_cited_new_date_and_clock():
    from apps.deskpet.backend.notice_rules import quoted_cutoff
    change = '从2027年1月5日下午两点改为2027年1月6日上午十一点'
    context = '你交到收发室的期限' + change
    for quote in [change, '改为2027年1月6日上午十一点', '2027年1月6日上午十一点']:
        assert quoted_cutoff(quote, contexts=[context]).isoformat() == '2027-01-06T11:00:00+08:00'
    for quote in ['2027年1月5日下午两点', '改为2027年1月6日', '2027年1月6日上午十点']:
        assert not quoted_cutoff(quote, contexts=[context])
    assert not quoted_cutoff(change, contexts=['表演时间' + change])


def test_offline_shifted_cutoff_is_not_an_event_date():
    change = '从2027年4月4日下午两点挪到2027年4月5日上午十一点'
    task = '请把课表送到教务处，'
    updated = parse_notice_by_rules(task + '期限' + change).items
    assert len(updated) == 1 and updated[0].deadline_hint.isoformat() == '2027-04-05T11:00:00+08:00'
    assert not parse_notice_by_rules(task + '讲座时间' + change).items[0].deadline_hint


@pytest.mark.parametrize("newline", ["\n", "\r\n"])
def test_wrapped_pasted_event_and_handoff(newline):
    text = newline.join([
        "我今天发消息是2027年1月4日，周一。去年的排班表仅供参考。明天傍晚六点我下课，一出教室就",
        "会把汇总表发给老师。你有空时把自己那页的联系方式补全，赶在我下课前私发给我。我自己的那页",
        "昨晚已经交了，不用重新做。请在2027年1月8日16点前归还钥匙。",
    ])
    items = parse_notice_by_rules(text).items
    assert len(items) == 2
    assert "联系方式" in items[0].text and "私发给我" in items[0].text
    assert [i.deadline_hint.isoformat() if i.deadline_hint else None for i in items] == [
        "2027-01-05T18:00:00+08:00", "2027-01-08T16:00:00+08:00"]


def test_pasted_prose_keeps_real_boundaries():
    from apps.deskpet.backend.notice_actions import normalize_pasted_prose
    for boundary in ["\n\n", "\n1. ", "\n请", "\n- ", "\n提交"]:
        text = "介绍一下活动细节，交通方式及集合时间均由班长另行通知，之前的方案仅供参考" + boundary + "上传统计表，截止时间等老师另行通知，不用提前整理其他资料。"
        assert normalize_pasted_prose(text) == text
    text = "明天六点我下课。\n\n你下课前请提交反馈表。"
    assert all(item.deadline_hint is None for item in parse_notice_by_rules(text).items)


@pytest.mark.parametrize("separator", ["\n", "\r\n", ""])
def test_paste_wrapped_event_does_not_cross_to_next_task(separator):
    text = separator.join([
        "通知日期：2027年3月1日。明天下午五点我下课，一出教室就",
        "会把清单交给教务处。你把联系方式补全，赶在我下课前私发给我。",
        "请领取资料。",
    ])
    items = parse_notice_by_rules(text).items
    assert len(items) == 2
    assert items[0].deadline_hint.isoformat() == "2027-03-02T17:00:00+08:00"
    assert "领取资料" in items[1].text and items[1].deadline_hint is None
