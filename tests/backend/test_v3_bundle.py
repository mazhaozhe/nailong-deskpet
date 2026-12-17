from uuid import uuid4
import json
import pytest
from fastapi.testclient import TestClient
from apps.deskpet.backend import storage, settings, model_counter
from apps.deskpet.backend.app import create_app


@pytest.fixture
def local(tmp_path, monkeypatch):
    monkeypatch.setenv("DESKPET_DATA_DIR", str(tmp_path))
    monkeypatch.setattr(storage, "DB_PATH", tmp_path / "combo.db")
    settings.set_switch("off")
    model_counter.reset()
    with TestClient(create_app(), headers={"X-User-Id": str(uuid4())}) as client:
        yield client
    assert model_counter.total() == 0


def pack(text, *files):
    meta = dict(version=1, text=text, files=[dict(name=name, size=len(body)) for name, body in files])
    return json.dumps(meta).encode() + b"\n" + b"".join(body for name, body in files)


def read(local, payload):
    r = local.post("/api/notice/bundle", content=payload).raise_for_status()
    result = json.loads(r.text.splitlines()[-1])
    assert result["type"] == "result" and result["mode"] == "rules"
    return result


def test_explicit_sources_and_removal(local):
    a = ("材料.txt", "请上传报名表。".encode())
    b = ("材料.txt", "请提交实验报告。".encode())
    first = read(local, pack("请领取钥匙。", a, b))
    assert len(first["data"]["items"]) == 3
    assert len({item["source"] for item in first["data"]["items"]}) == 3
    assert not first["warnings"]
    revised = read(local, pack("请领取钥匙。", b))
    assert "报名表" not in str(revised)
    assert not local.get("/api/todos").json().get("items")


def test_missing_and_truncated_material(local):
    message = pack("请领取钥匙。", ("空.txt", b""), ("单.txt", "请上传签到表。".encode()))
    data = read(local, message)
    assert data["warnings"] and data["degraded"] and len(data["data"]["items"]) == 2
    for bad in [message[:-1], message+b"x", pack("请领取钥匙。", ("../test.txt", b"a"))]:
        assert local.post("/api/notice/bundle", content=bad).status_code == 400


def test_different_material_dates_do_not_bleed(local, monkeypatch):
    from datetime import datetime
    from apps.deskpet.backend import clock
    monkeypatch.setattr(clock, "real_now", lambda: datetime.fromisoformat("2031-08-02T13:00:00+08:00"))
    a = ("表.txt", "通知日期2031年7月2日。请在明天16:00前上传报名表。".encode())
    b = ("表.txt", "请在明天15:00前提交实验报告。".encode())
    for files in ((a,b), (b,a)):
        data = read(local, pack("请在明天17:00前领取钥匙。", *files))
        # Same rule as test_relative_rules_require_one_publication_date.
        items = data["data"]["items"]
        assert len(items) == 3
        assert [x["deadline_hint"] for x in items if x["deadline_hint"]] == ["2031-07-03T16:00:00+08:00"]
        assert sorted(x["time_hint"] for x in items if not x["deadline_hint"]) == [
            "2031-08-03 15:00 之前", "2031-08-03 17:00 之前"]
        assert data["material_context"] == "v3.1/2031-08-02"

