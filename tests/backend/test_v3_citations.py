"""Fixed virtual answers. Confirm only into a new isolated SQLite file."""
from datetime import datetime
import json
from types import SimpleNamespace
from uuid import uuid4

import pytest

from apps.deskpet.backend import api, notice_document_service as svc, notice_model as model, storage
from apps.deskpet.backend.llm import Outcome
from apps.deskpet.backend.schemas import ChecklistConfirmRequest


def complete(work):
    with pytest.raises(StopIteration) as done:
        work.send(None)
    return done.value.value


def preview(monkeypatch, texts, answers):
    blocks = []
    for i, text in enumerate(texts, 1):
        svc._append_block(blocks, text, f"附件 {i} · 清单.txt · 正文" if len(texts) > 1 else "粘贴文本")
    sent = []

    async def capture(**kwargs):
        assert kwargs["schema"] is model.FirstPass and kwargs["route"] == "notice/document/parse"
        entries = json.loads(kwargs["messages"][-1]["content"])["items"]
        sent.extend(entries)
        return Outcome(model.FirstPass(items=answers, covered_ids=[e["id"] for e in entries]), False, "")

    monkeypatch.setattr(model.gateway, "invoke", capture)
    out = complete(svc._finish_notice(blocks, "standard", False, [], {},
                                      received_at=datetime.fromisoformat("2031-01-01T18:00:00+08:00")))
    assert out.mode == "model" and out.extraction_stats["rules_added"] == 0
    assert "".join(e["text"] for e in sent) == "".join(texts)
    return out, sent


@pytest.mark.parametrize("cut", [1, 4, 7])
def test_contiguous_action_across_transport_split(monkeypatch, tmp_path, cut):
    quote = "把12卷薄膜送到北厅"
    due = "2031-01-02T14:30:00+08:00"
    stamp = "2031年1月2日14:30前"
    original = "甲" * (4000-cut) + quote + "，" + stamp + "完成。"
    row = dict(text=quote, evidence_ids=["2", "1"], action_evidence=quote, time_evidence=stamp, deadline=due)
    out, sent = preview(monkeypatch, [original], [row])
    assert [e["offset"] for e in sent] == [0, 4000]
    item, = out.data.items
    assert item.text == item.action_evidence == quote and not out.degraded
    assert item.deadline_hint.isoformat() == due
    owner = SimpleNamespace(state=SimpleNamespace(user_id=str(uuid4())))
    db = storage.get_connection(tmp_path / "new.db")
    try:
        storage.init_schema(db)
        assert not storage.list_todos(db, owner.state.user_id)
        req = ChecklistConfirmRequest(items=[item], confirmation_id=uuid4(), notice_digest="a"*64)
        saved = complete(api.confirm_checklist(req, owner, db)).created
        assert len(saved) == 1
    finally:
        db.close()
    db = storage.get_connection(tmp_path / "new.db")
    try:
        assert complete(api.confirm_checklist(req, owner, db)).created[0].id == saved[0].id
        one, = storage.list_todos(db, owner.state.user_id)
        assert one.deadline.isoformat() == due and one.title == quote
    finally:
        db.close()


@pytest.mark.parametrize("separator", ["。", "\n", None])
def test_other_record_is_not_numeric_or_deadline_support(monkeypatch, separator):
    a = "林组送12卷薄膜到北厅，2031年1月2日14:30前"
    b = "柏组送47卷薄膜到北厅，2031年1月3日15:30前"
    texts = [a+separator+b] if separator else [a,b]
    ids = ["1"] if separator else ["1", "2"]
    base = dict(text="林组送12卷薄膜到北厅", action_evidence="林组送12卷薄膜到北厅", evidence_ids=ids)
    bad = dict(base, text="林组送47卷薄膜到北厅")
    valid = dict(text="柏组送47卷薄膜到北厅", evidence_ids=[ids[-1]])
    row = dict(base, deadline="2031-01-03T15:30:00+08:00", time_evidence="2031年1月3日15:30前")
    out, _ = preview(monkeypatch, texts, [bad, row, valid])
    assert [x.text for x in out.data.items] == [base["text"], valid["text"]]
    assert out.degraded and out.extraction_stats["invalid"] == 1
    first, second = out.data.items
    assert first.needs_review and not first.deadline_hint and not second.needs_review


def test_two_files_never_join_a_single_quote(monkeypatch):
    result, _ = preview(monkeypatch, ["向南厅转交", "3份档案"], [
        dict(text="向南厅转交3份档案", evidence_ids=["1", "2"])])
    assert result.degraded and not result.data.items


