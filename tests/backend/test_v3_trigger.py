"""Synthetic pairs. Keep the actor, triggering event and object scope independent."""
import pytest

from apps.deskpet.backend.notice_rules import parse_notice_by_rules


@pytest.mark.parametrize("prefix,trigger", [
    ("你等指挥说‘换场’再", "等指挥说‘换场’"),
    ("等指挥说‘换场’，你再", "等指挥说‘换场’"),
    ("请等绿灯亮起后再", "等绿灯亮起后"),
    ("你只有在出口没人时才", "只有在出口没人时"),
    ("如果当天不下雨，你再", "如果当天不下雨"),
])
def test_event_gates_only_the_readers_action(prefix, trigger):
    body = "把木架挪到帘子后面，不必等第二次通知，也别动上面的卡片"
    rows = parse_notice_by_rules(prefix + body + "。").items
    assert len(rows) == 1
    row, = rows
    assert body in row.text and trigger in (row.time_hint or "")
    assert not row.deadline_hint
    assert "挪到" in row.action_evidence


@pytest.mark.parametrize("source", [
    "她等指挥说‘换场’再把木架挪到帘子后面。",
    "你等指挥说‘换场’再把木架挪到帘子后面吗？",
    "你等指挥说‘换场’再把木架挪到帘子后面。取消这件事。",
    "不必等绿灯亮起后再把木架挪到帘子后面。",
    "示例：你等指挥说‘换场’再把木架挪到帘子后面。",
    "我听到她说你等绿灯亮起再把木架挪到帘子后面。",
    "等指挥说‘换场’，他再把木架挪到帘子后面。",
    "等绿灯亮起他再把木架挪到帘子后面。",
    "你等灯亮了让同事再把木架挪到帘子后面。",
    "你等绿灯亮起后再把木架挪到帘子后面？",
    "你等绿灯亮起后再把木架挪到帘子后面，这件事作废。",
    "你等绿灯亮起后再把木架挪到帘子后面。算了，这件事不用做了。",
    "你等绿灯亮起后再把木架挪到帘子后面，已经做完了。",
    "请把木架移到棚外。取消把木架移到棚外。",
])
def test_non_orders_and_withdrawals(source):
    assert not parse_notice_by_rules(source).items


def test_negation_scoped_to_attachment_does_not_cancel_main_action():
    source = "请等绿灯亮起后再把木架挪到帘子后面，不用挪旁边的小凳。"
    row, = parse_notice_by_rules(source).items
    assert "不用挪旁边的小凳" in row.text and "绿灯亮起" in row.time_hint


@pytest.mark.parametrize("other", [
    "示例：把画架挪到东厅。", "昨天的晚会取消。", "撤回上传旧表的要求。",
    "请把画架挪到东厅。取消把画架挪到东厅。",
])
@pytest.mark.parametrize("before", [True, False])
def test_unrelated_example_or_change_does_not_mask_task(other, before):
    request = "请把灰色门垫挪到西侧走廊，留一条过道。"
    rows = parse_notice_by_rules(other+request if before else request+other).items
    assert len(rows) == 1 and "灰色门垫" in rows[0].text and "留一条过道" in rows[0].text, rows


@pytest.mark.parametrize("close", ["刚才撤回了", "后来取消了", "这件事取消了", "刚才那条作废", "取消这件事"])
def test_anaphoric_withdrawal_applies_to_the_adjacent_action_only(close):
    text = "请把板凳挪到树荫下。把彩旗系在门把手上。" + close + "。"
    row, = parse_notice_by_rules(text).items
    assert "板凳" in row.text


def test_separate_subject_is_not_an_anaphoric_withdrawal():
    text = "请把板凳挪到树荫下。上周讨论过的参观活动后来取消了。"
    row, = parse_notice_by_rules(text).items
    assert "板凳" in row.text



@pytest.mark.parametrize("source", ["paste", "doc", "ocr"])
@pytest.mark.parametrize("condition", ["核对完名册后", "完成布置之后", "点清工具以后"])
def test_prerequisite_survives_rule_projection(tmp_path, monkeypatch, source, condition):
    from apps.deskpet.backend import notice_actions as actions, notice_document_service as svc
    from apps.deskpet.backend import model_counter, settings
    from datetime import datetime

    monkeypatch.setenv("DESKPET_DATA_DIR", str(tmp_path))
    settings.set_switch(settings.SWITCH_OFF)
    assert settings.get_switch() == "off"
    gateway = svc.notice_model.gateway
    for name in ("_key_present", "_ensure_model"):
        monkeypatch.setattr(gateway, name, lambda *a, **kw: pytest.fail("provider access"))
    before = model_counter.total()
    body = condition + "，请把校样送到排版室。"
    blocks = []
    svc._append_block(blocks, body, {"paste":"粘贴文本", "doc":"段落 7", "ocr":"图片 2"}[source],
                      ocr=source == "ocr")
    print(source, actions.normalize_pasted_prose(body), actions.find_actions(body))
    print("local", [(row.text, row.time_hint) for row in parse_notice_by_rules(body).items])
    with pytest.raises(StopIteration) as done:
        svc._finish_notice(blocks, "standard", False, [], {}, paste=source == "paste",
                           received_at=datetime.fromisoformat("2030-08-09T12:00:00+08:00")).send(None)
    result = done.value.value
    assert result.mode == "rules" and model_counter.total() == before
    row, = result.data.items
    print("project", row.text, row.time_hint, row.action_evidence)
    assert "校样送到排版室" in row.text and condition in row.text + (row.time_hint or "")
    assert not row.deadline_hint and condition in row.action_evidence
    if source == "ocr":
        assert row.needs_review


