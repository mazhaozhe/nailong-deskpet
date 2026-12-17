"""Cross-layer A2 regressions. All cases are synthetic, with no cloud transport."""
import asyncio
from datetime import date, datetime
from types import SimpleNamespace

import pytest

from apps.deskpet.backend import chat_delivery_v3 as delivery
from apps.deskpet.backend import chat_memory, chat_preferences, chat_story, cost, llm
from apps.deskpet.backend import notice_model as model
from apps.deskpet.backend.notice_contracts_v3 import DocumentCandidate, SourceCalendar
from apps.deskpet.backend.prompts.free_chat import VisibleReply


@pytest.mark.parametrize("damaged", [
    b"{", b"[]", b'{"entries": {}}', b'{"entries":[{"date":"2031-01-01","cost_yuan":-1}]}',
    b'{"entries":[{"cost_yuan":null}]}', b'{"entries":[null]}',
])
def test_bad_bill_cannot_be_reset_by_next_call(tmp_path, monkeypatch, damaged):
    ledger = tmp_path / "isolated.json"
    ledger.write_bytes(damaged)
    monkeypatch.setattr(cost, "_log_path", lambda: ledger)
    assert cost.blocked_reason(None)
    with pytest.raises(cost.LedgerError):
        cost.record_usage("test", "synthetic", None, None)
    assert ledger.read_bytes() == damaged


def test_waiting_transport_observes_first_settlement(tmp_path, monkeypatch):
    monkeypatch.setattr(cost, "_log_path", lambda: tmp_path / "meter.json")
    sent = []

    async def run():
        async def one():
            async with cost.transmission():
                if cost.blocked_reason(0.01):
                    return
                sent.append(1)
                await asyncio.sleep(0)
                cost.record_usage("test", "synthetic", {"input_tokens": 10000, "output_tokens": 1},
                                  {"input_per_mtok": 1, "output_per_mtok": 2})
        await asyncio.gather(one(), one())

    asyncio.run(run())
    assert sent == [1]


@pytest.mark.parametrize("value,finish,allowed", [
    ("折一只小船，放到灯影里试试。", "stop", True),
    ('{"reply": "不完整', "stop", False),
    ("没说完", "length", False),
    ("<think>不可见</think>答复", "stop", False),
])
def test_recover_visible_answer_only(value, finish, allowed):
    msg = SimpleNamespace(content=value, response_metadata={"finish_reason": finish})
    result = llm._recover_structure({"raw": msg}, VisibleReply)
    assert bool(result) == allowed
    assert llm._recover_structure({"raw": msg}, model.FirstPass) is None
    if allowed:
        assert result.reply == value


def test_reset_cache_belongs_to_one_session(monkeypatch):
    a = ("u", "agent", "a", "fp1", "red")
    b = ("u", "agent", "b", "fp2", "blue")
    monkeypatch.setattr(delivery, "_answers", {a: 1, b: 2})
    delivery.forget("u", "agent", "red")
    assert delivery._answers == {b: 2}


def test_address_does_not_change_ordinal_or_preference_authority():
    assert chat_memory._ordinal_request("请告诉我清单里的第3条是什么？", False)
    assert not chat_memory._ordinal_request("她的清单里的第3条是什么？", False)
    assert chat_preferences._command("不要联网，查一下我的本机偏好")[0] == "query"
    assert chat_preferences._command("不要联网，我的本机偏好")[0] != "query"
    assert chat_preferences._command("不要联网，别说我的本机偏好")[0] != "query"


def test_setting_is_not_a_quoted_instruction():
    state = "place:海狸"
    assert chat_story.story_turn("主角改为海鸥", state)[1] == "place:海鸥"
    assert chat_story.story_turn("主角说：主角改为海鸥", state)[1] == state


def source(text):
    return DocumentCandidate("b", text, "other", "纸张", text, parent="b")


BASE = SourceCalendar(date(2031, 8, 7), "published")


def event_row(title, *, actor="我", extra=""):
    stamp = f"{actor}明天下午四点离场。"
    act = "请在我离场前把8份图册交到二楼。"
    text = stamp + act + extra
    action = model.Action(
        text=title, action_evidence=act, evidence_ids=["b"], time_role="deadline",
        time_evidence=stamp + "请在我离场前", deadline="2031-08-08T16:00:00+08:00",
        event_link={"actor": "我", "event": "离场", "relation": "before"},
        citations=[{"role": role, "quote": value, "id": "b"} for role, value in
                   (("action", act), ("relation", "在我离场前"), ("time", stamp))],
    )
    return model._project([action], [source(text)], BASE, 1)


