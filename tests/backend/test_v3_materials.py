"""Synthetic extracted TXT blocks, no network or model. Reopen uses a temporary database."""
from datetime import datetime

import pytest
from apps.deskpet.backend import notice_document_service as service


def preview(parts):
    text, *files = parts
    blocks = []
    service._append_block(blocks, text, "补充文字")
    for i, (name, data) in enumerate(files, 1):
        service._append_block(blocks, data.decode(), f"附件 {i} · {name} · 正文")
    work = service._finish_notice(blocks, "agent", False, [], {},
                                  received_at=datetime.fromisoformat("2031-05-12T12:00:00+08:00"))
    with pytest.raises(StopIteration) as result:
        work.send(None)
    return result.value.value.model_dump(mode="json")


@pytest.mark.parametrize("reverse", [False, True])
def test_correction_can_precede_the_original(reverse):
    original = ("通知.txt", "给接班的你\nR-18 明早录制雨声 15 分钟。\nR-19 明晚拍摄海岸 9 分钟。".encode())
    change = ("通知.txt", "R-18 雨声改到后天下午，时长改为 23 分钟。".encode())
    data = preview(("R-19 海岸取消。", *((change, original) if reverse else (original, change))))
    item, = data["data"]["items"]
    assert "R-18" in item["text"] and "23 分钟" in item["text"]
    assert "下午" in item["time_hint"] and len(item["sources"]) == 2
    assert not item["deadline_hint"]


@pytest.mark.parametrize("reverse", [False, True])
def test_supplement_changes_only_named_task(reverse):
    a = ("项目.txt", "请在2032年5月3日16:00前上传红色登记表。".encode())
    b = ("项目.txt", "请在2032年5月3日17:00前上传蓝色登记表。".encode())
    data = preview(("更正：红色登记表的截止时间改为2032年5月4日15:30。", *((b, a) if reverse else (a, b))))
    assert len(data["data"]["items"]) == 2
    for row in data["data"]["items"]:
        red = "红色" in row["text"]
        assert row["deadline_hint"] == ("2032-05-04T15:30:00+08:00" if red else "2032-05-03T17:00:00+08:00")
        assert ("补充文字" in row["sources"]) == red


def test_cancellation_is_scoped_and_order_free():
    original = ("分工.txt", "请上传红色登记表。请上传蓝色登记表。".encode())
    cancel = "更正：取消上传红色登记表。"
    for text, files in ((cancel, [original]), ("", [original, ("修订.txt", cancel.encode())])):
        remaining, = preview((text, *files))["data"]["items"]
        assert "蓝色" in remaining["text"]


def test_competing_changes_do_not_choose_by_attachment_order():
    a = ("原件.txt", "请在2032年5月3日16:00前上传红色登记表。".encode())
    b = ("一.txt", "更正：红色登记表的截止时间改为2032年5月4日15:30。".encode())
    c = ("二.txt", "更正：红色登记表的截止时间改为2032年5月5日18:30。".encode())
    for files in [(a,b,c), (c,b,a)]:
        data = preview(("", *files))
        row, = data["data"]["items"]
        assert row["needs_review"] and not row["deadline_hint"] and data["warnings"]
        assert len(row["sources"]) == 3
        assert not any(f["role"] == "deadline" for f in data["item_meta"][0]["time_facts"])


def test_conflicting_record_changes_keep_original_identity():
    a = ("表.txt", "给接班的你\nB-23 明早录制海浪 15 分钟。".encode())
    b = ("修订.txt", "B-23 海浪改到后天下午，时长改为 23 分钟。".encode())
    c = ("修订.txt", "B-23 海浪改到后天上午，时长改为 18 分钟。".encode())
    for files in [(a, b, c), (c, a, b)]:
        data = preview(("", *files))
        row, = data["data"]["items"]
        assert row["text"] == "B-23 录制海浪"
        assert len(row["sources"]) == 3 and row["needs_review"]
        assert not row["deadline_hint"] and not row["time_hint"] and data["warnings"]


def test_amendment_clock_belongs_to_its_own_message():
    original = ("分工.txt", "通知日期2032年5月1日。请在明天16:00前上传紫色登记表。".encode())
    update = "消息日期2032年5月5日。更正：紫色登记表的截止时间改为明天15:30。"
    row, = preview((update, original))["data"]["items"]
    assert row["deadline_hint"] == "2032-05-06T15:30:00+08:00"
    assert "明天15:30" in row["time_evidence"]


def test_relative_record_time_anchors_to_revision_not_old_sheet():
    original = ("表.txt", "通知日期2032年5月1日。\n给接班的你\nB-23 明早录制海浪 15 分钟。".encode())
    update = "消息日期2032年5月5日。\nB-23 海浪改到后天下午。"
    row, = preview((update, original))["data"]["items"]
    assert row["time_hint"] == "2032-05-07 下午"
    assert "后天下午" in row["time_evidence"]


def test_sample_and_nonmatching_id_never_revise_another_document():
    a = ("原件.txt", "请在2032年5月3日16:00前上传红色登记表。".encode())
    for text in ("示例：取消上传红色登记表。", "更正：蓝色登记表的截止时间改为2032年5月4日15:30。"):
        row, = preview((text, a))["data"]["items"]
        assert row["deadline_hint"] == "2032-05-03T16:00:00+08:00"
        assert "补充文字" not in row["sources"]


