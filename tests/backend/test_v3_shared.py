"""Shared wire contracts and batching invariants, no transport."""
from datetime import date
import json
import os
from pathlib import Path

from apps.deskpet.backend import notice_document_agent as legacy, notice_model as current


def test_shared_contracts():
    for name in ("DocumentReview", "ExtractedTask", "ReviewedCandidate", "_candidate_batches",
                 "_messages", "_relative_dates"):
        assert getattr(current, name) is getattr(legacy, name)
    blocks = [legacy.DocumentCandidate(str(i), text, "other", "页", text, offset=i*4000)
              for i, text in enumerate(["通知日期2032年2月28日。" + "舟"*3890, "弦"*3800, "章"*3800])]
    now = "2032-02-15T13:30:00+08:00"
    dates = current._relative_dates(blocks, now)
    assert dates["明天"] == date(2032, 2, 29)
    assert current._relative_dates([*blocks, legacy.DocumentCandidate(
        "3", "通知日期2032年2月29日。", "other", "页", "另一日期")], now) == {}
    batches = list(current._candidate_batches(blocks, overlap=True))
    assert batches == [blocks[:2], blocks[1:]]
    assert list(legacy._candidate_batches(blocks)) == [blocks[:2], blocks[2:]]
    messages = current._messages("虚构测试", batches[1], now, dates=dates)
    assert [entry["offset"] for entry in json.loads(messages[1]["content"])["items"]] == [4000, 8000]
    schemas = [cls.model_json_schema() for cls in
               (legacy.ExtractedTasks, current.FirstPass, current.Revision)]
    if folder := os.environ.get("T21_OUT"):
        (Path(folder) / "contracts.json").write_text(
            json.dumps([messages, schemas], ensure_ascii=False, sort_keys=True), encoding="utf8")

