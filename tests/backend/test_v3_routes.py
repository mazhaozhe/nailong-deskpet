"""Current paste handler and document streams with a fixed, offline gateway boundary."""
from contextlib import nullcontext
from datetime import datetime
from io import BytesIO
import json
import os
from pathlib import Path

import pytest

from apps.deskpet.backend import api, notice_document_service as service, notice_model
from apps.deskpet.backend.llm import Outcome

NOW = datetime.fromisoformat("2032-03-02T17:08:00+08:00")
ACTION = "你只帮我把条纹箱搬到北门"
LIMIT = "另外两箱留在原处"
TEXT = ACTION + "，" + LIMIT + "。"
PATHS = ["paste", "file", "bundle", "cached"]
CASES = ["success", "empty", "invalid", "partial", "failed", "agent_empty", "review_failure", "disabled"]


def sync(work):
    with pytest.raises(StopIteration) as done:
        work.send(None)
    return done.value.value


async def immediate(fn, *args):
    return fn(*args)


async def stream(items):
    for item in items:
        yield item


async def collect(events):
    rows = [json.loads(line) async for chunk in events for line in chunk.splitlines()]
    assert rows[-1]["type"] == "result", rows[-1]
    return rows[-1]


def enter(path, mode):
    enabled = api.agent_runtime.AgentRuntime.get_mode()
    if path == "paste":
        req = api.NoticeParseRequest(notice_text=TEXT, mode=mode)
        return sync(api.parse_notice(req, None)).model_dump(mode="json")
    if path == "bundle":
        return sync(collect(service.bundle_events("仅以附件为准。", [("虚构.txt", TEXT.encode())], mode, enabled)))
    cache = service.PageCache()
    key = ("fixture", "text")
    if path == "cached":
        cache.put(key, [service.DocumentPage("正文", TEXT)], 1)
    return sync(collect(service.document_events(BytesIO(TEXT.encode()), "虚构.txt", mode,
                                                agent_enabled=enabled, cache=cache, cache_key=key)))


@pytest.mark.parametrize("path", PATHS)
@pytest.mark.parametrize("case", CASES)
def test_current_entry(monkeypatch, path, case):
    monkeypatch.setattr(service.clock, "real_now", lambda: NOW)
    monkeypatch.setattr(service, "iterate_in_threadpool", stream)
    # The synchronous runner has no AnyIO cancellation scope. File close still runs.
    monkeypatch.setattr(service, "CancelScope", lambda **kwargs: nullcontext())
    monkeypatch.setattr(service, "run_in_threadpool", immediate)
    monkeypatch.setattr(api.agent_runtime.AgentRuntime, "get_mode", staticmethod(lambda: case != "disabled"))
    requests = []
    ids = ["1", "2"] if path == "bundle" else ["1"]
    row = dict(text="把条纹箱搬到北门", evidence_ids=ids[-1:], action_evidence=ACTION)
    agent = case in ("agent_empty", "review_failure", "disabled")
    fallback = case in ("failed", "disabled")

    async def invoke(**kwargs):
        requests.append([kwargs["route"], kwargs["schema"].__name__, kwargs["messages"]])
        if case == "failed" or case == "review_failure" and len(requests) == 2:
            return Outcome(None, True, "隔离传输失败")
        items = [] if case in ("agent_empty", "empty") else [row]
        if case == "partial":
            items += [dict(row, action_evidence="虚构来源")]
        payload = dict(covered_ids=[] if case == "invalid" else ids, items=items)
        return Outcome(kwargs["schema"].model_validate(payload), False, "")

    monkeypatch.setattr(notice_model.gateway, "invoke", invoke)
    if not fallback:
        def forbidden(*args, **kwargs):
            pytest.fail("A valid response went through local semantic extraction")
        monkeypatch.setattr(service, "_local_items", forbidden)
        monkeypatch.setattr(service.notice_rules, "parse_notice_by_rules", forbidden)
    result = enter(path, "agent" if agent else "standard")
    items = result["data"]["items"]
    assert len(requests) == (0 if case == "disabled" else 2 if agent else 1)
    route = ("notice/document/agent-review" if agent else
             "notice/parse" if path == "paste" else "notice/document/parse")
    schemas = [] if case == "disabled" else ["FirstPass", "Revision"] if agent else ["FirstPass"]
    assert [request[:2] for request in requests] == [[route, schema] for schema in schemas]
    if fallback:
        assert result["mode"] == "rules" and result["degraded"]
        assert items and LIMIT in items[0]["text"]
    else:
        assert result["mode"] == ("agent" if agent else "model")
        assert result["degraded"] == (case in ("invalid", "partial", "review_failure"))
        assert result["extraction_stats"]["rules_added"] == 0
        assert result["extraction_stats"]["model_retained"] == len(items)
        if case in ("agent_empty", "empty"):
            assert not items
        else:
            assert [r["text"] for r in items] == [row["text"]]
            assert items[0]["action_evidence"] == ACTION
    if folder := os.environ.get("T21_OUT"):
        (Path(folder) / f"{case}-{path}.json").write_text(
            json.dumps([requests, result], ensure_ascii=False, sort_keys=True), encoding="utf8")