@pytest.mark.parametrize("linked", [False, True])
def test_cross_source_deadline_needs_same_record_or_an_explicit_link(monkeypatch, linked):
    action = "青组整理展板"
    stamp = "2031年1月5日10:00前"
    due = "2031-01-05T10:00:00+08:00"
    first = action + ("，2031年1月4日12:00前完成" if linked else "")
    change = ("更正：" + action + "改在" if linked else "橙组整理海报，") + stamp + "完成"
    row = dict(text=action, evidence_ids=["1","2"], action_evidence=action,
               time_evidence=stamp, deadline=due)
    result, _ = preview(monkeypatch, [first, change], [row])
    item, = result.data.items
    assert item.text == action
    if linked:
        assert item.deadline_hint.isoformat() == due and not item.needs_review
    else:
        assert item.deadline_hint is None and item.needs_review


def test_excerpt_cannot_change_quantity_using_digits_from_its_date(monkeypatch):
    row = dict(text="送15卷纸", evidence_ids=["1"], action_evidence="送3卷纸")
    result, _ = preview(monkeypatch, ["送3卷纸，2031年3月15日之前。"], [row])
    assert result.degraded and not result.data.items


@pytest.mark.parametrize("suffix", ["", "。", "；", "\n"])
@pytest.mark.parametrize("same", [False, True])
def test_quote_boundary_cannot_switch_deadline_ownership(monkeypatch, suffix, same):
    action = "巡检架空步道"
    stamp = "2031年1月7日11:45前"
    due = "2031-01-07T11:45:00+08:00"
    first = (stamp if same else "") + action
    other = ("" if same else stamp) + "清洗展柜"
    row = dict(text=action, action_evidence=action+suffix, evidence_ids=["1"],
               time_evidence=stamp, deadline=due)
    result, _ = preview(monkeypatch, [first+(suffix or "。")+other], [row])
    item, = result.data.items
    if same:
        assert item.deadline_hint.isoformat() == due and not item.needs_review
    else:
        assert item.deadline_hint is None and item.needs_review


@pytest.mark.parametrize("wide", [False, True])
@pytest.mark.parametrize("reverse", [False, True])
@pytest.mark.parametrize("defect", ["quantity", "cutoff", "none"])
def test_parallel_clauses_bind_to_their_own_action(monkeypatch, wide, reverse, defect):
    action = "南队转运13箱样册"
    other = "北队转运48箱样册"
    a, b = "2031年2月2日09:15前", "2031年2月3日16:25前"
    sides = [a+action, b+other]
    body = "，".join(reversed(sides) if reverse else sides)
    wrong_time = defect == "cutoff"
    row = dict(text=action.replace("13", "48") if defect == "quantity" else action,
               action_evidence=body if wide else action, evidence_ids=["1"],
               deadline="2031-02-03T16:25:00+08:00" if wrong_time else "2031-02-02T09:15:00+08:00",
               time_evidence=b if wrong_time else a)
    result, _ = preview(monkeypatch, [body], [row])
    if defect == "quantity":
        assert not result.data.items and result.degraded
    else:
        item, = result.data.items
        assert item.text == action
        if wrong_time:
            assert not item.deadline_hint and item.needs_review
        else:
            assert item.deadline_hint.isoformat() == row["deadline"] and not item.needs_review


@pytest.mark.parametrize("label", ["", "统一截止时间：", "截止日期为"])
def test_independent_time_field_can_supply_the_action(monkeypatch, label):
    action = "南队转运13箱样册"
    stamp = "2031年2月2日09:15前"
    row = dict(text=action, action_evidence=action, evidence_ids=["1", "2"],
               deadline="2031-02-02T09:15:00+08:00", time_evidence=stamp)
    result, _ = preview(monkeypatch, [action, label+stamp], [row])
    item, = result.data.items
    assert item.deadline_hint.isoformat() == row["deadline"] and not item.needs_review



@pytest.mark.parametrize("wrong", [False, True])
def test_shared_day_cannot_swap_clock_inside_a_wide_time_quote(monkeypatch, wrong):
    body = "2031年3月5日10:30前挂旗，14:15前收旗"
    row = dict(text="收旗", evidence_ids=["1"], action_evidence=body, time_evidence=body,
               clock_evidence="10:30前" if wrong else "14:15前",
               deadline="2031-03-05T10:30:00+08:00" if wrong else "2031-03-05T14:15:00+08:00")
    result, _ = preview(monkeypatch, [body], [row])
    item, = result.data.items
    if wrong:
        assert item.deadline_hint is None and item.needs_review
    else:
        assert item.deadline_hint.isoformat() == row["deadline"] and not item.needs_review



@pytest.mark.parametrize("ambiguous", [False, True])
def test_parallel_paraphrase_requires_a_local_clock_anchor(monkeypatch, ambiguous):
    body = "2031年7月8日09:00前移走木箱，2031年7月8日17:00前挂好门牌"
    row = dict(text="将木箱移出", action_evidence=body if ambiguous else "移走木箱",
               evidence_ids=["1"], time_evidence="2031年7月8日09:00前",
               deadline="2031-07-08T09:00:00+08:00")
    result, _ = preview(monkeypatch, [body], [row])
    item, = result.data.items
    assert item.text == row["text"]
    if ambiguous:
        assert item.deadline_hint is None and item.needs_review
    else:
        assert item.deadline_hint.isoformat() == row["deadline"]

