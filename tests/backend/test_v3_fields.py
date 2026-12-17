"""Closed work forms using invented activities, without an action dictionary."""
import pytest

from apps.deskpet.backend.notice_rules import parse_notice_by_rules


def parse(text):
    return parse_notice_by_rules("通知日期2033年4月7日。\n" + text).items


@pytest.mark.parametrize("separator", ["\t", " | ", " "])
@pytest.mark.parametrize("reorder", [False, True])
def test_named_table(separator, reorder):
    order = [2, 0, 1, 3] if reorder else range(4)
    def row(*cells):
        return separator.join(cells[i] for i in order)
    lines = [row("组别", "经办人", "动作", "执行时段"),
             row("海盐", "你", "青藤绕成四圈", "明天 08:40"),
             row("秋葵", "同事", "请交回登记表", "明早"),
             row("落日", "你", "青藤绕成四圈", "后天下午")]
    items = parse("\n".join(lines))
    assert [r.text for r in items] == ["海盐 青藤绕成四圈", "落日 青藤绕成四圈"]
    assert [r.action_evidence for r in items] == [lines[1], lines[-1]]
    assert all(r.deadline_hint is None for r in items)
    assert "08:40" in items[0].time_hint and "下午" in items[1].time_hint


def test_row_identity_and_local_limit():
    rows = parse("编号\t经办\t工作内容\t时间\n"
                 "07\t你\t松枝编成花环\t无指定时间\n"
                 "70\t同事\t丝带编成花环\t今晚\n"
                 "补充：07 仅用新枝，不要喷漆。")
    item, = rows
    assert "07" in item.text and "松枝编成花环" in item.text
    assert "仅用新枝" in item.text and "不要喷漆" in item.text
    assert not item.time_hint and not item.deadline_hint


@pytest.mark.parametrize("sep", [" = ", "："])
def test_vertical_form_keeps_limit_and_location(sep):
    fields = [("办理人","你"),("工作内容","黏土搓成圆珠"),("地点","三号桌"),
              ("安排","明天下午"),("说明","不要混入红色"),("另项","已作废")]
    row, = parse("\n".join(k+sep+v for k,v in fields))
    assert "黏土搓成圆珠" in row.text and "三号桌" in row.text and "不要混入红色" in row.text
    assert "作废" not in row.text and "下午" in row.time_hint and not row.deadline_hint


@pytest.mark.parametrize("owner,body", [("你","已取消"),("你","不需再次提交登记表"),("小许","请提交明细")])
def test_inactive_or_unassigned(owner, body):
    assert not parse(f"编号\t经办\t动作\t时段\n15\t{owner}\t{body}\t明早")


def test_unrelated_following_request_is_not_a_row():
    row, = parse("编号\t经办\t动作\t时段\n15\t小许\t收好镜片\t明早\n请提交日记。")
    assert "提交日记" in row.text


def test_table_is_only_an_example():
    assert not parse("以下为示例\n编号\t经办\t动作\t时间\n08\t你\t银片压成浅盘\t明晚")


def test_run_in_pdf_caption_does_not_change_column_count():
    rows = parse("交接班分工，2033 年 4 月 7 日组别 办理人 任务 执行时间\n"
                 "春 你 果枝剪成小段 明天 09:40\n夏 同事 请交回纸箱 明晚")
    row, = rows
    assert row.text == "春 果枝剪成小段" and "09:40" in row.time_hint
    assert row.deadline_hint is None


def test_negative_tail_is_a_constraint_on_a_positive_action():
    row, = parse("编号 | 执行人 | 条目 | 安排\n"
                 "Z8 | 你 | 浅色玻璃珠分装两袋，不用封口 | 明早")
    assert "浅色玻璃珠分装两袋，不用封口" in row.text


def test_revision_with_ambiguous_id_does_not_attach_to_both_objects():
    rows = parse("序号\t负责人\t任务\t安排\n"
                 "04\t你\t蓝纸对折两次\t明早\n04\t你\t红纸折成三角\t明晚\n"
                 "说明：04 只用亮面。")
    assert len(rows) == 2 and all("只用亮面" not in r.text and r.needs_review for r in rows)


