"""A1 source, event and revision contracts. Synthetic material only."""
from datetime import date, datetime
from types import SimpleNamespace

import pytest

from apps.deskpet.backend import notice_model as model, notice_document_service as service
from apps.deskpet.backend.notice_contracts_v3 import DocumentCandidate, SourceCalendar
from apps.deskpet.backend.notice_documents import _additional_text
from apps.deskpet.backend.notice_sources import Layer
from apps.deskpet.backend.llm import Outcome

BASE = SourceCalendar(date(2026, 12, 7), "published")


def block(text, key="1", source="第 1 页", **kw):
    return DocumentCandidate(key, text, "other", source, text, parent=key, **kw)


def test_physical_locations_survive_soft_wrap_repeated_line_and_transport():
    layer = Layer(block("请送Ａ单。请送Ａ单。", original="请送\nＡ单。请送Ａ单。"))
    here = layer.find("送A单", "action")
    assert here["ambiguous"] and here["raw_end"] == 5
    second = layer.find("送A单", "action", 6)
    assert not second["ambiguous"] and second["raw_start"] == 7
    assert _additional_text("", ["甲", "乙", "甲"]) == "甲\n乙\n甲"
    grid = Layer(block("甲 | 乙\n丙 | 丁", cells=((0, 1, 1, 1), (4, 5, 1, 2), (6, 7, 2, 1))))
    assert grid.find("乙丙", "action") is None
    assert grid.find("乙", "actor")["columns"] == [2]


@pytest.mark.parametrize("actor,relation,update,hard", [
    ("我", "before", "", True), ("她", "before", "", False),
    ("我", "schedule", "", False), ("我", "before", "。撤展改到晚上九点", False)])
def test_event_needs_actor_clock_and_ordering(actor, relation, update, hard):
    stamp = f"明天下午三点{actor}撤展"
    act = "移走画架"
    limit = "我撤展前"
    text = stamp + "。请在" + limit + act + update
    task = model.Action(text=act, evidence_ids=["1"], event_link=dict(actor=actor, event="撤展", relation=relation),
                        citations=[dict(id="1", role=k, quote=q) for k, q in
                                   (("action", act), ("relation", limit), ("time", stamp))])
    row, = model._project([task], [block(text)], BASE, 1)
    assert row.deadline == (datetime.fromisoformat("2026-12-08T15:00:00+08:00") if hard else None)
    assert len(row.citations) == 3


def test_same_file_name_only_explicit_date_inheritance():
    source = {f"附件 {i} · 单.txt · 正文": "下周日送货" for i in (1, 2)}
    source["补充文字"] = "消息日期2026年12月7日。附件1的日期按消息日。"
    days = model.material_calendars(source, date(2026, 12, 21))
    assert [days[k].day for k in source] == [BASE.day, date(2026, 12, 21), BASE.day]


def test_broken_revision_never_restores_a_withdrawal(monkeypatch):
    text = "请备好画框。请送样品。画框取消。请去前厅送样品。请复印目录。"
    initial = [dict(text=s, evidence_ids=["1"]) for s in ("备好画框", "送样品", "复印目录")]
    revision = model.Revision(covered_ids=["1"], removed=[dict(index=0, evidence_id="1", quote="画框取消")],
                              items=[dict(text="去前厅送样品", evidence_ids=["1"], replaces=[1]),
                                     dict(text="不存在的要求", evidence_ids=["1"], replaces=[2])])
    answers = iter((model.FirstPass(covered_ids=["1"], items=initial), revision))

    async def answer(**kwargs):
        current = next(answers)
        assert type(current) is kwargs["schema"]
        return Outcome(current, False, "")

    monkeypatch.setattr(model.gateway, "invoke", answer)
    coro = model.extract([block(text)], now_iso="2026-12-07T09:00:00+08:00", route="notice/document/agent-review", agent=True)
    with pytest.raises(StopIteration) as done:
        coro.send(None)
    result = done.value.value
    assert [x.candidate.text for x in result.items] == ["去前厅送样品", "复印目录"]
    assert not result.stats["review_complete"]
    assert result.diagnostics[0]["phase"] == "revision" and "复印" not in str(result.diagnostics)


def test_condition_and_revision_in_individual_paragraphs():
    parts = [block("请提交实验报告。"), block("补充：实验报告仅在审核通过后才提交。", "2", "第 2 页")]
    result, _, _ = service._complete_local_items(parts, {}, [])
    assert len(result.items) == 1 and "审核通过" in result.items[0].text
    assert not result.items[0].deadline_hint