def test_dates_do_not_erase_an_equal_business_number():
    row, = event_row("在我2031-08-08 16:00离场前把8份图册交到二楼")
    assert row.deadline == datetime.fromisoformat("2031-08-08T16:00:00+08:00")
    assert "2031" not in row.candidate.text and "8份图册" in row.candidate.text
    assert not event_row("在我2031-08-08 16:00离场前把16份图册交到二楼", extra="其他人取16份图册。")
    assert not event_row("把8箱图册交到二楼")
    assert not event_row("把编号2031-08-08的8份图册交到二楼")


def test_other_person_or_retiming_cannot_start_a_reminder():
    for values in ({"actor": "他"}, {"extra": "离场改到晚上七点。"}):
        row, = event_row("把8份图册交到二楼", **values)
        assert row.deadline is None and row.needs_review


def test_date_only_remains_soft_and_not_part_of_title():
    raw = "请在明天之前领取书签。"
    task = model.Action(text="明天（2031-08-08）之前领取书签", action_evidence=raw,
                        evidence_ids=["b"], time_hint="明天之前", time_evidence=raw,
                        citations=[{"role": "time", "id": "b", "quote": "明天之前"}])
    row, = model._project([task], [source(raw)], BASE, 1)
    assert row.time_hint == "2031-08-08 之前" and row.deadline is None
    assert "2031" not in row.candidate.text


def test_manual_add_receipt_binds_one_request_not_a_title(tmp_path):
    import sqlite3
    from apps.deskpet.backend import storage

    db = tmp_path / "manual.db"
    fields = dict(title="寄出草图", source="manual", deadline=None, gap="")
    conn = sqlite3.connect(db)
    conn.row_factory = sqlite3.Row
    try:
        storage.init_schema(conn)
        saved = storage.create_todo(conn, "fictional", request_id="op1", **fields)
    finally:
        conn.close()
    conn = sqlite3.connect(db)
    conn.row_factory = sqlite3.Row
    try:
        storage.init_schema(conn)
        assert storage.create_todo(conn, "fictional", request_id="op1", **fields).id == saved.id
        with pytest.raises(storage.ConfirmationConflict):
            storage.create_todo(conn, "fictional", request_id="op1", **{**fields, "gap": "改动"})
        assert storage.create_todo(conn, "fictional", request_id="op2", **fields).id != saved.id
        assert len(storage.list_todos(conn, "fictional")) == 2
    finally:
        conn.close()


def test_structured_export_preserves_special_characters(tmp_path):
    from docx import Document
    from apps.deskpet.backend.docx_gen import write_checklist
    from apps.deskpet.backend.models import TodoStatus

    path = tmp_path / "record.docx"
    title = "交**手稿**\n# 不要改成标题"
    task = SimpleNamespace(title=title, status=TodoStatus.PENDING, time_hint="明早",
                           deadline=None, gap="* 文本\n---")
    with path.open("wb") as stream:
        write_checklist(stream, "清单", [task])
    paragraphs = Document(path).paragraphs
    assert [p.text for p in paragraphs] == ["清单", "□ " + title, "时间备注：明早", "还差：* 文本\n---"]


def test_prior_review_context_is_not_a_fixed_suffix():
    rows = []
    for i in range(36):
        title = "复核蓝绿色装订单" if i == 0 else f"归档样品记录第{i}期"
        item = source(title)
        rows.append(model.ReviewedCandidate(item, (item,), None, False, False, model_id=f"m1.{i}"))
    batch = [source("更正。蓝绿色装订单不需复核了。")]
    carry = model._carry(rows, batch)
    assert "m1.0" in carry and len(carry) <= 24
    change = model.EarlierChange(previous_id="m1.0", evidence_id="b", quote=batch[0].text, subject="蓝绿色装订单")
    assert model._earlier_changes([change], carry, batch, [], rows) == {"m1.0"}
    assert model._earlier_changes([change], carry, batch, [], rows + [rows[0]]) is None


@pytest.mark.parametrize("actor,expected", [("我", True), ("他", False), ("杨老师", False)])
def test_local_event_requires_matching_actors(actor, expected):
    from apps.deskpet.backend import notice_rules
    action = "请在我闭馆前把两袋旧票送到西门"
    text = f"{actor}明天下午五点闭馆。{action}。"
    due, _ = notice_rules._local_event_order(text, action, BASE.day)
    assert due == (datetime.fromisoformat("2031-08-08T17:00:00+08:00") if expected else None)
    assert notice_rules._local_event_order(text + "闭馆改到晚上。", action, BASE.day)[0] is None


