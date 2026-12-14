"""Real local parsing. Preserve every progress line, source and request boundary."""
import asyncio
from io import BytesIO
import json
from threading import get_ident

from apps.deskpet.backend import notice_document_service as service
from apps.deskpet.backend.notice_documents import DocumentPage


def _cached(texts):
    pages = [DocumentPage(f"第 {i} 页", text) for i, text in enumerate(texts, 1)]
    cache = service.PageCache()
    cache.put(("alice", ".pdf", "test"), pages, len(pages))
    return cache


async def _read(cache):
    upload = BytesIO()
    chunks = [chunk async for chunk in service.document_events(
        upload, "test.pdf", "agent", agent_enabled=False, cache=cache,
        cache_key=("alice", ".pdf", "test"))]
    assert upload.closed
    events = [json.loads(line) for chunk in chunks for line in chunk.splitlines()]
    assert events[-1]["type"] == "result"
    return chunks, events


def test_cached_pages_stream_all_progress_without_one_send_per_page():
    cache = _cached(["请上传红色封面。"] * 65 + ["请提交蓝色封底。"])
    chunks, events = asyncio.run(_read(cache))
    assert [e["processed"] for e in events[:-2]] == list(range(67))
    assert json.loads(chunks[0])["processed"] == 0
    assert events[-2]["stage"] == "review" and events[-2]["processed"] == 66
    first, last = events[-1]["data"]["items"]
    assert len(first["sources"]) == 65 and last["source"] == "第 66 页"
    assert len(chunks) < 20


def test_batch_parsing_off_loop_reuses_only_in_request(monkeypatch):
    cache = _cached(["请提交图册。"] * 64 + ["请提交说明。"])
    original = service.notice_rules.parse_notice_by_rules
    calls = []

    def measured(text, **kwargs):
        calls.append((text, get_ident()))
        return original(text, **kwargs)

    monkeypatch.setattr(service.notice_rules, "parse_notice_by_rules", measured)
    for _ in range(2):
        calls.clear()
        _, events = asyncio.run(_read(cache))
        assert len(events[-1]["data"]["items"]) == 2
        assert len(calls) == 2
        assert all(thread != get_ident() for _, thread in calls)


def test_cancel_cached_stream_revokes_upload_but_not_previous_clean_read():
    async def stop():
        cache = _cached(["请提交图册。"] * 32)
        key = ("alice", ".pdf", "test")
        upload = BytesIO()
        stream = service.document_events(upload, "test.pdf", "agent", agent_enabled=False,
                                         cache=cache, cache_key=key)
        await anext(stream)
        await anext(stream)
        await stream.aclose()
        assert upload.closed and len(cache.get(key)) == 32

    asyncio.run(stop())