def complete(work):
    with pytest.raises(StopIteration) as done:
        work.send(None)
    return done.value.value


@pytest.mark.parametrize("subject,verb", [("红色登记表", "上传"), ("外借钥匙", "归还")])
def test_supplemented_gate_preserves_only_the_named_action_and_no_alarm(subject, verb):
    first = ("清单.txt", f"请在2032年5月4日16:00前{verb}{subject}。".encode())
    other = ("清单.txt", "请在2032年5月4日18:00前提交签收单。".encode())
    gate = f"补充：{subject}仅在管理员确认后才{verb}，不用另发照片。"
    for files in ((first,other),(other,first)):
        response = preview((gate, *files))
        assert len(response["data"]["items"]) == 2
        for row, meta in zip(response["data"]["items"], response["item_meta"]):
            if subject in row["text"]:
                assert "管理员确认" in meta["action_text"] and "不用另发照片" in meta["action_text"]
                assert "补充文字" in row["sources"] and row["needs_review"]
                assert row["deadline_hint"] is None and row["time_hint"] == "2032-05-04 16:00 之前"
            else:
                assert "签收单" in row["text"] and "补充文字" not in row["sources"]
                assert row["deadline_hint"] == "2032-05-04T18:00:00+08:00"


@pytest.mark.parametrize("text", ["示例：红色登记表仅在管理员确认后才上传。", "补充：登记表仅在管理员确认后才上传。",
                                  "补充：红色登记表仅在管理员确认后才领取。"])
def test_a_similar_gate_does_not_take_over_an_unrelated_task(text):
    original = ("原件.txt", "请在2032年5月4日16:00前上传红色登记表。".encode())
    data = preview((text,original))
    row, = data["data"]["items"]
    assert row["deadline_hint"] and "管理员" not in row["text"]
    if text.startswith("补充"):
        assert data["warnings"] and "核对" in data["warnings"][0]


def test_example_block_does_not_cancel_real_attachment():
    original = ("原件.txt", "请上传红色登记表。".encode())
    sample = ("练习.txt", "以下是示例\n取消上传红色登记表。".encode())
    for files in ((sample, original), (original, sample)):
        row, = preview(("", *files))["data"]["items"]
        assert "红色登记表" in row["text"] and len(row["sources"]) == 1


def test_relative_cutoff_with_no_anchor_stays_soft_and_citable():
    original = ("原件.txt", "请在2032年5月4日16:00前上传红色登记表。".encode())
    row, = preview(("更正：红色登记表的截止时间改为明天15:30。", original))["data"]["items"]
    assert row["deadline_hint"] is None and row["needs_review"]
    assert "15:30" in row["time_hint"] and "明天15:30" in row["time_evidence"]


def test_preview_edit_confirmation_retry_reopen_and_word(tmp_path, monkeypatch):
    from types import SimpleNamespace
    from uuid import uuid4
    from docx import Document
    from apps.deskpet.backend import api, clock, storage
    from apps.deskpet.backend.schemas import ChecklistConfirmRequest, ExportDocxRequest
    monkeypatch.setattr(api, "_exports_dir", lambda: tmp_path)
    now = datetime.fromisoformat("2032-05-03T23:58:00+08:00")
    monkeypatch.setattr(clock, "real_now", lambda: now)
    user = SimpleNamespace(state=SimpleNamespace(user_id=str(uuid4())))
    uid = user.state.user_id
    path = tmp_path / "evidence.db"
    db = storage.get_connection(path)
    storage.init_schema(db)
    a = ("项目.txt", "请在2032年5月4日16:00前上传红色登记表。".encode())
    b = ("项目.txt", "请在2032年5月4日17:00前上传蓝色登记表。".encode())
    data = preview(("更正：红色登记表的截止时间改为2032年5月5日15:30。", a,b))
    assert not storage.list_todos(db, uid)
    rows = data["data"]["items"]
    assert len(rows) == 2 and "红色" in rows[0]["text"]
    rows[1].update(text="纸质蓝色登记表交前台", deadline_hint=None, time_hint="2032-05-04 下午")
    req = ChecklistConfirmRequest(items=rows, confirmation_id=uuid4(), notice_digest="a"*64)
    created = complete(api.confirm_checklist(req, user, db)).created
    assert len(created) == 2
    db.close()
    now = datetime.fromisoformat("2032-05-04T00:07:00+08:00")
    db = storage.get_connection(path)
    try:
        storage.init_schema(db)
        retry = complete(api.confirm_checklist(req, user, db)).created
        assert [item.id for item in retry] == [item.id for item in created]
        by_id = {t.id:t for t in storage.list_todos(db, uid)}
        assert len(by_id) == 2
        red, blue = [by_id[t.id] for t in created]
        assert red.deadline.isoformat() == "2032-05-05T15:30:00+08:00"
        assert not blue.deadline and blue.time_hint == "2032-05-04 下午"
        doc = complete(api.export_docx(ExportDocxRequest(todo_ids=list(by_id)), user, db))
        export = tmp_path / doc.download_url.split("/")[-1]
        output = "\n".join(p.text for p in Document(export).paragraphs)
        assert "纸质蓝色登记表交前台" in output and "2032-05-04 下午" in output
        assert "15:30" in output and "16:00" not in output and "17:00" not in output
    finally:
        db.close()


