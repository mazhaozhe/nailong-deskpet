"""apps.deskpet.backend.storage —— SQLite 存储层（落地实现）

为什么 SQLite（理由是并发）：
    JSON 并发写会丢数据，要自己造文件锁轮子。
    SQLite WAL 模式：读不阻塞写、写不阻塞读，多请求并发不互锁。
    busy_timeout：遇锁自动等。单文件部署零运维。

隔离口径：
    所有业务表带 user_id 列，按用户隔离。
    user_id 来源 = 前端 localStorage UUID（见 auth.py），不是访问口令
    （v6.1 单机 exe 口径：无公网暴露面，UUID 只管「你是谁」，
    每人一份本地库；访问口令/团队 Key 口径已作废）。
"""

from __future__ import annotations

import hashlib
import re
import unicodedata
import json
import os
import sqlite3
import uuid
from datetime import datetime
from pathlib import Path
from typing import Any, Optional

from apps.deskpet.backend import clock, intimacy
from apps.deskpet.backend.notice_sittings import named_sitting
from apps.deskpet.backend.paths import get_data_dir
from apps.deskpet.backend.models import (
    GrowthState, TodoItem, TodoStatus,
)

from apps.deskpet.backend.intimacy import ChatRequestConflict

# 业务库跟导出物 / 缓存 / 设置走同一个用户数据目录（阶段 7 打包收口）：
# 原来写死 Path("data/deskpet.db") 是相对 cwd 的，装到 C:\Program Files 这类
# 只读安装目录时 cwd 写不进，新建待办当场失败。Electron 启动后端时注入
# DESKPET_DATA_DIR = userData/deskpet，这里直接复用同一入口，不再各写一份路径。
DB_PATH = get_data_dir() / "deskpet.db"
BUSY_TIMEOUT_MS = 5000


SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS users (
    user_id     TEXT PRIMARY KEY,
    first_seen  TEXT NOT NULL,
    created_at  TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS todos (
    id          TEXT PRIMARY KEY,
    user_id     TEXT NOT NULL REFERENCES users(user_id),
    title       TEXT NOT NULL,
    deadline    TEXT,
    time_hint   TEXT,
    gap         TEXT DEFAULT '',
    status      TEXT NOT NULL DEFAULT 'pending',
    source      TEXT NOT NULL DEFAULT 'manual',
    created_at  TEXT NOT NULL,
    updated_at  TEXT NOT NULL,
    done_at     TEXT
);
CREATE INDEX IF NOT EXISTS idx_todos_user_deadline ON todos(user_id, deadline);
CREATE INDEX IF NOT EXISTS idx_todos_user_status   ON todos(user_id, status);

CREATE TABLE IF NOT EXISTS notice_confirmations (
    user_id         TEXT NOT NULL REFERENCES users(user_id),
    confirmation_id TEXT NOT NULL,
    todo_ids         TEXT NOT NULL DEFAULT '[]',
    PRIMARY KEY (user_id, confirmation_id)
);

CREATE TABLE IF NOT EXISTS growth (
    user_id       TEXT PRIMARY KEY REFERENCES users(user_id),
    intimacy      INTEGER NOT NULL DEFAULT 0,
    mood          INTEGER NOT NULL DEFAULT 100,
    updated_at    TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS access_log (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    granted     INTEGER NOT NULL,
    user_id     TEXT,
    ip_hint     TEXT DEFAULT '',
    at          TEXT NOT NULL
);
"""


# ===========================================================================
# 连接
# ===========================================================================
def get_connection(db_path: Path | None = None) -> sqlite3.Connection:
    path = db_path or DB_PATH
    path.parent.mkdir(parents=True, exist_ok=True)
    # check_same_thread=False：FastAPI 异步框架在不同线程调度请求，
    # 每请求独立连接 + WAL 模式下安全（WAL 允许并发读写）。
    conn = sqlite3.connect(str(path), timeout=BUSY_TIMEOUT_MS / 1000,
                           check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute(f"PRAGMA busy_timeout={BUSY_TIMEOUT_MS}")
    conn.execute("PRAGMA foreign_keys=ON")
    return conn


def _has_todo_time_hint(conn: sqlite3.Connection) -> bool:
    return any(column[1] == "time_hint" for column in conn.execute("PRAGMA table_info(todos)"))


def init_schema(conn: sqlite3.Connection) -> None:
    from . import chat_preferences, chat_delivery_v3
    chat_delivery_v3.init(conn)
    chat_preferences.init(conn)
    conn.execute("""CREATE TABLE IF NOT EXISTS todo_requests (
        user_id TEXT NOT NULL REFERENCES users(user_id) ON DELETE CASCADE,
        request_id TEXT NOT NULL, fingerprint TEXT NOT NULL, todo_id TEXT NOT NULL,
        PRIMARY KEY (user_id, request_id))""")
    conn.execute("""CREATE TABLE IF NOT EXISTS notice_requests (
        user_id TEXT NOT NULL, confirmation_id TEXT NOT NULL, digest TEXT,
        fingerprint TEXT NOT NULL, PRIMARY KEY(user_id, confirmation_id))""")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_notice_digest ON notice_requests(user_id, digest)")
    if intimacy.schema_is_current(conn) and _has_todo_time_hint(conn) and conn.execute(
            "SELECT count(*) FROM sqlite_master WHERE type='index' AND name IN ('idx_pending_created','idx_pending_due')").fetchone()[0] == 2:
        return
    with conn:
        conn.execute("BEGIN IMMEDIATE")
        if not intimacy.schema_is_current(conn):
            legacy = conn.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name='users'"
            ).fetchone()
            if legacy:
                intimacy.backup_legacy_db(conn)
            for statement in SCHEMA_SQL.strip().rstrip(";").split(";"):
                conn.execute(statement)
            intimacy.migrate(conn, clock.real_now())
        if not _has_todo_time_hint(conn):
            conn.execute("ALTER TABLE todos ADD COLUMN time_hint TEXT")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_pending_created ON todos(user_id,created_at) WHERE status='pending'")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_pending_due ON todos(user_id,created_at) "
                     "WHERE status='pending' AND deadline IS NOT NULL")


# ===========================================================================
# Users
# ===========================================================================
def get_or_create_user(conn: sqlite3.Connection, user_id: str) -> tuple[datetime, bool]:
    """现有用户沿用 first_seen，新用户优先使用本机安装记录。"""
    existing = get_first_seen(conn, user_id)
    if existing is not None:
        return existing, False
    now = clock.real_now()
    first_seen = _installed_at(user_id, now) or now
    inserted = conn.execute(
        "INSERT INTO users(user_id, first_seen, created_at) VALUES(?,?,?) "
        "ON CONFLICT(user_id) DO NOTHING",
        (user_id, clock.to_iso(first_seen), clock.to_iso(now))).rowcount == 1
    conn.commit()
    if inserted:
        return first_seen, True
    first_seen = get_first_seen(conn, user_id)
    assert first_seen is not None
    return first_seen, False


def get_first_seen(conn: sqlite3.Connection, user_id: str) -> Optional[datetime]:
    row = conn.execute("SELECT first_seen FROM users WHERE user_id=?",
                       (user_id,)).fetchone()
    if row:
        return intimacy.aware(row["first_seen"])
    return None


def _installed_at(user_id: str, now: datetime) -> datetime | None:
    if os.environ.get("DESKPET_LOCAL_UID") != user_id:
        return None
    try:
        stamp = clock.parse_iso(os.environ.get("DESKPET_INSTALLED_AT", ""))
    except ValueError:
        return None
    if stamp.tzinfo is None or stamp > now:
        return None
    return stamp


# ===========================================================================
# Todos
# ===========================================================================
def create_todo(conn: sqlite3.Connection, user_id: str, *,
                title: str, deadline: Optional[datetime], gap: str,
                source: str, request_id: str | None = None) -> TodoItem:
    get_or_create_user(conn, user_id)  # 确保用户存在（外键约束）
    with conn:
        if request_id:
            payload = json.dumps([title, deadline, gap, source], default=str, ensure_ascii=False)
            fingerprint = hashlib.sha256(payload.encode()).hexdigest()
            conn.execute("BEGIN IMMEDIATE")
            old = conn.execute(
                "SELECT fingerprint,todo_id FROM todo_requests WHERE user_id=? AND request_id=?",
                (user_id, request_id)).fetchone()
            if old:
                if old["fingerprint"] != fingerprint:
                    raise ConfirmationConflict("这次添加的内容已更改，请核对待办。")
                saved = get_todo(conn, user_id, old["todo_id"])
                if saved is None:
                    raise ConfirmationConflict("原待办已删除，未再次添加。")
                return saved
        item = _insert_todo(conn, user_id, title=title, deadline=deadline, gap=gap, source=source)
        if request_id:
            conn.execute("INSERT INTO todo_requests (user_id,request_id,fingerprint,todo_id) VALUES (?,?,?,?)",
                         (user_id, request_id, fingerprint, item.id))
        return item


def create_notice_todos(conn: sqlite3.Connection, user_id: str, *,
                        items: list[tuple[str, datetime | None, str | None]],
                        confirmation_id: str | None) -> list[TodoItem]:
    return confirm_notice(conn, user_id, items=items, confirmation_id=confirmation_id)[0]


class ConfirmationConflict(ValueError):
    pass


def _notice_title(text):
    title = " ".join(unicodedata.normalize("NFC", text).split())
    # Only compare inside a single source digest. Retain recipient, quantity and channel.
    return re.sub(r"^(?:请)?(?:将|把)([^，。；,]{1,60}?)(上传|提交|发送|寄送|交)(?=到|至|给|$)",
                  r"\2\1", title)


_SITTING = re.compile(
    r"(?:(?P<day>\d{4}-\d\d-\d\d)(?: |$))?"
    r"(?:(?P<clock>(?:[01]\d|2[0-3]):[0-5]\d)|(?P<period>凌晨|清晨|早上|上午|中午|下午|傍晚|晚上|晚间))?"
)


def _distinct_sittings(first, second):
    """Only comparable schedules can bypass confirmation of a potential duplicate."""
    if not first or not second or first == second:
        return False
    if (one := named_sitting(first)) and (two := named_sitting(second)):
        return (one["day"].isascii() and two["day"].isascii()
                and one["event"] == two["event"]
                and (one["day"] != two["day"] or one["session"] != two["session"]))
    a, b = _SITTING.fullmatch(first), _SITTING.fullmatch(second)
    if not a or not b or bool(a["day"]) != bool(b["day"]):
        return False
    if a["day"] != b["day"]:
        return True
    if a["clock"] and b["clock"]:
        return a["clock"] != b["clock"]
    if a["period"] and b["period"]:
        return a["period"].replace("晚间", "晚上") != b["period"].replace("晚间", "晚上")
    return False


def confirm_notice(conn, user_id, *, items, confirmation_id, notice_digest=None, duplicate_policy="ask"):
    """Serialize the decision and write. Old clients without a digest retain independent submissions."""
    if not items and confirmation_id is None:
        return [], []
    fingerprint = hashlib.sha256(json.dumps([notice_digest, items, duplicate_policy],
                                             default=str, ensure_ascii=False).encode()).hexdigest()
    get_or_create_user(conn, user_id)
    with conn:
        conn.execute("BEGIN IMMEDIATE")
        key = (user_id, confirmation_id or str(uuid.uuid4()))
        receipt = conn.execute(
            "SELECT todo_ids, fingerprint FROM notice_confirmations LEFT JOIN notice_requests "
            "USING(user_id,confirmation_id) WHERE user_id=? AND confirmation_id=?", key).fetchone()
        if receipt:
            if receipt["fingerprint"] and receipt["fingerprint"] != fingerprint:
                raise ConfirmationConflict("确认编号已用于另一份清单")
            return [todo for tid in json.loads(receipt["todo_ids"])
                    if (todo := get_todo(conn, user_id, tid)) is not None], []

        if notice_digest and duplicate_policy != "create":
            rows = conn.execute(
                "SELECT t.* FROM notice_requests r JOIN notice_confirmations c USING(user_id,confirmation_id) "
                "JOIN json_each(c.todo_ids) j JOIN todos t ON t.id=j.value AND t.user_id=r.user_id "
                "WHERE r.user_id=? AND r.digest=? AND t.status='pending'", (user_id, notice_digest))
            active = {}
            for row in rows:
                active.setdefault(_notice_title(row["title"]), []).append(_row_to_todo(row))

            conflicts = {}
            fresh = []
            for item in items:
                existing = [todo for todo in active.get(_notice_title(item[0]), ())
                            if not _distinct_sittings(item[2], todo.time_hint)]
                if existing:
                    conflicts.update((todo.id, todo) for todo in existing)
                else:
                    fresh.append(item)
            if conflicts and duplicate_policy == "ask":
                return [], list(conflicts.values())
            items = fresh
        confirmation_id = key[1]
        conn.execute("INSERT INTO notice_confirmations(user_id, confirmation_id) VALUES (?,?)", key)
        conn.execute("INSERT INTO notice_requests VALUES (?,?,?,?)", (*key, notice_digest, fingerprint))
        created = [
            _insert_todo(conn, user_id, title=title, deadline=deadline, gap="", source="notice", time_hint=time_hint)
            for title, deadline, time_hint in items
        ]
        if confirmation_id is not None:
            conn.execute(
                "UPDATE notice_confirmations SET todo_ids=? WHERE user_id=? AND confirmation_id=?",
                (json.dumps([todo.id for todo in created]), user_id, confirmation_id))
        return created, []


def _insert_todo(conn: sqlite3.Connection, user_id: str, *,
                 title: str, deadline: datetime | None, gap: str, source: str,
                 time_hint: str | None = None) -> TodoItem:
    tid = str(uuid.uuid4())
    now = clock.real_now()
    item = TodoItem(
        id=tid, user_id=user_id, title=title,
        deadline=deadline, time_hint=time_hint, gap=gap,
        status=TodoStatus.PENDING, source=source,
        created_at=now, updated_at=now)
    conn.execute(
        "INSERT INTO todos(id,user_id,title,deadline,time_hint,gap,status,source,"
        "created_at,updated_at,done_at) VALUES(?,?,?,?,?,?,?,?,?,?,?)",
        (item.id, item.user_id, item.title,
         clock.to_iso(deadline) if deadline else None, item.time_hint, item.gap,
         item.status.value, item.source,
         clock.to_iso(item.created_at), clock.to_iso(item.updated_at), None))
    # 返回重读后的行：deadline 已走 to_iso 补时区，响应与库里口径一致
    # （naive hint 落库补 +08:00 后，confirm 响应不再裸奔 naive 值）
    stored = get_todo(conn, user_id, tid)
    assert stored is not None
    return stored


def chat_profile(conn: sqlite3.Connection, user_id: str) -> tuple[int, float]:
    """聊天仅需天数和当前分数，无需计算全部逾期门槛、解锁记录和动效。"""
    first_seen = get_first_seen(conn, user_id)
    state = intimacy.state_for(conn, user_id)
    if first_seen is None or state is None:
        growth = get_growth(conn, user_id)
        return growth.days_known, growth.intimacy
    return clock.known_days(first_seen, clock.real_now()), state["score"] / intimacy.UNIT


def pending_summary(conn: sqlite3.Connection, user_id: str, limit: int, *, times=None,
                    offset: int = 0, include_nearest: bool = True) -> tuple[int, list[str], tuple[str, datetime] | None]:
    """Keep count, preview and deadline rows in the same SQLite statement snapshot."""
    query = "SELECT 0, count(*), NULL FROM todos INDEXED BY idx_pending_created WHERE user_id=? AND status='pending'"
    params = [user_id]
    if limit > 0:
        query += """ UNION ALL SELECT 1, title, deadline FROM (
            SELECT title, deadline FROM todos INDEXED BY idx_pending_created WHERE user_id=? AND status='pending'
            ORDER BY created_at, rowid LIMIT ? OFFSET ?)"""
        params.extend((user_id, limit, max(0, offset)))
    if include_nearest:
        # Legacy timestamps may have different UTC offsets. Preserve instant comparison and tie order.
        query += """ UNION ALL SELECT 2, title, deadline FROM (
            SELECT title, deadline FROM todos INDEXED BY idx_pending_due
            WHERE user_id=? AND status='pending' AND deadline IS NOT NULL ORDER BY created_at, rowid)"""
        params.append(user_id)
    rows = conn.execute(query, params)
    count = rows.fetchone()[1]
    titles = []
    nearest = None
    for kind, title, deadline in rows:
        if kind == 1:
            titles.append(title)
            if times is not None:
                times.append(clock.format_local_deadline(intimacy.aware(deadline)) if deadline else "")
        elif deadline:
            stamp = intimacy.aware(deadline)
            if nearest is None or stamp < nearest[1]:
                nearest = (title, stamp)
    return count, titles, nearest


def list_todos(conn: sqlite3.Connection, user_id: str) -> list[TodoItem]:
    rows = conn.execute(
        "SELECT * FROM todos WHERE user_id=? ORDER BY created_at", (user_id,))
    return [_row_to_todo(r) for r in rows]


def get_todo(conn: sqlite3.Connection, user_id: str,
             todo_id: str) -> Optional[TodoItem]:
    row = conn.execute(
        "SELECT * FROM todos WHERE user_id=? AND id=?", (user_id, todo_id)
    ).fetchone()
    return _row_to_todo(row) if row else None


def update_todo(conn: sqlite3.Connection, user_id: str, todo_id: str,
                **fields) -> Optional[TodoItem]:
    with conn:
        conn.execute("BEGIN IMMEDIATE")
        existing = get_todo(conn, user_id, todo_id)
        if not existing:
            return None
        now = clock.real_now()
        intimacy.ensure_state(conn, user_id, now)
        intimacy.settle_overdue(conn, user_id, now)
        values: dict[str, Any] = {}
        for field in ("title", "gap"):
            if fields.get(field) is not None:
                values[field] = fields[field]
        if "deadline" in fields:
            deadline = fields["deadline"]
            values["deadline"] = clock.to_iso(deadline) if deadline is not None else None
        if "time_hint" in fields:
            values["time_hint"] = fields["time_hint"]
        if values.get("title") is not None and "gap" not in values and (
            existing.source == "notice" and existing.gap == existing.title
        ):
            values["gap"] = ""
        new_status = fields.get("status")
        completed = new_status == TodoStatus.DONE and existing.status != TodoStatus.DONE
        if new_status is not None:
            values["status"] = TodoStatus(new_status).value
            if completed:
                values["done_at"] = clock.to_iso(now)
            elif new_status == TodoStatus.PENDING:
                if existing.status == TodoStatus.DONE or existing.done_at is not None:
                    # A downgraded client can leave a completion without a new ledger receipt.
                    intimacy.apply_event(conn, user_id, f"todo_done:{todo_id}", "legacy_complete",
                                         "todo_base", 0, existing.done_at or now, now)
                values["done_at"] = None
        if not values:
            return existing
        values["updated_at"] = clock.to_iso(now)
        assignments = ", ".join(f"{field}=?" for field in values)
        conn.execute(
            f"UPDATE todos SET {assignments} WHERE user_id=? AND id=?",
            (*values.values(), user_id, todo_id),
        )
        if completed:
            intimacy.complete_todo(conn, user_id, todo_id, existing.deadline, now)
        return get_todo(conn, user_id, todo_id)


def delete_todo(conn: sqlite3.Connection, user_id: str, todo_id: str) -> bool:
    with conn:
        conn.execute("BEGIN IMMEDIATE")
        if get_todo(conn, user_id, todo_id) is None:
            return False
        now = clock.real_now()
        intimacy.ensure_state(conn, user_id, now)
        intimacy.settle_overdue(conn, user_id, now)
        conn.execute("DELETE FROM todos WHERE user_id=? AND id=?", (user_id, todo_id))
        return True


def _row_to_todo(row: sqlite3.Row) -> TodoItem:
    return TodoItem(
        id=row["id"], user_id=row["user_id"], title=row["title"],
        deadline=intimacy.aware(row["deadline"]) if row["deadline"] else None,
        time_hint=row["time_hint"],
        gap=row["gap"] or "",
        status=TodoStatus(row["status"]),
        source=row["source"],
        created_at=intimacy.aware(row["created_at"]),
        updated_at=intimacy.aware(row["updated_at"]),
        done_at=intimacy.aware(row["done_at"]) if row["done_at"] else None)


# ===========================================================================
# Growth
# ===========================================================================
def get_growth(conn: sqlite3.Connection, user_id: str) -> GrowthState:
    """读取当前账本。首次访问时初始化本机身份对应的成长状态。"""
    first_seen, _ = get_or_create_user(conn, user_id)
    with conn:
        initialized = intimacy.state_for(conn, user_id) is not None
        conn.execute("BEGIN" if initialized else "BEGIN IMMEDIATE")
        now = clock.real_now()
        if not initialized:
            intimacy.ensure_state(conn, user_id, now)
        return _growth_snapshot(conn, user_id, first_seen, now)


def _growth_snapshot(conn: sqlite3.Connection, user_id: str, first_seen: datetime,
                     now: datetime) -> GrowthState:
    days = clock.known_days(first_seen, now)
    todo_count = conn.execute("SELECT COUNT(*) FROM todos WHERE user_id=?", (user_id,)).fetchone()[0]
    legacy = conn.execute("SELECT mood FROM growth WHERE user_id=?", (user_id,)).fetchone()
    return GrowthState(
        user_id=user_id,
        first_seen=first_seen,
        days_known=days,
        memory_count=todo_count,
        mood=legacy["mood"] if legacy else 100,
        stage=clock.stage_for_days(days),
        **intimacy.snapshot(conn, user_id, now),
    )


def sync_growth(conn: sqlite3.Connection, user_id: str, *, panel_open: bool = False) -> GrowthState:
    first_seen, _ = get_or_create_user(conn, user_id)
    with conn:
        conn.execute("BEGIN IMMEDIATE")
        now = clock.real_now()
        intimacy.ensure_state(conn, user_id, now)
        intimacy.settle_overdue(conn, user_id, now)
        if panel_open:
            score = intimacy.state_for(conn, user_id)["score"]
            intimacy.enqueue_action(conn, user_id, "welcome", now, visible=score >= 40 * intimacy.UNIT)
        return _growth_snapshot(conn, user_id, first_seen, now)


def chat_message_digest(conn: sqlite3.Connection, user_id: str, message: str) -> str:
    return intimacy.chat_digest(conn, user_id, message)


def validate_chat_request(conn: sqlite3.Connection, user_id: str, message: str,
                          request_id: str | None) -> None:
    if request_id:
        digest = chat_message_digest(conn, user_id, message)
        intimacy.seen_chat_request(conn, user_id, request_id, digest)


def record_chat_reply(conn: sqlite3.Connection, user_id: str, message: str | None,
                      request_id: str | None, *, digest: str | None = None) -> GrowthState:
    first_seen, _ = get_or_create_user(conn, user_id)
    with conn:
        conn.execute("BEGIN IMMEDIATE")
        now = clock.real_now()
        intimacy.ensure_state(conn, user_id, now)
        intimacy.settle_overdue(conn, user_id, now)
        if digest is None and message and message.strip():
            digest = chat_message_digest(conn, user_id, message)
        if digest is not None:
            intimacy.record_chat(conn, user_id, now, digest, request_id)
        return _growth_snapshot(conn, user_id, first_seen, now)


def claim_growth_action(conn: sqlite3.Connection, user_id: str, event_id: str) -> bool:
    with conn:
        conn.execute("BEGIN IMMEDIATE")
        if intimacy.state_for(conn, user_id) is None:
            return False
        return intimacy.claim_action(conn, user_id, event_id, clock.real_now())


# ===========================================================================
# Access log
# ===========================================================================
def log_access(conn: sqlite3.Connection, *, granted: bool,
               user_id: str = "", ip_hint: str = "") -> None:
    conn.execute(
        "INSERT INTO access_log(granted,user_id,ip_hint,at) VALUES(?,?,?,?)",
        (1 if granted else 0, user_id or None, ip_hint,
         clock.to_iso(clock.real_now())))
    conn.commit()
