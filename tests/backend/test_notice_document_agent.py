import asyncio
import json
from datetime import datetime, timezone

import pytest

from apps.deskpet.backend.llm import Outcome


def test_agent_extraction_keeps_neighboring_context_at_batch_boundary(monkeypatch):
    from apps.deskpet.backend import notice_document_agent as agent

    passages = [
        agent.DocumentCandidate(str(i), content, "other", f"第 {i} 页", content)
        for i, content in enumerate(["背景" * 1900, "提交登记单。" + "说明" * 1900, "登记单改在周五交。" + "补充" * 1900], 1)
    ]
    batches = []

    async def invoke(**kwargs):
        ids = [entry["id"] for entry in json.loads(kwargs["messages"][-1]["content"])["items"]]
        batches.append(ids)
        return Outcome(kwargs["schema"](items=[]), False, "")

    monkeypatch.setattr(agent.gateway, "invoke", invoke)
    result = asyncio.run(agent.extract_document_tasks(passages, now_iso="2026-12-07T12:00:00+08:00"))
    assert result.used_agent and result.warnings
    assert batches == [["1", "2"], ["2", "3"]]


def test_agent_marks_same_action_with_conflicting_deadlines_across_batches(monkeypatch):
    from apps.deskpet.backend import notice_document_agent as agent

    passages = ["请上传登记单，截止 2027-01-05 18:00。", "补充背景。", "请上传登记单，截止 2027-01-06 18:00。"]
    evidence = [agent.DocumentCandidate(str(i), text + "背景" * 1900, "other", f"第 {i} 页", text + "背景" * 1900)
                for i, text in enumerate(passages, 1)]

    async def invoke(**kwargs):
        batch = json.loads(kwargs["messages"][-1]["content"])["items"]
        item = next(entry for entry in batch if entry["id"] in {"1", "3"})
        day = "05" if item["id"] == "1" else "06"
        return Outcome(kwargs["schema"](items=[{
            "text": "上传登记单", "evidence_ids": [item["id"]], "deadline": f"2027-01-{day}T18:00:00+08:00",
            "time_evidence": f"截止 2027-01-{day} 18:00",
        }]), False, "")

    monkeypatch.setattr(agent.gateway, "invoke", invoke)
    result = asyncio.run(agent.extract_document_tasks(evidence, now_iso="2026-12-28T12:00:00+08:00"))
    assert [item.candidate.source for item in result.items] == ["第 1 页", "第 3 页"]
    assert all(item.deadline is None and item.deadline_conflict and item.needs_review for item in result.items)
    assert all(item.time_hint for item in result.items)


def test_agent_preserves_date_without_inventing_a_time(monkeypatch):
    from apps.deskpet.backend import notice_document_agent as agent

    date = "我今天发消息是 2026 年 12 月 7 日。"
    photo = "因此我们应该在下周三之前\n买好车票。"
    evidence = [
        agent.DocumentCandidate("1", date, "other", "第 1 页", date),
        agent.DocumentCandidate("2", photo, "other", "第 1 页 · 图片", photo, ocr=True),
    ]

    async def invoke(**kwargs):
        return Outcome(kwargs["schema"](items=[{
            "text": "买好车票", "evidence_ids": ["2"], "deadline": "2026-12-09T23:59:00+08:00",
            "time_evidence": "下周三之前",
        }]), False, "")

    monkeypatch.setattr(agent.gateway, "invoke", invoke)
    result = asyncio.run(agent.extract_document_tasks(evidence, now_iso="2026-12-06T12:00:00+08:00"))
    [task] = result.items
    assert task.candidate.text == "买好车票"
    assert task.time_hint == "2026-12-16 之前"
    assert task.deadline is None and task.needs_review


