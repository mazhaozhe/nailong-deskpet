"""Single-owner delivery. Only opaque request identity and state survive restart."""
from __future__ import annotations

import json
import sqlite3
import time
from collections import OrderedDict
from copy import deepcopy
from dataclasses import dataclass
from threading import Lock
from weakref import WeakValueDictionary

from fastapi import HTTPException

from . import chat_preferences, cost, settings, storage

_lock = Lock()
_answers = OrderedDict()
_TTL = 120
_generation = {"chat": 0, "agent": 0}
_pending = WeakValueDictionary()


class _Flight:
    revoked = False


@dataclass(frozen=True)
class _Pending:
    approval_id: str


def _stored(result):
    if isinstance(result, dict) and result.get("status") == "pending_approval":
        # Keep only a pointer. The runtime is the sole owner of the live prompt.
        return _Pending(result["approval_id"])
    return deepcopy(result)


def settle_approval(conn, uid, approval_id, result):
    """A completed continuation replaces its pointer, never its original request."""
    if result.get("status") not in ("ok", "pending_approval"):
        return
    epoch = chat_preferences.version(conn, uid, "agent")
    switch = settings.get_switch()
    now = time.monotonic()
    with _lock:
        for key, entry in _answers.items():
            if key[:2] != (uid, "agent") or entry[3] != _Pending(approval_id):
                continue
            if entry[1:3] == (epoch, switch):
                _answers[key] = now + _TTL, epoch, switch, _stored(result)
                _answers.move_to_end(key)
            return


def invalidate_permissions(*modes):
    """Do not let a delayed completion repopulate a revoked answer cache."""
    with _lock:
        for mode in modes:
            _generation[mode] += 1
        for key in list(_answers):
            if key[1] in modes:
                _answers.pop(key)


def init(conn):
    conn.execute("""CREATE TABLE IF NOT EXISTS chat_delivery (
        uid TEXT NOT NULL REFERENCES users(user_id) ON DELETE CASCADE,
        event TEXT NOT NULL, fingerprint TEXT NOT NULL, state TEXT NOT NULL,
        PRIMARY KEY(uid,event))""")


def forget(uid, mode, session_id=None):
    with _lock:
        for key, flight in list(_pending.items()):
            if key[:2] == (uid, mode) and (session_id is None or key[4] == session_id):
                flight.revoked = True
        for key in list(_answers):
            if key[:2] == (uid, mode) and (session_id is None or key[4] == session_id):
                _answers.pop(key)


def _key(conn, uid, mode, req):
    # Use exact bytes, including case and internal whitespace, with the database-local key.
    value = json.dumps([mode, req.session_id or "", req.message], ensure_ascii=False).encode().hex()
    return (uid, mode, str(req.request_id), storage.chat_message_digest(conn, uid, value),
            req.session_id or "")


def _claim(conn, key):
    uid, mode, event, digest, _session = key
    storage.get_or_create_user(conn, uid)
    with conn:
        conn.execute("BEGIN IMMEDIATE")
        old = conn.execute("SELECT fingerprint,state FROM chat_delivery WHERE uid=? AND event=?",
                           (uid, event)).fetchone()
        if not old:
            if conn.execute("SELECT 1 FROM chat_receipts WHERE user_id=? AND request_id=?", (uid,event)).fetchone():
                raise HTTPException(409, "原请求已处理，旧回复无法恢复。")
            conn.execute("INSERT INTO chat_delivery VALUES(?,?,?,'started')", (uid,event,digest))
            return None
        if old[0] != digest:
            raise HTTPException(409, "请求编号已用于其他会话或内容。")
        if old[1] != "done":
            raise HTTPException(409, "原请求仍在处理或状态未明，未重复发送。")
    with _lock:
        cached = _answers.get(key)
    if cached:
        expires, epoch, switch, result = cached
        if (expires > time.monotonic() and switch == settings.get_switch()
                and epoch == chat_preferences.version(conn, uid, mode)):
            if isinstance(result, _Pending):
                from .agent_runtime import get_runtime
                prompt = get_runtime().pending_prompt(uid, result.approval_id, event)
                if not prompt:
                    raise HTTPException(409, "审批已失效或正在处理，未重复执行。")
                result = prompt
            with _lock:
                if _answers.get(key) is cached:
                    return deepcopy(result)
    raise HTTPException(409, "原请求已处理，回复已失效，未重复发送。")


async def deliver(conn, uid, mode, req, execute):
    if not req.request_id:
        with cost.operation():
            return await execute()
    try:
        key = _key(conn, uid, mode, req)
        epoch = chat_preferences.version(conn, uid, mode)
        switch = settings.get_switch()
        with _lock:
            generation = _generation[mode]
        prior = _claim(conn, key)
        if prior is not None:
            return prior
    except sqlite3.Error as exc:
        raise HTTPException(503, "无法核对本机请求记录，未发送。") from exc

    with cost.operation(f"{uid}/{mode}/{key[2]}"):
        flight = _Flight()
        with _lock:
            _pending[key] = flight
        try:
            result = await execute()
        except BaseException:
            with _lock:
                _pending.pop(key, None)
            raise
    local = result.get("local_only") if isinstance(result, dict) else result.local_only
    if local:
        forget(uid, mode)
    if not local and epoch == chat_preferences.version(conn, uid, mode):
        with _lock:
            now = time.monotonic()
            while _answers and (len(_answers) >= 128 or next(iter(_answers.values()))[0] <= now):
                _answers.popitem(last=False)
            if not flight.revoked and generation == _generation[mode]:
                _answers[key] = now + _TTL, epoch, switch, _stored(result)
    with _lock:
        _pending.pop(key, None)
    with conn:
        conn.execute("UPDATE chat_delivery SET state='done' WHERE uid=? AND event=?", (uid,key[2]))
    return result
