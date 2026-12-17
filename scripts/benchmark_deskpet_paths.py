"""Offline replays for notice evidence checks and chat context. No keys or user data."""

import argparse
from datetime import datetime
import json
import sqlite3
from statistics import median
from time import perf_counter

from apps.deskpet.backend import chat_memory, storage
from apps.deskpet.backend.models import ChecklistItem, NoticeParseResult
from apps.deskpet.backend.notice_document_agent import ground_pasted_tasks


def measure(name, operation, repeats=5, *, scope="component", entry=None, timing="call-to-return"):
    durations = []
    for _ in range(repeats):
        start = perf_counter()
        result = operation()
        durations.append((perf_counter() - start) * 1000)
    print(f"{name}: median {median(durations):.2f} ms, runs {[round(t, 2) for t in durations]} "
          f"[{scope} entry={entry or name} network=off timing={timing} HTTP=off desktop=off]")
    return result


def _notice_input(count):
    lines, items = [], []
    for index in range(count):
        title = f"上传交接档案 {index:04d}"
        when = f"2027-01-{1 + index % 28:02d} 18:30"
        lines.append(f"请在{when}前{title}。")
        items.append(ChecklistItem(text=title, action_evidence=title,
                                   deadline_hint=when + "+08:00", time_evidence=when + "前"))
    return "\n".join(lines), items


def replay_notice(count):
    notice, items = _notice_input(count)
    model = NoticeParseResult(items=items)
    result, restored = measure(f"ground {count}", lambda: ground_pasted_tasks(
        model, notice, "2027-01-01T08:00:00+08:00"),
        scope="historical component", entry="ground_pasted_tasks")
    assert restored == 0
    assert [(t.text, t.deadline_hint, t.needs_review) for t in result.items] == [
        (t.text, t.deadline_hint, False) for t in items]


def replay_current(count):
    """Standalone handler timer. Includes request construction and the fixture gateway."""
    from unittest.mock import patch
    from apps.deskpet.backend import api, clock, llm, notice_model

    text, items = _notice_input(count)
    req = api.NoticeParseRequest(notice_text=text, mode="standard")
    by_title = {item.text: item for item in items}
    now = datetime.fromisoformat("2027-01-01T08:00:00+08:00")

    async def fixture(**kwargs):
        assert kwargs["route"] == "notice/parse" and kwargs["schema"] is notice_model.FirstPass
        payload = json.loads(kwargs["messages"][1]["content"])
        blocks = payload["items"]
        rows = []
        for block in blocks:
            for line in block["text"].splitlines():
                if not line.strip():
                    continue
                title = line.partition("前")[2].rstrip("。")
                item = by_title[title]
                rows.append(dict(text=title, action_evidence=title, evidence_ids=[block["id"]],
                                 deadline=item.deadline_hint, time_evidence=item.time_evidence))
        return llm.Outcome(notice_model.FirstPass(covered_ids=[b["id"] for b in blocks], items=rows), False, "")

    def invoke():
        work = api.parse_notice(req, None)
        try:
            work.send(None)
        except StopIteration as done:
            return done.value
        finally:
            work.close()
        raise RuntimeError("Handler suspended outside the synchronous offline fixture")

    with patch.object(llm.gateway, "invoke", fixture), patch.object(clock, "real_now", return_value=now):
        response = measure(f"handler {count}", invoke, scope="fixture=FirstPass",
                           entry="api.parse_notice", timing="handler-to-return")
    assert response.mode == "model" and response.extraction_stats["rules_added"] == 0
    assert response.extraction_stats["invalid"] == 0
    assert not response.degraded, response.degrade_reason
    assert [(r.text, r.deadline_hint) for r in response.data.items] == [
        (r.text, r.deadline_hint) for r in items]


def replay_chat(count):
    conn = sqlite3.connect(":memory:")
    conn.row_factory = sqlite3.Row
    try:
        storage.init_schema(conn)
        storage.get_growth(conn, "demo")
        with conn:
            conn.executemany(
                "INSERT INTO todos(id,user_id,title,status,created_at,updated_at) "
                "VALUES (?, 'demo', ?, ?, '2027-01-01T00:00:00+08:00', '2027-01-01T00:00:00+08:00')",
                ((str(i), f"task-{i}", "pending" if i % 5 == 0 else "done") for i in range(count)))
        facts = measure(f"chat {count}", lambda: chat_memory.collect_facts(conn, "demo"),
                        entry="chat_memory.collect_facts")
        print(f"reported pending {facts.pending_count}, expected {len(range(0, count, 5))}")
        assert facts.pending_count == len(range(0, count, 5))
    finally:
        conn.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--current", action="store_true", help="Also time the separate offline notice handler")
    args = parser.parse_args()
    replay_chat(5000)
    replay_notice(300)
    if args.current:
        replay_current(300)