def test_agent_turns_grounded_afternoon_cutoff_into_a_deadline(monkeypatch):
    from apps.deskpet.backend import notice_document_agent as agent

    body = "消息日期：2026-12-07。我这周五下午四点会从图书馆前台取走，你把签过字的纸质版先留在前台。"
    evidence = [agent.DocumentCandidate("1", body, "other", "第 1 页", body)]

    async def invoke(**kwargs):
        return Outcome(kwargs["schema"](items=[{
            "text": "把签好的登记单留在前台", "evidence_ids": ["1"],
            "time_hint": "本周五（2026-12-11）下午四点前留在前台",
            "time_evidence": "我这周五下午四点会从图书馆前台取走",
        }]), False, "")

    monkeypatch.setattr(agent.gateway, "invoke", invoke)
    result = asyncio.run(agent.extract_document_tasks(evidence, now_iso="2026-12-06T12:00:00+08:00"))
    [task] = result.items
    assert task.deadline.isoformat() == "2026-12-11T16:00:00+08:00"
    assert task.time_hint is None


def test_agent_does_not_use_model_clock_when_quote_says_different_time(monkeypatch):
    from apps.deskpet.backend import notice_document_agent as agent

    body = "消息日期：2026年12月28日。请在下周二下午六点前上传登记单。"
    evidence = [agent.DocumentCandidate("1", body, "other", "第 1 页", body)]

    async def invoke(**kwargs):
        return Outcome(kwargs["schema"](items=[{
            "text": "上传登记单", "evidence_ids": ["1"], "deadline": "2027-01-04T08:00:00Z",
            "time_evidence": "下周二下午六点前",
        }]), False, "")

    monkeypatch.setattr(agent.gateway, "invoke", invoke)
    [task] = asyncio.run(agent.extract_document_tasks(evidence, now_iso="2026-12-28T12:00:00+08:00")).items
    assert task.deadline.isoformat() == "2027-01-05T18:00:00+08:00"


@pytest.mark.parametrize(("body", "quote", "expected_date", "expected_hint"), [
    ("请在2027年1月5日下午六点半前交表。", "2027年1月5日下午六点半前", "2027-01-05T18:30:00+08:00", None),
    ("请在2027年1月5日之前交表。", "2027年1月5日之前", None, "2027-01-05 之前"),
    ("请尽快交表。", "尽快", None, None),
    ("通知日期2026年12月28日。请在明天18:00前交表。", "明天18:00前", "2026-12-29T18:00:00+08:00", None),
    ("通知日期2026年12月28日。消息日期2026年12月30日。请在明天18:00前交表。", "明天18:00前", None, None),
])
def test_agent_uses_quoted_dates_and_ocr_anchors(monkeypatch, body, quote, expected_date, expected_hint):
    from apps.deskpet.backend import notice_document_agent as agent

    evidence = [agent.DocumentCandidate("1", body, "other", "第 2 页 · 图片", body, ocr=True)]

    async def invoke(**kwargs):
        return Outcome(kwargs["schema"](items=[{
            "text": "交表", "evidence_ids": ["1"], "deadline": "2027-02-12T09:15:00+08:00",
            "time_evidence": quote,
        }]), False, "")

    monkeypatch.setattr(agent.gateway, "invoke", invoke)
    [task] = asyncio.run(agent.extract_document_tasks(evidence, now_iso="2026-12-31T12:00:00+08:00")).items
    assert (task.deadline.isoformat() if task.deadline else None) == expected_date
    assert task.time_hint == expected_hint
    assert task.needs_review


@pytest.mark.parametrize(("body", "quote", "hint"), [
    ("2027-01-05 18:00到站。", "2027-01-05 18:00", "2027-01-05 18:00"),
    ("2027-01-11 15:10抵达会场，2027-01-11 17:45前发送材料。", "2027-01-11 15:10", "2027-01-11 15:10"),
    ("旧通知要求 2027-01-05 18:00 前上传，该截止已作废。最新截止 2027-01-06 18:00。", "2027-01-05 18:00 前", None),
])
def test_agent_does_not_promote_events_or_cancelled_quotes_to_deadlines(monkeypatch, body, quote, hint):
    from apps.deskpet.backend import notice_document_agent as agent

    evidence = [agent.DocumentCandidate("1", body, "other", "第 1 页", body)]

    async def invoke(**kwargs):
        return Outcome(kwargs["schema"](items=[{
            "text": "核对安排", "evidence_ids": ["1"], "deadline": "2027-01-05T18:00:00+08:00",
            "time_evidence": quote,
        }]), False, "")

    monkeypatch.setattr(agent.gateway, "invoke", invoke)
    [task] = asyncio.run(agent.extract_document_tasks(evidence, now_iso="2026-12-28T12:00:00+08:00")).items
    assert task.deadline is None
    assert task.time_hint == hint
    assert task.needs_review


