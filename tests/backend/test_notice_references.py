"""Check reference binding using source text and local extraction only."""
import pytest

from apps.deskpet.backend.notice_actions import NoticeEvidence
from apps.deskpet.backend.notice_rules import parse_notice_by_rules


CHOICE = "服务台那两样，你帮我取个蓝夹子吧。哎，手滑选错了！蓝夹子和红夹子里只取后者，两个就够了。"
TEAM = """【你是青竹】
组长：青竹、松叶，各自把自己负责的项目的进度表交给赵老师。青竹管东区，松叶管西区。
松叶：西区的我在2028年2月18日12点前交。
组长：青竹，你那份最迟2028年2月19日9点半交。"""


def items(src):
    return parse_notice_by_rules(src).items


@pytest.mark.parametrize("ref,subject,excluded", [("前者", "蓝夹子", "红夹子"), ("后者", "红夹子", "蓝夹子")])
def test_selection_replaces_object_and_count(ref, subject, excluded):
    src = CHOICE.replace("后者", ref)
    row, = items(src)
    assert all(x in row.text for x in ("服务台", "帮我", "取", "两个", subject))
    assert excluded not in row.text and row.deadline_hint is None
    evidence = NoticeEvidence(src)
    quote = src.split("！")[1]
    assert evidence.resolve_action(quote, "帮我到服务台取两个" + subject)
    for wrong in ("取两个" + excluded, "取三个" + subject, "去北门取两个" + subject, "帮他取两个" + subject):
        assert not evidence.resolve_action(quote, wrong)


def test_selected_object_is_not_live_after_cancellation():
    assert not items(CHOICE + "算了，两样都不用取了。")
    assert not items("以下是示例：" + CHOICE)
    assert not items(CHOICE.replace("你帮我", "小张帮我"))


@pytest.mark.parametrize("name,project,other", [("青竹", "东区", "西区"), ("松叶", "西区", "东区")])
def test_group_instruction_is_joined_to_reader(name, project, other):
    src = TEAM.replace("青竹", "TEMP").replace("松叶", "青竹").replace("TEMP", "松叶") if name == "松叶" else TEAM
    if name == "松叶":
        src = src.replace("东区", "TEMP").replace("西区", "东区").replace("TEMP", "西区")
    row, = items(src)
    assert all(x in row.text for x in [project, "进度表", "交给赵老师"]) and other not in row.text
    assert row.deadline_hint.isoformat() == "2028-02-19T09:30:00+08:00"
    ev = NoticeEvidence(src)
    for quote in ("各自把自己负责的项目的进度表交给赵老师", name+"管"+project, "你那份最迟2028年2月19日9点半交"):
        resolved = ev.resolve_action(quote, f"把{project}的进度表交给赵老师")
        assert resolved
        assert not list(ev.time_contexts("2028年2月18日12点", resolved))
        assert list(ev.time_contexts("2028年2月19日9点半", resolved))
        assert not ev.resolve_action(quote, f"把{other}的进度表交给赵老师")
        assert not ev.resolve_action(quote, f"把{project}的进度表交给周老师")


def test_other_person_cannot_supply_a_time_or_a_matching_quote():
    src = TEAM.rsplit("\n", 1)[0]
    row, = items(src)
    assert "东区" in row.text and not row.deadline_hint
    ev = NoticeEvidence(src)
    assert not ev.resolve_action("松叶管西区", "把东区的进度表交给赵老师")


def test_an_independent_request_is_not_swallowed():
    assert any("押金" in row.text for row in items(CHOICE + "另外请退还押金。"))


def test_alternative_object_inherits_kind_and_destination():
    src = "画册有精装版和简装版。请把前者寄给设计部。更正，应该寄后者。设计部最迟在2028年2月15日11点20分收到。"
    row, = items(src)
    assert all(word in row.text for word in ("简装版", "画册", "寄给设计部"))
    assert row.deadline_hint.isoformat() == "2028-02-15T11:20:00+08:00"


