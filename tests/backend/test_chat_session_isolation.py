from concurrent.futures import ThreadPoolExecutor

from apps.deskpet.backend.chat_memory import ChatSessionMemory, SESSION_TTL_SECONDS


def test_ttl_refresh_does_not_resurrect_an_expired_session():
    now = [0.0]
    sessions = ChatSessionMemory(timer=lambda: now[0])
    for key in ["stay", "expire"]:
        sessions.append("u", key, "user", "first")
    now[0] = 60
    sessions.append("u", "stay", "assistant", "second")
    now[0] = SESSION_TTL_SECONDS + 1
    sessions.append("u", "expire", "user", "new")
    assert [x["content"] for x in sessions.history("u", "expire")] == ["new"]
    assert len(sessions.history("u", "stay")) == 2
    assert sessions.history("someone_else", "stay") == []
    assert sessions.history("u", "unknown") == []


def test_session_keeps_exchange_pairs_atomic_under_concurrency():
    sessions = ChatSessionMemory()
    with ThreadPoolExecutor(max_workers=6) as pool:
        list(pool.map(lambda i: sessions.append_exchange("u","s",str(i),"reply "+str(i)), range(300)))
    rows = sessions.history("u","s")
    assert len(rows) == 12
    for user, reply in zip(rows[::2], rows[1::2]):
        assert user["role"] == "user" and reply["role"] == "assistant"
        assert reply["content"] == "reply " + user["content"]
    rows[0]["content"] = "changed"
    assert sessions.history("u","s")[0]["content"] != "changed"
    sessions.reset()
    assert not sessions.history("u","s")
