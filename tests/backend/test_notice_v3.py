"""V3 boundary tests, all transport disabled. No model capability claims."""
import json
from datetime import datetime
from unittest.mock import patch

import pytest

from apps.deskpet.backend import notice_document_agent as agent, notice_document_service as svc
from apps.deskpet.backend.llm import Outcome

NOW = datetime.fromisoformat("2030-05-02T23:46:00+08:00")
SOURCE = "如果灯亮，给仓库补 2 张图，截止写明 5 月 3 日凌晨 00:35。"
TASK = dict(text="如果灯亮，向仓库补交 2 张图片", action_evidence=SOURCE, evidence_ids=["1"],
            time_evidence="截止写明 5 月 3 日凌晨 00:35", deadline="2030-05-03T00:35:00+08:00")


def finish(first, second=None, source=SOURCE):
    calls = []

    async def invoke(**kwargs):
        calls.append(kwargs)
        payload = first if len(calls) == 1 else second
        if payload == "timeout":
            return Outcome(None, True, "超时")
        return Outcome(kwargs["schema"].model_validate(payload), False, "")

    blocks = []
    svc._append_block(blocks, source, "粘贴文本")
    with patch.object(agent.gateway, "invoke", invoke), patch.object(
            svc, "_local_items", side_effect=AssertionError("successful model entered local rules")):
        work = svc._finish_notice(blocks, "agent" if second else "standard", True, [], {}, received_at=NOW)
        with pytest.raises(StopIteration) as done:
            work.send(None)
    return done.value.value, calls


def batch(*items):
    return {"items": list(items), "covered_ids": ["1"]}


@pytest.mark.parametrize("items", [(), (TASK,)])
def test_source_first_comparison_is_offline_and_both_arms_see_first(items):
    from apps.deskpet.backend import notice_model as model
    blocks = []
    svc._append_block(blocks, SOURCE, "补充文字")
    first = model.FirstPass.model_validate(batch(*items))
    with patch.object(model.gateway, "invoke", side_effect=AssertionError("only construct messages")):
        args = blocks, {"今天": NOW.date()}, NOW.isoformat(), first
        baseline = model.review_messages(*args)
        alternate = model.review_messages(*args, source_first=True)
    assert baseline[1:] == alternate[1:]
    assert SOURCE in baseline[1]["content"]
    assert json.loads(baseline[1]["content"])["first"] == first.model_dump(mode="json")["items"]
    assert baseline[0] != alternate[0]
    assert alternate[0]["content"].startswith("先逐块")
    assert baseline[0]["content"].startswith("复核通知")


def test_success_and_empty_have_no_second_semantic_owner():
    empty, calls = finish(batch())
    assert not empty.data.items and empty.mode == "model" and len(calls) == 1
    out, _ = finish(batch(TASK))
    item, = out.data.items
    assert item.deadline_hint.isoformat() == TASK["deadline"]
    assert item.text == TASK["text"] and out.extraction_stats["rules_added"] == 0


@pytest.mark.parametrize("bad", [dict(TASK, evidence_ids=["9"]), dict(TASK, text="交 12 张图"),
                                 dict(TASK, action_evidence="不存在"), {"text": None}])
def test_bad_sibling_never_erases_valid_or_causes_global_restore(bad):
    out, _ = finish(batch(TASK, bad))
    assert [i.text for i in out.data.items] == [TASK["text"]]
    assert out.degraded and out.warnings


def test_review_reads_original_even_for_empty_and_can_add():
    out, calls = finish(batch(), batch(dict(TASK, replaces=[])))
    assert len(calls) == 2 and calls[1]["single_attempt"]
    sent = json.loads(calls[1]["messages"][-1]["content"])
    assert sent["first"] == [] and sent["items"][0]["text"] == SOURCE
    assert out.extraction_stats["review_complete"] == 1
    assert out.data.items[0].text == TASK["text"]


@pytest.mark.parametrize("failed", ["timeout", batch(), dict(batch(TASK), covered_ids=["2"])])
def test_unjustified_clear_or_failed_review_keeps_first(failed):
    out, calls = finish(batch(TASK), failed)
    assert len(calls) == 2 and out.degraded and out.data.items[0].text == TASK["text"]
    assert not out.extraction_stats["review_complete"]


def test_supported_deletion_and_wrong_time():
    source = SOURCE + "后来通知取消补图。"
    removed = {"index": 0, "evidence_id": "1", "quote": "取消补图"}
    out, _ = finish(batch(TASK), dict(batch(), removed=[removed]), source)
    assert not out.data.items and out.extraction_stats["review_complete"]
    wrong, _ = finish(batch(dict(TASK, deadline="2030-05-03T00:10:00+08:00")))
    assert wrong.data.items[0].deadline_hint is None and wrong.data.items[0].needs_review


def test_block_offsets_preserve_whitespace():
    source = " 甲\t乙\n" + "丙" * 4010 + "\n丁 "
    blocks = []
    svc._append_evidence(blocks, source, "第 1 页")
    assert "".join(x.text for x in blocks) == source
    assert all(source[x.offset:x.offset+len(x.text)] == x.text for x in blocks)


def test_calendar_expansion_cannot_remove_period():
    source = "周六上午把箱子搬到门口。"
    row = dict(text="把箱子搬到门口", evidence_ids=["1"], action_evidence=source,
               time_hint="周六（5月4日）上午", time_evidence="周六上午")
    out, _ = finish(batch(row), source=source)
    assert out.data.items[0].time_hint == "2030-05-04 上午"
    assert out.data.items[0].deadline_hint is None

