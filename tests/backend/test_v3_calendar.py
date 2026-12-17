"""Synthetic fixed replies at the gateway boundary. No transport or real model."""
from datetime import datetime
import json
from types import SimpleNamespace
from unittest.mock import patch
from uuid import uuid4

import pytest

from apps.deskpet.backend import api, clock, notice_document_service as service, notice_model, storage
from apps.deskpet.backend.llm import Outcome
from apps.deskpet.backend.schemas import ChecklistConfirmRequest


NOW = datetime.fromisoformat("2032-03-16T23:50:00+08:00")
ACTION = "整理样本册"


def complete(work):
    with pytest.raises(StopIteration) as done:
        work.send(None)
    return done.value.value


def preview(tmp_path, texts, quote, *, due=None, hint=None, agent=False):
    blocks, requests = [], []
    for index, text in enumerate(texts, 1):
        source = "粘贴文本" if len(texts) == 1 else f"附件 {index} · 记录.txt · 正文"
        service._append_block(blocks, text, source)
    ids = [b.id for b in blocks]
    row = dict(text=ACTION, action_evidence=ACTION, evidence_ids=ids,
               time_evidence=quote, deadline=due, time_hint=hint)

    async def invoke(*, schema, messages, route, **kwargs):
        assert route == ("notice/document/agent-review" if agent else
                         "notice/parse" if len(texts) == 1 else "notice/document/parse")
        assert schema is (notice_model.Revision if requests else notice_model.FirstPass)
        payload = json.loads(messages[-1]["content"])
        assert [entry["text"] for entry in payload["items"]] == texts
        requests.append(payload)
        return Outcome(schema(covered_ids=ids, items=[dict(row, replaces=[0] if len(requests) == 2 else [])]),
                       False, "")

    with patch.object(notice_model.gateway, "invoke", invoke), patch.object(clock, "real_now", return_value=NOW):
        result = complete(service._finish_notice(blocks, "agent" if agent else "standard", agent,
                                                [], {}, received_at=NOW, paste=len(texts) == 1))
    assert len(requests) == 1 + agent
    assert result.mode == ("agent" if agent else "model") and not result.degraded
    assert result.extraction_stats["rules_added"] == 0 and result.extraction_stats["invalid"] == 0
    item, = result.data.items
    meta, = result.item_meta
    assert meta.origin == "model" and meta.action_text == ACTION
    assert [f.value for f in meta.time_facts] == ([item.time_hint] if item.time_hint else []) + (
        [item.deadline_hint.isoformat()] if item.deadline_hint else [])
    user = SimpleNamespace(state=SimpleNamespace(user_id=str(uuid4())))
    path = tmp_path / "isolated.db"
    db = storage.get_connection(path)
    try:
        storage.init_schema(db)
        assert not storage.list_todos(db, user.state.user_id)
        request = ChecklistConfirmRequest(items=[item], confirmation_id=uuid4(), notice_digest="d"*64)
        complete(api.confirm_checklist(request, user, db))
    finally:
        db.close()
    db = storage.get_connection(path)
    try:
        saved, = storage.list_todos(db, user.state.user_id)
        assert (saved.deadline, saved.time_hint) == (item.deadline_hint, item.time_hint)
    finally:
        db.close()
    return item, meta, requests


@pytest.mark.parametrize("prefix,day", [
    ("", "2032-03-17"), ("转述：", None), ("转发自同事：", None), ("旧截图。", None),
    ("转述：通知日期2032年2月28日。", "2032-02-29"),
    ("消息日期2032年2月28日。消息日期2032年3月9日。", None),
])
@pytest.mark.parametrize("hard", [False, True])
def test_same_calendar_for_request_review_preview_and_save(tmp_path, prefix, day, hard):
    quote = "明天16:20前" if hard else "明天下午"
    due = (day or "2032-03-17") + "T16:20:00+08:00"
    item, meta, requests = preview(tmp_path, [prefix + "请在" + quote + ACTION + "。"], quote,
                                   due=due if hard else None, hint=None if hard else quote, agent=True)
    assert item.deadline_hint == (datetime.fromisoformat(due) if hard and day else None)
    if day:
        assert not item.needs_review
        assert meta.time_facts[0].anchor_kind == ("published" if prefix else "received")
        assert item.time_hint == (None if hard else day + " 下午")
    else:
        assert item.needs_review and item.time_hint == quote and "time_unresolved" in meta.review_codes
    assert [r["relative_dates"].get("明天") for r in requests] == [day, day]


@pytest.mark.parametrize("converted", ["2032-03-17 下午", "2032-03-21 下午"])
def test_expanded_soft_time_is_checked_against_the_quote(tmp_path, converted):
    item, meta, _ = preview(tmp_path, ["明天下午请整理样本册。"], "明天下午", hint=converted)
    assert item.time_hint == "2032-03-17 下午" and not item.deadline_hint
    assert item.needs_review == ("21" in converted)
    assert meta.time_facts[0].anchor_kind == "received"


@pytest.mark.parametrize("other", ["通知日期2032年1月1日。", "转述：", "通知日期2032年1月1日。明天下午"])
def test_only_material_containing_time_quote_can_supply_its_date(tmp_path, other):
    texts = [other + "请整理样本册。", "通知日期2032年2月28日。安排在明天下午。"]
    item, meta, requests = preview(tmp_path, texts, "明天下午", hint="明天下午")
    assert not requests[0]["relative_dates"] and not item.deadline_hint
    if "明天" in other:
        assert item.needs_review and item.time_hint == "明天下午"
        assert "time_unresolved" in meta.review_codes
    else:
        assert item.time_hint == "2032-02-29 下午" and not item.needs_review
        assert meta.time_facts[0].anchor_kind == "published"


def test_absolute_cutoff_does_not_depend_on_a_forward_date(tmp_path):
    quote = "2032年4月20日16:20前"
    due = "2032-04-20T16:20:00+08:00"
    item, meta, requests = preview(tmp_path, ["转发自同事：请在" + quote + ACTION + "。"], quote, due=due)
    assert item.deadline_hint == datetime.fromisoformat(due) and not item.needs_review
    assert meta.time_facts[0].anchor_kind == "source" and not requests[0]["relative_dates"]


@pytest.mark.parametrize("proposed", ["后天下午", "明天上午", "明天（2032年3月20日）下午"])
def test_contradiction_cannot_replace_a_literal_period(tmp_path, proposed):
    item, meta, _ = preview(tmp_path, ["明天下午请整理样本册。"], "明天下午", hint=proposed)
    assert item.needs_review and item.time_hint == "2032-03-17 下午"
    assert not item.deadline_hint and meta.time_facts[0].anchor_kind == "received"


def test_no_relative_date_inferred_from_an_unrelated_quote(tmp_path):
    item, _, _ = preview(tmp_path, ["开馆后请整理样本册。"], "开馆后", hint="明天 下午")
    assert item.needs_review and item.time_hint is None and not item.deadline_hint


def test_yearless_forward_cannot_use_a_proposed_year(tmp_path):
    item, _, _ = preview(tmp_path, ["旧通知。4月20日16:20前请整理样本册。"], "4月20日16:20前",
                         due="2032-04-20T16:20:00+08:00")
    assert item.needs_review and item.deadline_hint is None


@pytest.mark.parametrize("hint", ["周五下午", "下周五"])
def test_a_substring_cannot_drop_the_week_or_period(tmp_path, hint):
    item, _, _ = preview(tmp_path, ["下周五下午请整理样本册。"], "下周五下午", hint=hint)
    assert item.time_hint == "2032-03-26 下午" and item.needs_review