@pytest.mark.parametrize("tail", [
    "联络员会把校样送到排版室", "不用把校样送到排版室", "请把校样送到排版室。取消这件事",
    "已经把校样送到排版室了", "请把校样送到排版室吗？",
])
def test_prerequisite_is_not_itself_an_assignment(tail):
    assert not parse_notice_by_rules("核对完名册后，" + tail + "。").items



@pytest.mark.parametrize("verb", ["提交签收单", "上传巡检记录", "请把灯笼挂在窗边"])
def test_a_bare_instruction_also_keeps_its_prerequisite_but_not_on_a_sibling(verb):
    rows = parse_notice_by_rules(f"检查完设备后，{verb}，另请把钥匙交给值班员。").items
    print([row.text for row in rows])
    assert len(rows) == 2
    assert "检查完设备后" in rows[0].text and verb.removeprefix("请") in rows[0].text
    assert "检查完设备后" not in rows[1].text and "钥匙" in rows[1].text


@pytest.mark.parametrize("prefix", ["查完清单后", "检查完设备后", "交接之后"])
def test_condition_does_not_turn_a_report_or_decline_into_a_directive(prefix):
    for tail in ("对方已经提交了档案", "库管负责上传照片", "请不要上传档案", "请把校样送到排版室？"):
        assert not parse_notice_by_rules(prefix + "，" + tail).items, tail



@pytest.mark.parametrize("limit", ["不要碰印章", "不用拆开外包装"])
def test_dependent_task_keeps_a_local_restriction(limit):
    source = "清点完道具后，请把盒子放在窗边，" + limit
    rows = parse_notice_by_rules(source + "。").items
    print([row.text for row in rows])
    row, = rows
    assert "清点完道具后" in row.text and "把盒子放在窗边" in row.text and limit in row.text
    assert not row.deadline_hint



@pytest.mark.parametrize("heading", ["提交日期变更", "领取时间调整", "交接时段更正", "归还时间变更", "上传时间修订"])
def test_change_heading_alone_does_not_assign_work(heading):
    from apps.deskpet.backend import notice_actions as actions
    print(heading, actions.find_actions(heading))
    assert not parse_notice_by_rules(heading).items
    rows = parse_notice_by_rules(heading + "\n请把白色信袋交给值班员。").items
    row, = rows
    assert "白色信袋" in row.text and heading not in row.text
    assert not row.deadline_hint


@pytest.mark.parametrize("command", ["请提交日期变更申请表", "请上传时间修订说明", "请领取时间调整通知单"])
def test_explicit_delivery_of_change_document_remains_actionable(command):
    row, = parse_notice_by_rules(command + "。").items
    assert command.removeprefix("请") in row.text



def test_heading_on_a_new_page_is_not_a_second_assignment(tmp_path, monkeypatch):
    from apps.deskpet.backend import notice_document_service as service, settings
    from datetime import datetime

    monkeypatch.setenv("DESKPET_DATA_DIR", str(tmp_path))
    settings.set_switch(settings.SWITCH_OFF)
    gateway = service.notice_model.gateway
    for name in ("_key_present", "_ensure_model"):
        monkeypatch.setattr(gateway, name, lambda *a, **kw: pytest.fail("provider access"))
    blocks = []
    service._append_block(blocks, "请把白色信袋交给值班员。", "文件 · 第1页")
    service._append_block(blocks, "提交日期变更", "文件 · 第2页")
    with pytest.raises(StopIteration) as done:
        service._finish_notice(blocks, "standard", False, [], {},
                               received_at=datetime.fromisoformat("2030-08-09T12:00:00+08:00")).send(None)
    response = done.value.value
    print(response.mode, [(r.text, r.source) for r in response.data.items])
    assert response.mode == "rules"
    row, = response.data.items
    assert row.source == blocks[0].source and not row.deadline_hint and "信袋" in row.text