def test_alternative_destination_does_not_change_quantity():
    src = "两处仓库：南门、北门。你把四箱书送去后者。更正，书归前者，数量不变。"
    row, = items(src)
    assert "四箱书" in row.text and "南门" in row.text and "北门" not in row.text
    assert not NoticeEvidence(src).resolve_action("书归前者", "把三箱书送去南门")


def test_recipient_specific_deadline():
    src = ("请把照片发给甲组，再把报告发给乙组。乙组最迟在2028年2月28日下午三点前收到。"
           "甲组比这个时间晚一天。")
    result = {row.text: row.deadline_hint.isoformat() for row in items(src)}
    assert result == {"把照片发给甲组": "2028-02-29T15:00:00+08:00", "把报告发给乙组": "2028-02-28T15:00:00+08:00"}


def test_reassigned_pair_keeps_shared_trigger_and_destination():
    src = ("【你是星云】\n组长：闭馆后，星云收钥匙，阿秋收胸牌，都交到办公室。\n"
           "组长：换好了，阿秋只管钥匙，星云只管胸牌。")
    row, = items(src)
    assert all(w in row.text for w in ("闭馆后", "收", "胸牌", "交到办公室"))
    assert "钥匙" not in row.text and not row.deadline_hint


@pytest.mark.parametrize("src", [
    TEAM.replace("你是青竹", "你是白云"),
    TEAM.replace("青竹管东区", "松叶管东区"),
    TEAM + "\n组长：青竹，这份取消。",
    TEAM.replace("青竹管东区", "青竹管西区"),
    "【你是白云】\n组长：闭馆后，青竹收钥匙，阿秋收胸牌，都交到办公室。交的地方和闭馆后再收的安排都不变。",
])
def test_unresolved_or_cancelled_assignments_never_create_deadline_only_cards(src):
    assert not items(src)
    assert not NoticeEvidence(src).resolve_action("你那份最迟2028年2月19日9点半交", "把东区的进度表交给赵老师")


def test_plural_cancel_and_ambiguous_ordinals():
    base = "画册有精装版和简装版。请把后者寄给设计部。"
    assert not items(base + "最后两版都不用寄了。")
    assert not items(base.replace("和简装版", "和简装版和电子版"))
    assert not items("示例：" + base)


def test_safe_context_words_can_surround_a_correction():
    src = "名片有中文版和英文版。请把后者发给前台。等等，我把顺序记反了，应该发前者。"
    e = NoticeEvidence(src)
    assert e.resolve_action("我把顺序记反了，应该发前者", "把中文版名片发给前台")
    assert not e.resolve_action("我把顺序记反了", "把中文版名片发给前台")
    assert not e.resolve_action("应该发前者", "把英文版名片发给前台")


def test_unchanged_person_is_a_valid_subject():
    e = NoticeEvidence(TEAM)
    quote = "各自把自己负责的项目的进度表交给赵老师"
    assert e.resolve_action(quote, "把你负责的东区进度表交给赵老师")
    assert not e.resolve_action(quote, "把松叶负责的东区进度表交给赵老师")


@pytest.mark.parametrize("header", ["你是青竹", "你的群昵称是青竹", "你在群里叫青竹", "你的群名片是青竹"])
def test_a_speakers_commitment_covers_their_following_delivery(header):
    src = f"【{header}】\n松子：画册我来做，2028年3月1日15点之前交到服务台。\n班长：青竹，请提交尺寸表。"
    tasks = items(src)
    assert len(tasks) == 1 and "尺寸表" in tasks[0].text and tasks[0].deadline_hint is None
    assert not NoticeEvidence(src).supports("交到服务台")


def test_explicit_new_addressee_overrides_speaker():
    src = "【你在群里叫青竹】\n松子：画册我来做，你把封面发给我。"
    row, = items(src)
    assert "封面" in row.text and "松子" in row.text


