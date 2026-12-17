"""A fast path must produce the complete local card, not just the right count."""
import asyncio
from datetime import datetime

import pytest

from apps.deskpet.backend import notice_document_service as svc, notice_rules
from apps.deskpet.backend.notice_document_agent import DocumentCandidate
from apps.deskpet.backend.schemas import NoticeParseResponse


def read(text):
    now = datetime.fromisoformat("2026-12-15T08:00:00+08:00")
    blocks = [DocumentCandidate("1", text, "other", "清单.txt", text)]
    return asyncio.run(svc._finish_notice(blocks, "agent", False, [], {}, received_at=now))


@pytest.mark.parametrize("row", [
    "明早请把包裹{}放进一号柜。",
    "请在 2027-01-16 17:30 前把单据{}发给会计。",
    "请在2027-01-16 17:30前提交记录{}。",
])
def test_flat_list_preserves_all_metadata_without_rebuilding_review_candidates(row, monkeypatch):
    source = "\n".join(row.format(i) for i in [*range(120), 2, 6, 48])
    block = DocumentCandidate("1", source, "other", "清单.txt", source)
    original = svc._checklist(svc._local_items([block], {}, None))
    reference = svc.project(NoticeParseResponse(data=original, mode="rules"), source_text=source,
                            now=datetime.fromisoformat("2026-12-15T08:00:00+08:00"))
    calls = []
    merge = svc.merge_document_locally

    def counted(*args, **kwargs):
        calls.append(1)
        return merge(*args, **kwargs)

    monkeypatch.setattr(svc, "merge_document_locally", counted)
    result = read(source)
    assert result.data == reference.data and result.item_meta == reference.item_meta
    assert result.data.deadline_hint is None and len(result.item_meta) == 120
    assert result.extraction_stats["rules_added"] == 120
    assert [m.item_id for m in result.item_meta] == [f"r{i}" for i in range(120)]
    assert not calls


def test_conflicting_same_action_must_still_use_merge_and_warn():
    result = read("请在2027-01-16 17:30前提交清单。\n请在2027-01-15 11:30前提交清单。")
    row, = result.data.items
    assert not row.deadline_hint and row.needs_review and result.warnings


def test_legacy_time_entry_must_not_create_a_fictional_end_of_day():
    assert notice_rules.extract_deadline_hint("12月22日前提交水电表") is None
    assert notice_rules.extract_deadline_hint("12月22日17:30前提交水电表").hour == 17


@pytest.mark.parametrize("action,other", [
    ("请提交大厅设备验收报告", "请提交大厅设备验收报告附件"),
    ("上传社区志愿服务汇总表初稿", "上传社区志愿服务汇总表终稿"),
    ("提交工单A-07", "提交工单A07"),
    ("把申请书发给小林", "把申请书发给小林助理"),
])
def test_distinct_source_clauses_cannot_swallow_a_sibling_or_its_time(action, other):
    from apps.deskpet.backend.notice_document_agent import merge_document_locally, reconcile_tasks
    source = DocumentCandidate("0", action + "。" + other, "other", "同页", "")
    left = DocumentCandidate("1", action, "other", source.source, action)
    right = DocumentCandidate("2", other, "other", source.source, other,
                              deadline=datetime.fromisoformat("2027-01-11T10:00:00+08:00"))
    result, restored = reconcile_tasks(merge_document_locally([left]), merge_document_locally([right]), [source])
    assert restored == 1 and [r.candidate.text for r in result] == [action, other]
    assert not result[0].deadline and result[1].deadline == right.deadline


def test_different_order_of_same_delivery_shares_one_quoted_source():
    from apps.deskpet.backend.notice_document_agent import merge_document_locally, reconcile_tasks
    line = "请把原图寄给工作人员"
    source = DocumentCandidate("0", line + "。请提交证明", "other", "同页", "")
    left = DocumentCandidate("1", "给工作人员寄原图", "other", source.source, line)
    right = DocumentCandidate("2", "把原图寄给工作人员", "other", source.source, line)
    result, restored = reconcile_tasks(merge_document_locally([left]), merge_document_locally([right]), [source])
    assert restored == 0 and len(result) == 1

