"""Short offline fixtures to check replay provenance, not an end-to-end benchmark."""
import json
import os
from pathlib import Path
import re

import pytest

from scripts import benchmark_deskpet_paths as bench, replay_deskpet_model as replay


def test_legacy_rows_keep_payload_and_label_actual_consumer(tmp_path):
    pack = tmp_path / "21-synthetic"
    pack.mkdir()
    source = "请提交春季报告。"
    chats = [dict(id=str(i), expected="虚构", mode="普通聊天" if i%2 else "Agent",
                  input="今天怎样", rawSelected=dict(reply="今天天晴", mood=None,
                                                   inputTokens=3, outputTokens=2)) for i in range(14)]
    data = [dict(cases=[dict(id="rule", input=source, raw=None)]), dict(cases=chats),
            dict(quotePairs=[dict(id="quote", input=source, quote="提交春季报告", control="提交夏季报告")],
                 modelRulePairs=[dict(id="merge", input=source, modelItems=[])], timingSamples=[])]
    for i, rows in enumerate(data, 1):
        (pack / f"0{i}-report.json").write_text(json.dumps(rows), encoding="utf8")
    with pytest.raises(StopIteration) as done:
        replay.run(tmp_path, annotated=True).send(None)
    labels = done.value.value
    rows = [{k:v for k,v in row.items() if k != "_evidence"} for row in labels]
    assert len(rows) == 17 and rows[1]["usage"] == [3, 2]
    assert rows[-2]["accepted"] and not rows[-2]["control"]
    if folder := os.environ.get("T21_OUT"):
        Path(folder, "legacy.json").write_text(json.dumps(rows, sort_keys=True), encoding="utf8")
    assert all("_evidence" in row for row in labels)
    assert all(r["_evidence"]["network"] is False and
               r["_evidence"]["timing"] is None for r in labels)
    assert [r["_evidence"]["entry"] for r in [labels[0],labels[1],labels[2],*labels[-2:]]] == [
        "parse_notice_by_rules", "AgentRuntime._extract_reply", "free_chat.build_messages + ChatReply",
        "NoticeEvidence.supports", "ground_pasted_tasks"]
    assert labels[2]["_evidence"]["usage"] == "historical"


def test_standalone_component_lines_remain_parseable(capsys):
    bench.replay_chat(7)
    bench.replay_notice(2)
    lines = capsys.readouterr().out.splitlines()
    measured = [line for line in lines if "median " in line]
    assert len(measured) == 2
    for name, entry, line in zip(("chat 7", "ground 2"), ("collect_facts", "ground_pasted_tasks"), measured):
        assert line.startswith(name) and float(re.search(r"median ([\d.]+)", line)[1]) >= 0
        assert entry in line and "network=off" in line and "component" in line
        assert "call-to-return" in line
    assert "historical" in measured[1]


def test_current_handler_uses_same_inputs_but_a_separate_timer(capsys):
    bench.replay_current(2)
    line = capsys.readouterr().out.strip()
    assert "api.parse_notice" in line and "network=off" in line and "FirstPass" in line
    assert "handler-to-return" in line and "HTTP" in line


def test_current_handler_large_fixture_checks_overlapping_blocks_once(monkeypatch):
    def single(name, operation, **kwargs):
        result = operation()
        assert result.extraction_stats["batches"] > 1
        assert result.extraction_stats["model_retained"] == 300
        return result

    monkeypatch.setattr(bench, "measure", single)
    bench.replay_current(300)