def test_assignment_whole_clause_requires_the_right_actor_and_object():
    src = ("【你是星云】\n组长：闭馆后，星云收钥匙，阿秋收胸牌，都交到办公室。\n"
           "组长：调整后，阿秋只管钥匙，星云只管胸牌。")
    evidence = NoticeEvidence(src)
    quote = "调整后，阿秋只管钥匙，星云只管胸牌。"
    assert evidence.resolve_action(quote, "闭馆后收胸牌，交到办公室")
    assert not evidence.resolve_action(quote, "闭馆后收钥匙，交到办公室")
    assert not evidence.resolve_action("阿秋只管钥匙", "闭馆后收胸牌，交到办公室")


def test_destination_synonyms_are_not_interchangeable_with_another_place():
    src = "两处仓库：南门、北门。你把四箱书送去后者。更正，书归前者，数量不变。"
    ev = NoticeEvidence(src)
    assert ev.resolve_action("更正，书归前者，数量不变", "把四箱书送到南门仓库")
    assert not ev.resolve_action("更正，书归前者，数量不变", "把四箱书送到北门仓库")
    assert not ev.resolve_action("更正，书归前者，数量不变", "把四箱书寄到南门仓库")


def test_no_cross_recipient_swap_with_partial_false_evidence():
    src = "画册有红版和蓝版。请把后者寄给设计部。刚才把次序说反了，应该寄前者，另一份留在原处不用动。"
    row, = items(src)
    assert "红版" in row.text and "蓝版" not in row.text
    assert not items(src + "取消寄送。")


@pytest.mark.parametrize("ref,delta,hours", [("前者", "推迟两小时", [11,9]), ("后者", "提前半小时", [9,8])])
def test_one_offset_is_local_to_a_single_item(ref, delta, hours):
    base = "请把两份材料都上传到共享盘的「证件」文件夹，顺序：正面照、背面照。原定截止是2028年6月3日9点。"
    src = base + f"只有{ref}{delta}。"
    tasks = items(src)
    assert len(tasks) == 2 and all("共享盘" in x.text and "证件" in x.text for x in tasks)
    assert [x.deadline_hint.hour for x in tasks] == hours
    assert tasks[1].deadline_hint.minute == (30 if ref == "后者" else 0)
    assert "正面照" in tasks[0].text and "背面照" in tasks[1].text
    e = NoticeEvidence(src)
    assert e.resolve_action("顺序：正面照、背面照", "把正面照上传到共享盘「证件」文件夹")
    assert not e.resolve_action("顺序：正面照、背面照", "把正面照上传到共享盘「简历」文件夹")


def test_multiple_edits_use_original_ordinals_at_midnight():
    src = ("请你把两份文件都上传到网盘，先列顺序：合同、明细。最初写的截止是2028年3月1日1点。"
           "有个调整，提前三个小时的只有后者，前者还是老时间。只有前者推迟一天。")
    assert [x.deadline_hint.isoformat() for x in items(src)] == ["2028-03-02T01:00:00+08:00", "2028-02-29T22:00:00+08:00"]


@pytest.mark.parametrize("swap", [False,True])
def test_recipient_requirements_follow_the_destination(swap):
    src = ("有两本画册，分别叫《春雨》和《秋风》。请把前者交给画室，后者还给图书馆。"
           + ("两本的去处对调一下。" if swap else "")
           + "图书馆要求2028年3月4日9点前归还，画室没催时间。")
    tasks = items(src)
    assert len(tasks) == 2
    early, free = sorted(tasks, key=lambda x: x.deadline_hint is None)
    assert "图书馆" in early.text and "画室" in free.text and not free.deadline_hint
    assert ("春雨" if swap else "秋风") in early.text and "画册" in early.text
    assert early.deadline_hint.hour == 9
    if swap:
        ev = NoticeEvidence(src)
        assert ev.resolve_action("两本的去处对调一下", "把《秋风》那本画册交给画室")
        assert not ev.resolve_action("两本的去处对调一下", "把《秋风》那本画册交给图书馆")