def test_local_disposition_uses_exact_object_and_recipient():
    from apps.deskpet.backend.notice_document_service import _bundle_changes
    records = SimpleNamespace(conflicts=set(), timing_changes={})
    old = [source(f"把灯罩交到{place}") for place in ("书房", "北门")]
    tasks = [model.ReviewedCandidate(obj, (obj,), None, False, False) for obj in old]
    revoke = source("更正：取消向书房提交灯罩。")
    restore = source("恢复向书房提交灯罩。")
    assert _bundle_changes(tasks, old + [revoke], records, {}, []) == tasks[1:]
    assert len(_bundle_changes(tasks, old + [revoke, restore], records, {}, [])) == 2
    ambiguous = _bundle_changes(tasks + tasks[:1], old + [revoke], records, {}, [])
    assert len(ambiguous) == 3 and ambiguous[0].needs_review


def test_quoted_request_and_a_direct_request_get_separate_scope():
    history = [{"role": "user", "content": "本地材料", "private": True},
               {"role": "assistant", "content": "本地回复", "private": True}]
    line = "「列出我的待办」是台词。"
    assert chat_memory.current_turn(line, history, []).scope == ""
    turn = chat_memory.current_turn(line + "看看我的待办", history, [])
    assert turn.scope == "list" and not turn.previous and not turn.history
    assert chat_memory.current_turn("如果我说看看我的待办，会怎样？", [], []).scope == ""


def test_retracted_turn_does_not_reappear_in_model_or_excerpts():
    session = chat_memory.ChatSessionMemory()
    for line in ["我喜欢篆刻。", "我喜欢漂流。", "这只是举例。"]:
        session.append_exchange("u", "s", line, "好呀" + line)
    visible = chat_memory.model_history(session.history("u", "s"))
    assert "漂流" not in str(visible) and "篆刻" in str(visible)


def test_reset_removes_only_requested_agent_checkpoint(monkeypatch):
    from apps.deskpet.backend import agent_runtime
    runtime = agent_runtime.AgentRuntime()
    thread = runtime.thread_key("u", "scene")
    neighbour = runtime.thread_key("u", "music")
    cleared = []
    monkeypatch.setattr(runtime, "_agent", SimpleNamespace(
        checkpointer=SimpleNamespace(delete_thread=cleared.append)))
    runtime.invalidate("u", "scene")
    assert thread in cleared and neighbour not in cleared
    assert runtime.thread_key("u", "music") == neighbour


def test_same_receipt_without_id_is_not_two_provider_responses(monkeypatch, tmp_path):
    from apps.deskpet.backend import agent_runtime
    monkeypatch.setattr(cost, "_log_path", lambda: tmp_path / "isolated.json")
    rt = agent_runtime.AgentRuntime()
    def response():
        return SimpleNamespace(response_metadata={}, usage_metadata={"input_tokens": 16, "output_tokens": 4})
    first = response()
    rt._record_message_costs([first])
    rt._record_message_costs([first, response()])
    assert cost.today_calls() == 2


def test_order_revisions_survive_exchange_storage_and_summary():
    from apps.deskpet.backend import chat_rules
    session = chat_memory.ChatSessionMemory()
    for line in ["第一段是木琴，第二段是长笛，第三段是合唱。", "只把第二段从长笛改成手鼓。"]:
        session.append_exchange("u", "s", line, "收到")
    for gap in (0, 8):
        for _ in range(gap):
            session.append_exchange("u", "s", "雨停了", "嗯")
        for query, answer in [("第一段呢？", "木琴"), ("第二段呢？", "手鼓"), ("第三段呢？", "合唱")]:
            turn = chat_memory.current_turn(query, session.history("u", "s"), session.topic("u", "s", query))
            reply = chat_rules.fallback_reply(query, chat_memory.MemoryFacts(), history=turn.user_turns).reply
            assert answer in reply and "长笛" not in reply
            assert not session.topic("u", "elsewhere", query)


def test_distribution_includes_only_project_catalog_and_config_modules():
    import json
    from pathlib import Path
    desktop = Path(__file__).resolve().parents[2] / "apps/deskpet/desktop"
    spec = json.loads((desktop / "package.json").read_text(encoding="utf8"))
    resources = next(entry for entry in spec["build"]["extraResources"] if entry["to"] == "approot")
    assert {s for s in resources["filter"] if s.startswith("config/")} == {
        "config/__init__.py", "config/settings.py", "config/models.json",
    }
