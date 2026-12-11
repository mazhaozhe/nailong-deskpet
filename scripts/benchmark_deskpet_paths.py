"""Offline replays for notice evidence checks and chat context. No keys or user data."""

import sqlite3
from statistics import median
from time import perf_counter

from apps.deskpet.backend import chat_memory, storage
from apps.deskpet.backend.models import ChecklistItem, NoticeParseResult
from apps.deskpet.backend.notice_document_agent import ground_pasted_tasks


def measure(name, operation, repeats=5):
    durations = []
    for _ in range(repeats):
        start = perf_counter()
        result = operation()
        durations.append((perf_counter() - start) * 1000)
    print(f"{name}: median {median(durations):.2f} ms, runs {[round(t, 2) for t in durations]}")
    return result


def replay_notice(count):
    lines, items = [], []
    for index in range(count):
        title = f"上传交接档案 {index:04d}"
        when = f"2027-01-{1 + index % 28:02d} 18:30"
        lines.append(f"请在{when}前{title}。")
        items.append(ChecklistItem(text=title, action_evidence=title,
                                   deadline_hint=when + "+08:00", time_evidence=when + "前"))
    notice = "\n".join(lines)
    model = NoticeParseResult(items=items)
    result, restored = measure(f"ground {count}", lambda: ground_pasted_tasks(
        model, notice, "2027-01-01T08:00:00+08:00"))
    assert restored == 0
    assert [(t.text, t.deadline_hint, t.needs_review) for t in result.items] == [
        (t.text, t.deadline_hint, False) for t in items]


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
        facts = measure(f"chat {count}", lambda: chat_memory.collect_facts(conn, "demo"))
        print(f"reported pending {facts.pending_count}, expected {len(range(0, count, 5))}")
        assert facts.pending_count == len(range(0, count, 5))
    finally:
        conn.close()


if __name__ == "__main__":
    replay_chat(5000)
    replay_notice(300)