@pytest.mark.parametrize(("body", "quote", "expected"), [
    ("2027-01-11 15:10抵达会场，2027-01-11 17:45前发送材料。", "2027-01-11 17:45", "2027-01-11T17:45:00+08:00"),
    ("请在2027-02-03 09:40 UTC前上传答辩稿。", "2027-02-03 09:40 UTC", "2027-02-03T09:40:00+00:00"),
])
def test_agent_accepts_real_cutoff_from_sentence_context(monkeypatch, body, quote, expected):
    from apps.deskpet.backend import notice_document_agent as agent

    source = agent.DocumentCandidate("1", body, "other", "第 8 页", body)

    async def invoke(**kwargs):
        return Outcome(kwargs["schema"](items=[{
            "text": "发送材料", "evidence_ids": ["1"], "deadline": "2027-01-11T17:45:00+08:00",
            "time_evidence": quote,
        }]), False, "")

    monkeypatch.setattr(agent.gateway, "invoke", invoke)
    [task] = asyncio.run(agent.extract_document_tasks([source], now_iso="2027-01-07T12:00:00+08:00")).items
    assert task.deadline.isoformat() == expected


def test_local_review_keeps_sources_and_flags_conflicting_deadlines():
    from apps.deskpet.backend.notice_document_agent import DocumentCandidate, merge_document_locally

    items = [
        DocumentCandidate("one", "提交实验报告。", "deliverable", "第 1 页",
                          "截止 12/1 23:59", datetime(2026, 12, 1, 23, 59)),
        DocumentCandidate("two", "提交实验报告", "deliverable", "第 31 页 · 图片",
                          "截止 12/2 23:59", datetime(2026, 12, 2, 23, 59), True),
    ]

    [result] = merge_document_locally(items)

    assert result.candidate.text == "提交实验报告。"
    assert [source.source for source in result.sources] == ["第 1 页", "第 31 页 · 图片"]
    assert result.needs_review
    assert result.deadline_conflict
    assert result.deadline is None


def test_reconcile_paraphrases_without_merging_different_items_in_same_paragraph():
    from apps.deskpet.backend import notice_document_agent as agent

    source = agent.DocumentCandidate("1", "请补全自己那页的紧急联系人，赶在我下课前私发给我。"
                                     "请上传北京项目最终签字材料。请上传上海项目最终签字材料。"
                                     "请上传项目验收报告纸质版。请上传项目验收报告电子版。",
                                     "other", "第 1 段", "")
    deadline = datetime(2026, 12, 8, 10, tzinfo=timezone.utc)

    def task(title, when=None):
        candidate = agent.replace(source, text=title, evidence=title)
        return agent.ReviewedCandidate(candidate, (source,), when, False, False)

    model = [task("把自己那页报名表的紧急联系人补全，私发给小明"), task("上传北京项目最终签字材料"),
             task("上传项目验收报告纸质版")]
    local = [task("把自己那页的紧急联系人补全，赶在我下课前私发给我", deadline),
             task("请上传北京项目最终签字材料"), task("请上传上海项目最终签字材料"),
             task("请上传项目验收报告电子版"), task("请上传项目验收报告纸质版")]
    result, restored = agent.reconcile_tasks(model, local, [source])
    assert restored == 2
    assert len(result) == 5 and result[0].deadline == deadline
    assert result[0].candidate.text.endswith("私发给我")
    assert "上海项目" in result[-2].candidate.text
    assert "电子版" in result[-1].candidate.text