def test_unknown_or_duplicate_ordinals_cannot_activate_pair_resolution():
    from apps.deskpet.backend.notice_references import resolve_references
    src = "请把两份文件都上传到网盘，顺序：合同、明细。原定截止是2028年6月3日9点。只有后者提前两小时。"
    for bad in [src.replace("明细", "合同"), src.replace("合同", "合同、清单"), src + "合同取消。",
                src.replace("请把", "朋友把"), src + "请另交一份确认单。", src.replace("后者", "一份")]:
        assert not resolve_references(bad, "")


def test_addressed_assignment_is_bound_to_a_later_condition():
    src = ("【你的昵称是圆圆】\n领队：圆圆负责给东门挂三面红旗，西门的横幅由我挂。\n"
           "圆圆：旗还在路上。\n领队：那你等旗送到再挂，数量照旧。我挂横幅得赶在2028年1月4日9点前。")
    row, = items(src)
    assert all(word in row.text for word in ("东门", "挂", "三面红旗", "旗送到")) and row.deadline_hint is None
    evidence = NoticeEvidence(src)
    for wrong in ["给东门挂三面红旗", "等旗送到后给西门挂三面红旗", "等旗送到后给东门挂两面红旗"]:
        assert not evidence.resolve_action("圆圆负责给东门挂三面红旗", wrong)
    assert evidence.resolve_action("那你等旗送到再挂，数量照旧", "等旗送到后给东门挂三面红旗")
    assert not items(src.replace("你的昵称是圆圆", "你的昵称是星星"))


@pytest.mark.parametrize("unit", ["页","段"])
def test_consecutive_document_blocks_preserve_the_complete_instruction(unit):
    from apps.deskpet.backend.notice_document_service import DocumentCandidate, _local_items
    lines = ["报名单有精简版和完整版。", "请把后者发给办公室。", "更正，应该发前者。", "办公室最迟在2028年2月28日9点前收到。"]
    blocks = [DocumentCandidate(str(i), s, "other", f"第 {i} {unit}", s) for i,s in enumerate(lines,1)]
    row, = _local_items(blocks, {}, None)
    assert "精简版" in row.candidate.text and "完整版" not in row.candidate.text
    assert row.deadline.isoformat() == "2028-02-28T09:00:00+08:00"
    assert {s.source for s in row.sources} == {b.source for b in blocks}
    from dataclasses import replace
    for label in ("第 6 " + unit, "附录", "第 3 张 · 图片"):
        fragmented = blocks[:2] + [replace(blocks[2], source=label)] + blocks[3:]
        assert not _local_items(fragmented, {}, None)


def test_exact_receipt_quote_can_be_repeated_but_not_invented():
    text = "报名单有精简版和完整版。请把后者发给办公室。更正，应该发前者。办公室最迟在2028年2月28日9点前收到。"
    evidence = NoticeEvidence(text)
    action = "把精简版报名单发给办公室，办公室最迟在2028年2月28日9点前收到。"
    assert evidence.resolve_action("应该发前者", action)
    assert not evidence.resolve_action("应该发前者", action.replace("9点", "8点"))
    assert not evidence.resolve_action("应该发前者", action.replace("办公室", "文印室", 1))


def test_initial_instruction_can_anchor_only_the_final_selection():
    src = "书签有蓝版和金版。请把前者寄给美工组。更正，应该寄后者。美工组最迟在2028年4月4日9点前收到。"
    e = NoticeEvidence(src)
    initial = "请把前者寄给美工组。"
    assert e.resolve_action(initial, "把金版书签寄给美工组，美工组最迟2028年4月4日9点前收到")
    assert not e.resolve_action(initial, "把蓝版书签寄给美工组")
    assert not e.resolve_action(initial, "把金版书签寄给美工组，美工组最迟2028年4月4日8点前收到")