@pytest.mark.parametrize("long", [True, False])
def test_rules_only_document_worker(monkeypatch, long):
    """Cover both dispatch paths with a real disabled Agent and no gateway."""
    from unittest.mock import Mock
    monkeypatch.setattr(notice_model.gateway, "invoke", Mock(side_effect=AssertionError("off")))
    worker = []

    async def record(fn, *args):
        worker.append(True)
        return fn(*args)

    monkeypatch.setattr(service, "run_in_threadpool", record)
    blocks = []
    for i in range(16 if long else 1):
        service._append_block(blocks, TEXT if not i else "本页留白。", f"第{i+1}页")
    result = sync(service._finish_notice(blocks, "agent", False, [], {}, received_at=NOW))
    assert bool(worker) == long
    assert result.mode == "rules" and result.degraded
    row, = result.data.items
    assert LIMIT in row.text and row.source == "第1页"
    if folder := os.environ.get("T21_OUT"):
        (Path(folder) / f"worker-{long}.json").write_text(result.model_dump_json(), encoding="utf8")


@pytest.mark.parametrize("path", PATHS)
def test_standard_switch_off(path, tmp_path, monkeypatch):
    """Use the real settings file and gateway gate, stopping before any provider access."""
    from apps.deskpet.backend import settings, paths, model_counter

    monkeypatch.setenv("DESKPET_DATA_DIR", str(tmp_path))
    assert paths.get_settings_path().parent == tmp_path
    settings.set_switch(settings.SWITCH_OFF)
    assert settings.get_switch() == "off"
    monkeypatch.setattr(service.clock, "real_now", lambda: NOW)
    monkeypatch.setattr(service, "iterate_in_threadpool", stream)
    monkeypatch.setattr(service, "run_in_threadpool", immediate)
    monkeypatch.setattr(service, "CancelScope", lambda **kw: nullcontext())
    gateway = notice_model.gateway
    original = gateway.invoke
    seen = []

    def denied(*args, **kwargs):
        pytest.fail("The off switch must precede key lookup and model selection")

    async def capture(**kwargs):
        seen.append([kwargs["route"], kwargs["schema"].__name__])
        return await original(**kwargs)

    monkeypatch.setattr(gateway, "_key_present", denied)
    monkeypatch.setattr(gateway, "_ensure_model", denied)
    monkeypatch.setattr(gateway, "invoke", capture)
    before = model_counter.total()
    result = enter(path, "standard")
    assert seen == [["notice/parse" if path == "paste" else "notice/document/parse", "FirstPass"]]
    assert model_counter.total() == before
    assert result["mode"] == "rules" and result["degraded"] and "开关=关" in result["degrade_reason"]
    assert LIMIT in result["data"]["items"][0]["text"]
    if folder := os.environ.get("T21_OUT"):
        (Path(folder) / f"off-{path}.json").write_text(
            json.dumps([seen, result], ensure_ascii=False, sort_keys=True), encoding="utf8")