def test_local_review_compares_deadlines_as_instants():
    from apps.deskpet.backend.notice_document_agent import DocumentCandidate, merge_document_locally

    items = [
        DocumentCandidate("one", "提交实验报告", "deliverable", "第 1 页",
                          "截止北京时间 12/1 23:59", datetime(2026, 12, 1, 23, 59)),
        DocumentCandidate("two", "提交实验报告", "deliverable", "第 31 页",
                          "23:59", datetime(2026, 12, 1, 15, 59, tzinfo=timezone.utc)),
    ]

    [result] = merge_document_locally(items)

    assert not result.deadline_conflict
    assert result.deadline.isoformat() == "2026-12-01T23:59:00+08:00"


def test_agent_merges_paraphrases_using_only_existing_evidence(monkeypatch):
    from apps.deskpet.backend import notice_document_agent as agent

    items = [
        agent.DocumentCandidate("one", "提交实验报告", "deliverable", "第 1 页", "提交实验报告"),
        agent.DocumentCandidate("two", "请上传实验报告", "deliverable", "第 31 页 · 图片",
                                "请上传实验报告", datetime(2026, 12, 2, 23, 59)),
        agent.DocumentCandidate("three", "拍摄实验演示视频", "deliverable", "第 32 页", "拍摄实验演示视频"),
    ]

    async def invoke(**kwargs):
        assert kwargs["capability"] == "parse_notice"
        assert kwargs["route"] == "notice/document/agent-review"
        content = json.loads(kwargs["messages"][-1]["content"])
        assert [entry["id"] for entry in content["items"]] == ["one", "two", "three"]
        return Outcome(kwargs["schema"](groups=[["one", "two"]]), False, "")

    monkeypatch.setattr(agent.gateway, "invoke", invoke)
    result = asyncio.run(agent.review_document(items, now_iso="2026-11-23T12:00:00+08:00"))

    assert result.used_agent
    assert [item.candidate.id for item in result.items] == ["one", "three"]
    assert [source.id for source in result.items[0].sources] == ["one", "two"]
    assert result.items[0].deadline.isoformat() == "2026-12-02T23:59:00+08:00"


def test_agent_rejects_unknown_ids_and_keeps_local_results(monkeypatch):
    from apps.deskpet.backend import notice_document_agent as agent

    items = [
        agent.DocumentCandidate("one", "提交实验报告", "deliverable", "第 1 页", "提交实验报告"),
        agent.DocumentCandidate("two", "拍摄实验演示视频", "deliverable", "第 31 页", "拍摄实验演示视频"),
    ]

    async def invoke(**kwargs):
        return Outcome(kwargs["schema"](groups=[["one", "two", "invented"]]), False, "")

    monkeypatch.setattr(agent.gateway, "invoke", invoke)
    result = asyncio.run(agent.review_document(items, now_iso="2026-11-23T12:00:00+08:00"))

    assert not result.used_agent
    assert result.degrade_reason
    assert [item.candidate.id for item in result.items] == ["one", "two"]


def test_agent_reports_model_downgrade_without_discarding_checklist(monkeypatch):
    from apps.deskpet.backend import notice_document_agent as agent

    items = [agent.DocumentCandidate("one", "提交实验报告", "deliverable", "第 31 页 · 图片", "提交实验报告")]

    async def invoke(**_kwargs):
        return Outcome(None, True, "未配置 Key")

    monkeypatch.setattr(agent.gateway, "invoke", invoke)
    result = asyncio.run(agent.review_document(items, now_iso="2026-11-23T12:00:00+08:00"))

    assert not result.used_agent
    assert result.degrade_reason == "未配置 Key"
    assert result.items[0].candidate.source == "第 31 页 · 图片"


def test_agent_shows_when_a_fallback_model_successfully_reviews(monkeypatch):
    from apps.deskpet.backend import notice_document_agent as agent

    item = agent.DocumentCandidate("one", "提交实验报告", "deliverable", "第 31 页", "提交实验报告")

    async def invoke(**kwargs):
        return Outcome(kwargs["schema"](groups=[]), True, "已切换到本地 Ollama")

    monkeypatch.setattr(agent.gateway, "invoke", invoke)
    result = asyncio.run(agent.review_document([item], now_iso="2026-11-23T12:00:00+08:00"))

    assert result.used_agent
    assert result.degrade_reason == "已切换到本地 Ollama"
    assert result.items[0].candidate == item