def test_explicit_reminder_can_use_an_unlisted_verb_with_exact_evidence():
    quote = "下班前记得把画室的灯关好"
    title = "下班前把画室的灯关好"
    ev = NoticeEvidence(quote + "，走廊的我已经关过了。")
    assert ev.resolve_action(quote, title)
    for wrong in ("下班前把走廊的灯关好", "把画室的灯关好", "下班前把画室的灯打开"):
        assert not ev.resolve_action(quote, wrong)
    for bad in ("示例：" + quote, "小张，" + quote, quote + "吗？", quote + "。这事取消了。", "如果停电，" + quote):
        assert not NoticeEvidence(bad).resolve_action(quote, title)


@pytest.mark.parametrize("when", ["离开前", "吃完饭后", "到家时"])
def test_condition_is_not_lost_when_citation_starts_at_action(when):
    action = "记得把阳台的衣服收好"
    title = when + action[2:]
    source = when + action + "，卧室的我已经收好了。"
    e = NoticeEvidence(source)
    assert e.resolve_action(action, title) == when + action
    assert not e.resolve_action(action, title[len(when):])
    assert not e.resolve_action(action, "明天" + title)
    assert not NoticeEvidence(source + "不用收了。").resolve_action(action, title)
    assert not NoticeEvidence("小林说" + source).resolve_action(action, title)
    row, = items(source)
    assert row.text == title and row.deadline_hint is None


@pytest.mark.parametrize("prefix", ["他到家后", "小杨回去时", "如果离开前", "示例", "上次出门前", "我出门前"])
def test_unknown_subject_cannot_become_local_instruction(prefix):
    assert not items(prefix + "记得把雨伞折好。")


@pytest.mark.parametrize("noun,quantity,kind", [("洗手液", "两瓶", "无香"), ("打印纸", "一包", "厚"), ("电池", "四节", "碱性")])
def test_implicit_purchase_keeps_object_beneficiary_and_independent_delivery(noun,quantity,kind):
    purchase = f"下班路上帮我买{quantity}{kind}的就好"
    delivery = "楼梯口那箱旧书麻烦你送到阅览室，箱子不用留"
    src = f"家里没{noun}了，{purchase}。另外，{delivery}。"
    first, second = items(src)
    assert all(s in first.text for s in ("下班路上", "帮我", noun, quantity, kind))
    assert all(s in second.text for s in ("楼梯口", "那箱旧书", "送到阅览室", "箱子不用留"))
    assert "下班" not in second.text and "阅览室" not in first.text
    e = NoticeEvidence(src)
    assert e.resolve_action(purchase, f"下班路上买{quantity}{kind}{noun}")
    for bad in [f"帮我买{quantity}{kind}{noun}", f"下班路上帮他买{quantity}{kind}{noun}", f"下班路上买三箱{kind}{noun}"]:
        assert not e.resolve_action(purchase, bad)
    assert not e.resolve_action(delivery, "把楼梯口那箱旧书送到仓库")


def test_cancelled_or_ambiguous_stock_never_supplies_an_object():
    from apps.deskpet.backend.notice_references import resolve_references
    for context in ("示例：家里没纸了", "家里没纸和笔了", "小王说家里没纸了", "家里没纸了吗"):
        assert not resolve_references(context + "，回家路上帮我买一包白的。", "")
    assert not items("家里没纸了，回家路上帮我买一包白的。算了，不用买了。")


def test_trigger_pronoun_needs_a_single_entity_and_preserves_quantity():
    src = "烘干机还在转呢。等它停了，你再帮我把里面的毛巾取三条出来，不用等我回来。"
    quote = "你再帮我把里面的毛巾取三条出来"
    title = "等烘干机停后，帮我把里面的毛巾取三条出来"
    e = NoticeEvidence(src)
    assert e.resolve_action(quote, title)
    for wrong in [title.replace("三", "四"), title.replace("烘干机", "洗衣机"), title.split("，")[1]]:
        assert not e.resolve_action(quote, wrong)
    row, = items(src)
    assert "烘干机" in row.text and "三条" in row.text and "帮我" in row.text
    assert not NoticeEvidence(src.replace("烘干机", "吹风机和烘干机")).resolve_action(quote, title)


