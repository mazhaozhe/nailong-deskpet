"""The list endpoint reads live rows with the requesting user's identity."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from uuid import uuid4

from fastapi.testclient import TestClient
import pytest
import sqlite3

from apps.deskpet.backend import storage
from apps.deskpet.backend.app import create_app


def test_list_uses_a_read_only_connection_closed_at_shutdown(monkeypatch, tmp_path):
    monkeypatch.setattr(storage, "DB_PATH", tmp_path / "isolated.db")
    app = create_app()
    people = [str(uuid4()) for _ in range(3)]
    with TestClient(app) as client:
        def titles(uid):
            res = client.get("/api/todos", headers={"X-User-Id": uid})
            return [todo["title"] for todo in res.raise_for_status().json()["data"]]

        assert not titles(people[0])
        with closing(storage.get_connection()) as writer:
            for who in people:
                storage.create_todo(writer, who, title=who, deadline=None, gap="none", source="manual")
        with ThreadPoolExecutor(6) as pool:
            assert list(pool.map(titles, people * 8)) == [[who] for who in people * 8]
        reader = app.state.todo_reader
        assert reader.execute("PRAGMA query_only").fetchone()[0] == 1
        with closing(storage.get_connection()) as writer, writer:
            writer.execute("DELETE FROM todos WHERE user_id=?", (people[0],))
        assert not titles(people[0])
        assert titles(people[1]) == [people[1]]
    assert app.state.todo_reader is None
    with pytest.raises(sqlite3.ProgrammingError):
        reader.execute("SELECT 1")