@pytest.mark.parametrize("mine_first", [True, False])
def test_equal_vertical_values_do_not_alias(mine_first):
    mine = "经办人：你\n任务：刷一层清漆\n安排：明早"
    other = "经办人：小童\n任务：刷一层清漆\n安排：今晚"
    row, = parse("\n\n".join((mine, other) if mine_first else (other, mine)))
    assert "刷一层清漆" in row.text and "早" in row.time_hint


def test_explicit_retirement_is_not_a_limit():
    assert not parse("编号 | 执行人 | 任务 | 备注\n57 | 你 | 拍摄海面 | 此项已取消")


def test_reordered_date_and_true_cutoff():
    row, = parse("工作内容\t编号\t执行人\t截止时间\n补齐云图\t03\t你\t明天 17:05")
    assert str(row.deadline_hint).startswith("2033-04-08 17:05")


def test_addendum_can_withdraw_exactly_one_assignment():
    row, = parse("编号 | 办理人 | 工作内容 | 地点\n"
                 "01 | 你 | 补全经纬度 | 观测站\n10 | 你 | 补全风速 | 海面站\n"
                 "补充：01 已取消。")
    assert "10" in row.text and "风速" in row.text


def test_task_qualified_by_local_exception_remains_visible():
    row, = parse("编号 | 办理人 | 工作内容 | 地点\n"
                 "01 | 你 | 补全经纬度 | 观测站\n补充：01 旧表已取消，只填新表。")
    assert "补全经纬度" in row.text and "只填新表" in row.text


def test_pending_status_keeps_a_foreign_request_out():
    assert not parse("编号\t经办人\t动作\t状态\n07\t同事\t请给我发送地图\t待执行")


def test_other_party_with_an_unrelated_field_cannot_leak():
    assert not parse("经办人：同事\n来源：观测站\n任务：请给我发送地图\n安排：明天")


def test_two_column_order_and_timing_are_independent():
    row, = parse("任务\t经办人\n黄铜片打磨至平整\t你\n请发送地图\t同事")
    assert "黄铜片" in row.text and "地图" not in row.text


@pytest.mark.parametrize("reverse", [False, True])
@pytest.mark.parametrize("prefix", ["", "交班轮值，2033 年 3 月 6 日"])
@pytest.mark.parametrize("timing", ["明天 07:25", "明天上午"])
def test_first_row_through_document_projection(prefix, reverse, timing):
    from datetime import datetime
    from apps.deskpet.backend import notice_actions as actions, notice_document_service as svc
    from apps.deskpet.backend.notice_records import assignment_fields
    rows = [f"甲 你 取顶层花盆送往温室 {timing}", "乙 你 将标签系在把手上 明天下午"]
    if reverse:
        rows.reverse()
    text = "\n".join([prefix+"组 经办 动作 生效时段", *rows, "丙 同事 请提交照片 明天 08:45",
                      "时段表示安排，各组按顺序到场，不是硬性提交截止。"])
    assert all(assignment_fields(text)[row][0] for row in rows)
    normalized = actions.normalize_pasted_prose(text)
    assert all(row in normalized.splitlines() for row in rows), normalized
    sentences = list(actions._prepared_sentences(normalized))
    assert all(row in sentences for row in rows), sentences
    assert [r.evidence for r in actions.find_actions(text)] == rows
    blocks = []
    svc._append_block(blocks, text, "第 1 页")
    with pytest.raises(StopIteration) as end:
        svc._finish_notice(blocks, "agent", False, [], {},
                           received_at=datetime.fromisoformat("2033-03-06T08:00:00+08:00")).send(None)
    cards = end.value.value.data.items
    assert [r.action_evidence for r in cards] == rows
    assert all(not r.deadline_hint and r.time_hint for r in cards)
    assert timing.split()[-1].removeprefix("明天") in cards[int(reverse)].time_hint