def test_conditional_task_does_not_infect_unconditional_sibling():
    src = ("今晚你要是开车来，顺路把我放在你家的书带给我吧。"
           "另外，不管你怎么来，都请把借的工具还到办公室。")
    first, second = items(src)
    assert "开车" in first.text and "你家" in first.text and "带给我" in first.text
    assert "开车" not in second.text and "工具" in second.text and "办公室" in second.text
    e = NoticeEvidence(src)
    quote = "顺路把我放在你家的书带给我吧"
    assert e.resolve_action(quote, "今晚开车来时，把放在你家的书带给我")
    assert not e.resolve_action(quote, "今晚开车来时，把放在我家的书带给我")
    assert not e.resolve_action(quote, "把放在你家的书带给我")
    assert not e.resolve_action("都请把借的工具还到办公室", "开车来时把借的工具还到办公室")


def test_recipient_correction_does_not_destroy_a_verified_object():
    from apps.deskpet.backend.notice_actions import resolve_recipient
    quote = "请把它发给我，保留原格式"
    title = "把红色封面的登记表发给对方，保留原格式"
    src = "红色封面的登记表已经印好了。" + quote
    assert resolve_recipient(src, quote, title) == title.replace("对方", "我")
    assert resolve_recipient(src, quote, title.replace("对方", "对方公司")) == title.replace("对方", "对方公司")
    assert resolve_recipient("小李：" + src, quote, title) == title


def test_rephrasing_can_move_the_same_verb_but_not_change_it():
    q = "离开前记得把工作间的门锁好"
    ev = NoticeEvidence(q)
    assert ev.resolve_action(q, "离开前锁好工作间的门")
    assert not ev.resolve_action(q, "离开前打开工作间的门")
    assert not ev.resolve_action(q, "离开前锁好邻居的门")


def test_only_the_explicit_container_can_replace_inside():
    src = "洗碗机还在运行。等它停了，你再帮我把里面的餐具取两套出来。"
    q = "你再帮我把里面的餐具取两套出来"
    ev = NoticeEvidence(src)
    assert ev.resolve_action(q, "等洗碗机停后，帮对方把洗碗机里的餐具取两套出来")
    assert not ev.resolve_action(q, "等洗碗机停后，帮对方把冰箱里的餐具取两套出来")
    assert not ev.resolve_action(q, "等洗碗机停后，帮同学把洗碗机里的餐具取两套出来")


def test_verified_purpose_may_follow_pronominal_recipient():
    from apps.deskpet.backend.notice_actions import resolve_recipient
    q = "请把目录发给我。"
    src = "我想拿来做索引。" + q
    title = "把目录发给对方做索引"
    assert resolve_recipient(src,q,title) == "把目录发给我"
    assert resolve_recipient(src,q,"把目录发给对方做宣传") == "把目录发给对方做宣传"


@pytest.mark.parametrize("source", ["买之前记得把钱付了。", "上次有客人麻烦你送到门口。", "你要是去，家里没纸了，回家路上帮我买一包薄的。",
                                     "通知：下班前记得把灯关好。已经关了。", "两个人说等它停了，你再帮我把书取出来。"])
def test_unresolved_context_must_not_trigger_a_closed_binding(source):
    from apps.deskpet.backend.notice_references import resolve_references
    assert not resolve_references(source, "")


def test_review_window_requires_a_unique_direct_unrevoked_citation():
    from apps.deskpet.backend.notice_document_agent import reviewable_quote
    action = "箱子也麻烦你擦一下再晾干"
    assert reviewable_quote(action + "。", action, "擦箱子再晾干")
    for src in ("小王说：" + action, action + "。取消了。", "示例：" + action, action + "？", action + "。" + action, "他负责" + action):
        assert not reviewable_quote(src, action, "擦箱子再晾干")
    assert not reviewable_quote(action, action, "擦桌子")
    assert not reviewable_quote(action, action, "擦箱子再晾干，送给李老师")
    assert not reviewable_quote(action, action, "擦三个箱子再晾干")
