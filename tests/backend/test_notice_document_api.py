import io
import json
from contextlib import closing
from datetime import datetime
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from apps.deskpet.backend import storage
from apps.deskpet.backend.app import create_app
from apps.deskpet.backend.llm import Outcome, gateway


@pytest.mark.parametrize("mode", ["standard", "agent"])
def test_partial_model_review_cannot_erase_other_detected_actions(document_client, monkeypatch, mode):
    from apps.deskpet.backend import notice_document_service as service
    from apps.deskpet.backend.notice_documents import DocumentPage

    intro = "通知日期 2026 年 12 月 7 日。明天傍晚六点我下课，你把紧急联系人补全，赶在我下课前私发给我。"
    photo = "我和小明约定了下周五去东星湖公园现，但是路远，因此我们应该在下周三之前买好车票，然后在下周四去车站乘车。"
    handoff = "借用登记单还是用上学期那张空白表。我这周五下午四点会从图书馆前台取走，你把签过字的纸质版先留在前台。"
    filenames = {"trip.pdf": [DocumentPage("第 1 页", intro + handoff, photo)],
                 "trip.docx": [DocumentPage("第 1 段", intro), DocumentPage("第 2 段", "", photo), DocumentPage("第 3 段", handoff)]}

    def pages(_file, filename, *, pixels=None, owner=""):
        entries = filenames[filename]
        yield len(entries), None
        for page in entries:
            yield len(entries), page

    async def partial_reply(**kwargs):
        items = json.loads(kwargs["messages"][-1]["content"])["items"]
        is_pdf = any(entry["source"].startswith("第 1 页") for entry in items)
        quotes = ["下周四去车站乘车"] if is_pdf else ["把紧急联系人补全", "把签过字的纸质版先留在前台"]
        return Outcome(kwargs["schema"](items=[{
            "text": quote, "action_evidence": quote,
            "evidence_ids": [next(entry["id"] for entry in items if quote in entry["text"])],
        } for quote in quotes]), False, "")

    monkeypatch.setattr(service, "_pages", pages)
    monkeypatch.setattr(gateway, "invoke", partial_reply)
    document_client.post("/api/agent/mode", json={"enabled": mode == "agent"}).raise_for_status()
    expected = {
        "紧急联系人": ("2026-12-08T18:00:00+08:00", None),
        "去东星湖公园": (None, "2026-12-18"),
        "买好车票": (None, "2026-12-16 之前"),
        "乘车": (None, "2026-12-17"),
        "纸质借用登记单": ("2026-12-11T16:00:00+08:00", None),
    }
    for filename in filenames:
        result = parse_document(document_client, filename, b"notice", mode)[-1]
        items = result["data"]["items"]
        assert len(items) == len(expected), items
        for keyword, timing in expected.items():
            [item] = [item for item in items if keyword in item["text"]]
            assert (item["deadline_hint"], item["time_hint"]) == timing
            if keyword == "纸质借用登记单":
                assert "图书馆前台" in item["text"] and "上学期那张空白表" in item["text"]
        assert any("补" in warning for warning in result["warnings"])


@pytest.mark.parametrize("mode", ["standard", "agent"])
def test_model_must_not_transfer_another_actions_deadline(document_client, monkeypatch, mode):
    async def mixed_up(**kwargs):
        fields = {"evidence_ids": ["1"]} if mode == "agent" else {}
        deadline = "deadline" if mode == "agent" else "deadline_hint"
        return Outcome(kwargs["schema"](items=[{
            **fields, "text": "提交报告", "action_evidence": "提交报告",
            deadline: "2027-01-07T15:00:00+08:00", "time_evidence": "2027-01-07 15:00前",
        }]), False, "")

    monkeypatch.setattr(gateway, "invoke", mixed_up)
    document_client.post("/api/agent/mode", json={"enabled": mode == "agent"}).raise_for_status()
    raw = "请提交报告。请在2027-01-07 15:00前缴费。"
    result = document_client.post("/api/notice/parse", json={"notice_text": raw, "mode": mode}).raise_for_status().json()
    report, fee = result["data"]["items"]
    assert "报告" in report["text"] and report["deadline_hint"] is None and report["needs_review"]
    assert "缴费" in fee["text"] and fee["deadline_hint"] == "2027-01-07T15:00:00+08:00"


@pytest.mark.parametrize("mode", ["standard", "agent"])
def test_model_cannot_resurrect_dated_prohibition(document_client, monkeypatch, mode):
    async def mistaken(**kwargs):
        fields = {"evidence_ids": ["1"]} if mode == "agent" else {}
        return Outcome(kwargs["schema"](items=[{
            **fields, "text": "上传旧材料", "action_evidence": "上传旧材料",
        }]), False, "")

    monkeypatch.setattr(gateway, "invoke", mistaken)
    document_client.post("/api/agent/mode", json={"enabled": mode == "agent"}).raise_for_status()
    result = document_client.post("/api/notice/parse", json={
        "notice_text": "请在明天18:00前不要上传旧材料。请提交新版。", "mode": mode,
    }).raise_for_status().json()
    [item] = result["data"]["items"]
    assert "新版" in item["text"]


@pytest.fixture
def document_client(tmp_path, monkeypatch):
    monkeypatch.setenv("DESKPET_DATA_DIR", str(tmp_path))
    monkeypatch.setattr(storage, "DB_PATH", tmp_path / "notice.db")
    with TestClient(create_app(), headers={"X-User-Id": str(uuid4())}) as client:
        client.post("/api/settings/model-switch", json={"state": "off"}).raise_for_status()
        yield client


def parse_document(client, name, data, mode="standard"):
    response = client.post(
        "/api/notice/document", params={"filename": name, "mode": mode}, content=data,
        headers={"Content-Type": "application/octet-stream"},
    )
    response.raise_for_status()
    return [json.loads(line) for line in response.iter_lines()]


def test_word_table_keeps_source_and_requires_confirmation(document_client):
    from docx import Document

    document = Document()
    document.add_heading("期末项目")
    document.add_paragraph("请提交项目报告。")
    table = document.add_table(rows=1, cols=1)
    table.cell(0, 0).text = "上传演示录屏"
    stream = io.BytesIO()
    document.save(stream)
    events = parse_document(document_client, "期末.docx", stream.getvalue())
    assert events[0]["type"] == "progress"
    result = events[-1]
    assert result["type"] == "result"
    assert result["mode"] == "rules"
    assert any("上传演示录屏" in item["text"] and "表格" in item["source"]
               for item in result["data"]["items"])
    assert document_client.get("/api/todos").json()["data"] == []


@pytest.mark.parametrize("name,image_format", [("截图.PNG", "PNG"), ("通知.jpg", "JPEG"), ("照片.jpeg", "JPEG")])
def test_notice_image_upload_uses_local_ocr(document_client, name, image_format):
    from tests.backend.test_notice_document_extraction import notice_image, windows_font

    data = io.BytesIO()
    with notice_image("请提交实验报告", windows_font("msyh.ttc")) as image:
        image.save(data, format=image_format)
    result = parse_document(document_client, name, data.getvalue())[-1]
    assert result["type"] == "result" and result["mode"] == "rules"
    assert any(item["text"] == "请提交实验报告" and item["source"].endswith(" · 图片")
               and item["needs_review"] for item in result["data"]["items"])
    assert document_client.get("/api/todos").json()["data"] == []


def test_damaged_notice_image_has_a_readable_error(document_client):
    result = parse_document(document_client, "破损.png", b"not an image")[-1]
    assert result["type"] == "error"
    assert "无法读取图片" in result["message"]


def test_declared_and_streamed_upload_size_are_both_checked(document_client, monkeypatch):
    from apps.deskpet.backend import api

    monkeypatch.setattr(api, "_MAX_NOTICE_UPLOAD_BYTES", 8)
    endpoint = "/api/notice/document?filename=notice.txt"
    for length, payload in (("9", b""), ("1", b"too large")):
        response = document_client.post(endpoint, content=payload, headers={"Content-Length": length})
        assert response.status_code == 413


def test_agent_fallback_is_labeled_when_model_unavailable(document_client):
    document_client.post("/api/agent/mode", json={"enabled": True}).raise_for_status()
    result = parse_document(document_client, "通知.txt", "请上传附件，截止12月12日。".encode(), mode="agent")[-1]
    assert result["type"] == "result"
    assert result["mode"] == "rules"
    assert result["degraded"] is True and result["degrade_reason"]
    assert any("12月12日" in item["text"] for item in result["data"]["items"])
    assert all(item["deadline_hint"] is None for item in result["data"]["items"])


@pytest.mark.parametrize("mode,expected", [("standard", "model"), ("agent", "agent")])
def test_document_mode_keeps_sources_after_model_processing(document_client, monkeypatch, mode, expected):
    from docx import Document

    document_client.post("/api/agent/mode", json={"enabled": mode == "agent"}).raise_for_status()
    document = Document()
    document.add_paragraph("请提交实验报告。")
    document.add_paragraph("请上传实验报告。")
    stream = io.BytesIO()
    document.save(stream)

    async def invoke(**kwargs):
        items = json.loads(kwargs["messages"][-1]["content"])["items"]
        ids = [item["id"] for item in items]
        assert kwargs["route"] == ("notice/document/agent-review" if mode == "agent" else "notice/document/parse")
        data = kwargs["schema"](items=[{"text": "提交实验报告", "evidence_ids": ids, "action_evidence": "请提交实验报告"}])
        return Outcome(data, False, "")

    monkeypatch.setattr(gateway, "invoke", invoke)
    result = parse_document(document_client, "交付任务.docx", stream.getvalue(), mode)[-1]
    assert result["type"] == "result" and result["mode"] == expected
    items = result["data"]["items"]
    assert len(items) == 1
    assert len({source for item in items for source in item["sources"]}) == 2


@pytest.mark.parametrize("mode", ["standard", "agent"])
def test_full_context_document_model_drops_old_requires_and_checks_time(document_client, monkeypatch, mode):
    document_client.post("/api/agent/mode", json={"enabled": mode == "agent"}).raise_for_status()
    text = ("旧通知要求从南门集合，已经取消。通知日期2027年1月4日。"
            "管理员稍后会上传旧路线。请在周五下午三点半前把签字表发到办公室。")

    async def invoke(**kwargs):
        [source] = json.loads(kwargs["messages"][-1]["content"])["items"]
        assert source["text"] == text
        return Outcome(kwargs["schema"](items=[
            {"text": "从南门集合", "evidence_ids": [source["id"]], "action_evidence": "从南门集合"},
            {"text": "发送签字表到办公室", "evidence_ids": [source["id"]], "action_evidence": "把签字表发到办公室",
             "deadline": "2027-01-09T03:00:00+08:00", "time_evidence": "周五下午三点半前"},
        ]), False, "")

    monkeypatch.setattr(gateway, "invoke", invoke)
    result = parse_document(document_client, "社团群聊.txt", text.encode(), mode)[-1]
    [item] = result["data"]["items"]
    assert item["text"] == "发送签字表到办公室"
    assert item["deadline_hint"] == "2027-01-08T15:30:00+08:00"


def test_standard_paste_drops_model_background_and_resolves_document_date(document_client, monkeypatch):
    text = "老照片仅供参考。请在2027年1月11日17:45前上传材料。如果预警升级，请在2027年1月11日19:00前通知各组。"

    async def invoke(**kwargs):
        return Outcome(kwargs["schema"](items=[
            {"text": "查看老照片", "action_evidence": "老照片仅供参考"},
            {"text": "上传材料", "action_evidence": "上传材料", "deadline_hint": "2027-01-11T15:00:00+08:00",
             "time_evidence": "2027年1月11日17:45前"},
            {"text": "如果预警升级，通知各组", "action_evidence": "通知各组", "deadline_hint": "2027-01-11T19:00:00+08:00",
             "time_evidence": "2027年1月11日19:00前"},
        ]), False, "")

    monkeypatch.setattr(gateway, "invoke", invoke)
    result = document_client.post("/api/notice/parse", json={"notice_text": text}).json()
    assert result["mode"] == "model"
    item, conditional = result["data"]["items"]
    assert (item["text"], item["deadline_hint"]) == ("上传材料", "2027-01-11T17:45:00+08:00")
    assert conditional["deadline_hint"] is None and conditional["needs_review"]
    assert conditional["time_hint"] == "2027-01-11 19:00 之前"


def test_pasted_model_cannot_drop_current_tasks_or_bring_back_cancelled_task(document_client, monkeypatch):
    text = ("请上传报告。请购买返程车票。请提交纸质登记单。"
            "最新通知：取消提交纸质登记单。")

    async def invoke(**kwargs):
        return Outcome(kwargs["schema"](items=[
            {"text": "上传报告", "action_evidence": "请上传报告"},
            {"text": "提交纸质登记单", "action_evidence": "请提交纸质登记单"},
        ]), False, "")

    monkeypatch.setattr(gateway, "invoke", invoke)
    result = document_client.post("/api/notice/parse", json={"notice_text": text}).json()
    assert [item["text"] for item in result["data"]["items"]] == ["上传报告", "请购买返程车票"]
    assert any("补回 1 项" in warning for warning in result["warnings"])


@pytest.mark.parametrize("mode", ["standard", "agent"])
def test_model_cannot_remove_an_explicit_trigger(document_client, monkeypatch, mode):
    text = "如果馆方发布停馆公告，请在2026年12月11日19:00前通知各组改到线上。"

    async def invoke(**kwargs):
        source = json.loads(kwargs["messages"][-1]["content"])["items"][0]
        return Outcome(kwargs["schema"](items=[{
            "text": "通知各组改到线上", "evidence_ids": [source["id"]], "action_evidence": "通知各组改到线上",
            "deadline": "2026-12-11T19:00:00+08:00", "time_evidence": "2026年12月11日19:00前",
        }]), False, "")

    monkeypatch.setattr(gateway, "invoke", invoke)
    document_client.post("/api/agent/mode", json={"enabled": mode == "agent"}).raise_for_status()
    result = parse_document(document_client, "闭馆应急通知.txt", text.encode(), mode)[-1]
    assert result["mode"] == ("agent" if mode == "agent" else "model")
    [item] = result["data"]["items"]
    assert item["text"] == "如果馆方发布停馆公告，通知各组改到线上"
    assert item["deadline_hint"] is None and item["needs_review"]
    assert item["time_hint"] == "2026-12-11 19:00 之前"


def test_new_word_sample_cancellation_applies_across_sections(document_client):
    from docx import Document

    document = Document()
    document.add_paragraph("请在2026年12月17日19:00前提交访客登记表。")
    document.add_paragraph("最新通知：取消提交访客登记表。")
    document.add_paragraph("请在2026年12月18日18:00前上传场地使用回执。")
    file = io.BytesIO()
    document.save(file)
    result = parse_document(document_client, "场地借用调整.docx", file.getvalue())[-1]
    [item] = result["data"]["items"]
    assert (item["text"], item["deadline_hint"], item["source"]) == (
        "上传场地使用回执", "2026-12-18T18:00:00+08:00", "第 3 段")


def test_new_photo_sample_preserves_both_cutoffs(document_client):
    from PIL import Image, ImageDraw
    from tests.backend.test_notice_document_extraction import windows_font

    file = io.BytesIO()
    font = windows_font("msyh.ttc")
    with Image.new("RGB", (2000, 230), "white") as note:
        ImageDraw.Draw(note).text((30, 55), "请在2026年12月14日17:00前上传验收表，并在2026年12月15日11:30前缴费。",
                                  font=font.font_variant(size=38), fill="black")
        note.save(file, format="PNG")
    result = parse_document(document_client, "项目验收群截图.png", file.getvalue())[-1]
    assert [(item["text"], item["deadline_hint"]) for item in result["data"]["items"]] == [
        ("上传验收表", "2026-12-14T17:00:00+08:00"), ("缴费", "2026-12-15T11:30:00+08:00")]


def test_new_pdf_sample_keeps_labeled_deadline_and_drops_context(document_client):
    from pypdf import PdfWriter
    from tests.backend.test_notice_document_extraction import add_text_page

    writer = PdfWriter()
    add_text_page(writer, "Previous meeting notes for reference only")
    add_text_page(writer, "Submit the access permit. Deadline 2027-01-11 16:45")
    file = io.BytesIO()
    writer.write(file)
    result = parse_document(document_client, "访问授权.pdf", file.getvalue())[-1]
    [item] = result["data"]["items"]
    assert (item["text"], item["deadline_hint"], item["source"]) == (
        "Submit the access permit", "2027-01-11T16:45:00+08:00", "第 2 页")


def test_rules_real_ocr_keeps_only_requested_task(document_client):
    from PIL import Image, ImageDraw
    from tests.backend.test_notice_document_extraction import windows_font

    stream = io.BytesIO()
    with Image.new("RGB", (1550, 560), "white") as image:
        font = windows_font("msyh.ttc").font_variant(size=45)
        ImageDraw.Draw(image).multiline_text((50, 50), (
            "群相册的照片仅供参考。\n通知日期2027年2月1日。\n"
            "请在本周五晚上七点半前上传签字报告。\n工作人员已经整理好名单。"
        ), font=font, fill="black", spacing=32)
        image.save(stream, format="PNG")
    result = parse_document(document_client, "打印后拍照.png", stream.getvalue())[-1]
    [item] = result["data"]["items"]
    assert "上传签字报告" in item["text"]
    assert item["deadline_hint"] == "2027-02-05T19:30:00+08:00"
    assert item["needs_review"] and "图片" in item["source"]


def test_document_agent_uses_full_context_and_keeps_only_grounded_tasks(document_client, monkeypatch):
    document_client.post("/api/agent/mode", json={"enabled": True}).raise_for_status()
    text = "我今天发消息是 2026 年 12 月 7 日。明天傍晚六点我下课，补全紧急联系人，赶在下课前私发给我。周六的碰头已经取消。"

    async def invoke(**kwargs):
        [evidence] = json.loads(kwargs["messages"][-1]["content"])["items"]
        assert evidence["text"] == text
        return Outcome(kwargs["schema"](items=[{
            "text": "补全紧急联系人并私发", "evidence_ids": [evidence["id"]],
            "deadline": "2026-12-07T18:00:00+08:00", "time_evidence": "明天傍晚六点我下课",
        }]), False, "")

    monkeypatch.setattr(gateway, "invoke", invoke)
    result = parse_document(document_client, "群聊.txt", text.encode(), "agent")[-1]
    assert result["type"] == "result" and result["mode"] == "agent"
    [item] = result["data"]["items"]
    assert item["text"] == "补全紧急联系人并私发"
    assert item["deadline_hint"] == "2026-12-08T18:00:00+08:00"


def test_pasted_agent_uses_full_notice_to_resolve_revisions(document_client, monkeypatch):
    document_client.post("/api/agent/mode", json={"enabled": True}).raise_for_status()
    text = "通知日期 2026年12月28日。原定周三试讲已经取消。请在下周二18:00前上传最终稿。"

    async def invoke(**kwargs):
        [source] = json.loads(kwargs["messages"][-1]["content"])["items"]
        assert source["text"] == text
        return Outcome(kwargs["schema"](items=[{
            "text": "上传最终稿", "evidence_ids": [source["id"]],
            "deadline": "2027-01-05T18:00:00+08:00", "time_evidence": "下周二18:00前",
        }]), False, "")

    monkeypatch.setattr(gateway, "invoke", invoke)
    result = document_client.post("/api/notice/parse", json={"notice_text": text, "mode": "agent"})
    result.raise_for_status()
    assert result.json()["mode"] == "agent"
    [item] = result.json()["data"]["items"]
    assert (item["text"], item["source"], item["deadline_hint"]) == (
        "上传最终稿", "粘贴文本", "2027-01-05T18:00:00+08:00",
    )


def test_document_deadlines_are_confirmed_per_item(document_client):
    response = document_client.post("/api/notice/confirm", json={"items": [
        {"text": "上传报告", "deadline_hint": "2026-12-03T18:00:00+08:00"},
        {"text": "上传演示", "deadline_hint": "2026-12-04T18:00:00+08:00"},
        {"text": "补齐姓名", "needs_review": True},
    ]})
    response.raise_for_status()
    assert [item["deadline"] for item in response.json()["created"]] == [
        "2026-12-03T18:00:00+08:00", "2026-12-04T18:00:00+08:00", None,
    ]


def test_pasted_rules_keep_requirements_and_assign_only_explicit_item_deadlines(document_client):
    response = document_client.post("/api/notice/parse", json={"notice_text": (
        "请提交实验报告，格式为 PDF，截止 2027-01-05 20:00。"
        "在群里回复座位号，截止 2027年1月6日 18:00。"
        "请补齐姓名和学号。"
    )})
    response.raise_for_status()
    report, seat, name = response.json()["data"]["items"]
    assert "格式为 PDF" in report["text"]
    assert report["deadline_hint"] == "2027-01-05T20:00:00+08:00"
    assert seat["deadline_hint"] == "2027-01-06T18:00:00+08:00"
    assert name["deadline_hint"] is None


def test_rules_follow_cross_year_revision_with_explicit_notice_date(document_client):
    response = document_client.post("/api/notice/parse", json={"notice_text": (
        "通知日期 2026年12月28日。旧通知要求12月30日 18:00前上传登记单，已作废。"
        "请在下周二 18:00 前上传登记单。请在下周三前交回借用卡。"
    )})
    response.raise_for_status()
    items = response.json()["data"]["items"]
    assert not any("已作废" in item["text"] for item in items)
    assert [item["deadline_hint"] for item in items if item["deadline_hint"]] == ["2027-01-05T18:00:00+08:00"]
    assert next(item for item in items if "交回借用卡" in item["text"])["deadline_hint"] is None


def test_relative_rules_require_one_publication_date(document_client):
    for prefix in ("", "通知日期 2026年12月28日。发布日期 2026年12月29日。"):
        response = document_client.post("/api/notice/parse", json={"notice_text": prefix + "请在明天 18:00 前交表。"})
        response.raise_for_status()
        assert all(not item["deadline_hint"] for item in response.json()["data"]["items"])


def test_short_january_deadline_rolls_over_from_december_notice(document_client):
    response = document_client.post("/api/notice/parse", json={"notice_text": (
        "通知日期2026年12月30日。请在1月3日18:00前交表。"
    )})
    response.raise_for_status()
    assert [item["deadline_hint"] for item in response.json()["data"]["items"] if item["deadline_hint"]] == [
        "2027-01-03T18:00:00+08:00"
    ]


def test_docx_table_deadline_header_applies_to_each_row(document_client):
    from docx import Document

    document = Document()
    table = document.add_table(rows=0, cols=3)
    for values in (("事项", "截止时间", "演示时间"),
                   ("提交报告", "2027-01-05 18:30", "2027-01-06 10:00"),
                   ("上传演示稿", "2027-01-06 20:00", ""),
                   ("现场签到", "2027-01-07", "2027-01-07 12:00")):
        for cell, value in zip(table.add_row().cells, values):
            cell.text = value
    stream = io.BytesIO()
    document.save(stream)
    result = parse_document(document_client, "交付表.docx", stream.getvalue())[-1]
    report, slides, checkin = [item for item in result["data"]["items"] if item["text"][:2] in {"提交", "上传", "现场"}]
    assert [item["deadline_hint"] for item in (report, slides, checkin)] == [
        "2027-01-05T18:30:00+08:00", "2027-01-06T20:00:00+08:00", None,
    ]


@pytest.mark.parametrize("headers", [
    ("事项", "负责人", "截止时间"), ("负责人", "事项", "截止时间"),
    ("截止时间", "负责人", "事项"), ("负责人", "截止时间", "事项"),
])
def test_shared_word_deadline_only_applies_to_rows_under_the_merge(document_client, headers):
    from docx import Document

    document = Document()
    table = document.add_table(rows=4, cols=3)
    for column, header in enumerate(headers):
        table.cell(0, column).text = header
    for row, (action, name) in enumerate([("提交预算表", "小林"), ("上传签字页", "小王"), ("缴费", "小周")], 1):
        table.cell(row, headers.index("负责人")).text = name
        table.cell(row, headers.index("事项")).text = action
    col = headers.index("截止时间")
    table.cell(1, col).merge(table.cell(2, col)).text = "2027-01-05 18:00"
    stream = io.BytesIO()
    document.save(stream)
    result = parse_document(document_client, "共用截止.docx", stream.getvalue())[-1]
    first, second, third = result["data"]["items"]
    for item, action, owner in [(first, "提交预算表", "小林"), (second, "上传签字页", "小王")]:
        assert action in item["text"] and owner in item["text"]
        assert item["deadline_hint"] == "2027-01-05T18:00:00+08:00"
    assert "缴费" in third["text"] and third["deadline_hint"] is None


@pytest.mark.parametrize("mode", ["standard", "agent"])
@pytest.mark.parametrize("revised", [False, True])
def test_word_adjacent_deadline_keeps_both_sources_and_replaces_old_time(document_client, monkeypatch, mode, revised):
    from docx import Document

    document = Document()
    document.add_paragraph("请在2027年1月5日18:00前提交预算表。" if revised else "请提交预算表。")
    document.add_paragraph(("截止时间改为" if revised else "截止时间：") + "2027年1月6日14:00。")
    document.add_paragraph("请上传签字页。")
    stream = io.BytesIO()
    document.save(stream)

    async def partial(**kwargs):
        return Outcome(kwargs["schema"](items=[{
            "text": "提交预算表", "action_evidence": "提交预算表", "evidence_ids": ["1"],
            "deadline": "2027-01-05T18:00:00+08:00", "time_evidence": "2027年1月5日18:00前",
        }]), False, "")

    if mode == "agent":
        document_client.post("/api/agent/mode", json={"enabled": True}).raise_for_status()
        monkeypatch.setattr(gateway, "invoke", partial)
    result = parse_document(document_client, "拆段.docx", stream.getvalue(), mode)[-1]
    first, second = result["data"]["items"]
    assert first["deadline_hint"] == "2027-01-06T14:00:00+08:00"
    assert set(first["sources"]) == {"第 1 段", "第 2 段"}
    assert second["deadline_hint"] is None and second["sources"] == ["第 3 段"]


@pytest.mark.parametrize("mode", ["standard", "agent"])
def test_model_cannot_drop_recipient_or_use_an_example(document_client, monkeypatch, mode):
    async def incomplete(**kwargs):
        fields = {"evidence_ids": ["1"]} if mode == "agent" else {}
        return Outcome(kwargs["schema"](items=[
            {**fields, "text": "提交旧表", "action_evidence": "提交旧表"},
            {**fields, "text": "发送名单", "action_evidence": "把名单发给周老师"},
        ]), False, "")
    monkeypatch.setattr(gateway, "invoke", incomplete)
    document_client.post("/api/agent/mode", json={"enabled": mode == "agent"}).raise_for_status()
    raw = "【示例】请提交旧表。请在明天18:00前把名单发给周老师。"
    response = document_client.post("/api/notice/parse", json={"mode": mode, "notice_text": raw})
    [item] = response.raise_for_status().json()["data"]["items"]
    assert "周老师" in item["text"] and "名单" in item["text"]


@pytest.mark.parametrize("gap", ["none", "heading", "blank", "table"])
def test_word_timing_chain_stops_at_a_section_boundary(document_client, gap):
    from docx import Document

    document = Document()
    document.add_paragraph("请提交预算表。")
    document.add_paragraph("截止时间：2027年1月5日18:00。")
    if gap == "heading":
        document.add_heading("下一批", level=1)
    elif gap == "blank":
        document.add_paragraph("")
    elif gap == "table":
        document.add_table(rows=1, cols=1)
    document.add_paragraph("截止时间更正为2027年1月6日19:00。")
    stream = io.BytesIO()
    document.save(stream)
    [item] = parse_document(document_client, "分段.docx", stream.getvalue())[-1]["data"]["items"]
    if gap == "none":
        assert item["deadline_hint"] == "2027-01-06T19:00:00+08:00"
        assert item["sources"] == ["第 1 段", "第 2 段", "第 3 段"]
    else:
        assert item["deadline_hint"] == "2027-01-05T18:00:00+08:00"
        assert item["sources"] == ["第 1 段", "第 2 段"]


def test_docx_relative_cutoff_can_use_publication_date_in_another_section(document_client):
    from docx import Document

    document = Document()
    document.add_paragraph("通知日期 2026年12月28日")
    document.add_page_break()
    document.add_paragraph("请在下周二 18:00 前交回纸质借用单。")
    stream = io.BytesIO()
    document.save(stream)
    result = parse_document(document_client, "跨年交接.docx", stream.getvalue())[-1]
    [item] = [item for item in result["data"]["items"] if "纸质借用单" in item["text"]]
    assert item["deadline_hint"] == "2027-01-05T18:00:00+08:00"


def test_merged_word_task_does_not_create_an_orphan_deadline(document_client):
    from docx import Document

    document = Document()
    table = document.add_table(rows=3, cols=2)
    table.cell(0, 0).text, table.cell(0, 1).text = "Action", "Deadline"
    table.cell(1, 0).merge(table.cell(2, 0)).text = "Submit the archive"
    table.cell(1, 1).text = "2027-01-05 18:00"
    table.cell(2, 1).text = "2027-01-06 18:00"
    stream = io.BytesIO()
    document.save(stream)
    result = parse_document(document_client, "合并单元格.docx", stream.getvalue())[-1]
    [action] = [item for item in result["data"]["items"] if "2027-01" in item["text"]]
    assert "Submit the archive" in action["text"]
    assert "2027-01-05" in action["text"] and "2027-01-06" in action["text"]
    assert action["deadline_hint"] is None


def test_fully_cancelled_notice_does_not_become_one_fallback_task(document_client):
    response = document_client.post("/api/notice/parse", json={
        "notice_text": "原定提交报告，已取消。\n原定上传讲稿，已作废。",
    })
    response.raise_for_status()
    assert response.json()["data"]["items"] == []


@pytest.mark.parametrize("notice,expected", [
    ("12月10日 12:00 发布，请提交附件，截止12月11日。", None),
    ("提交附件，截止 2026-12-11T20:00:00Z。", "2026-12-11T20:00:00Z"),
    ("2026 年 12 月 11 日（周五）晚上 8:00 前上传附件。", "2026-12-11T20:00:00+08:00"),
    ("Upload the report, due on 2027-01-05 20:00.", "2027-01-05T20:00:00+08:00"),
    ("Upload the report, deadline: 2027-01-05 18:00 UTC.", "2027-01-05T18:00:00Z"),
    ("请在2027-02-03 09:40 UTC前上传答辩稿。", "2027-02-03T09:40:00Z"),
])
def test_rules_distinguish_cutoff_from_other_dates_and_honor_timezone(document_client, notice, expected):
    response = document_client.post("/api/notice/parse", json={"notice_text": notice})
    response.raise_for_status()
    [item] = response.json()["data"]["items"]
    assert item["deadline_hint"] == expected


def test_rules_split_explicit_additional_request_but_keep_format(document_client):
    response = document_client.post("/api/notice/parse", json={"notice_text": (
        "请提交报告，格式为 PDF，截止 2027-01-05 20:00，另请在群里回复座位号，截止 2027-01-06 18:00。"
    )})
    response.raise_for_status()
    report, seat = response.json()["data"]["items"]
    assert "格式为 PDF" in report["text"]
    assert report["deadline_hint"] == "2027-01-05T20:00:00+08:00"
    assert "回复座位号" in seat["text"]
    assert seat["deadline_hint"] == "2027-01-06T18:00:00+08:00"


def test_ocr_noise_does_not_become_a_task(document_client, monkeypatch):
    from PIL import Image
    from apps.deskpet.backend import notice_documents

    monkeypatch.setattr(notice_documents._DocumentOcr, "recognize", lambda *_: (("O", "0"), ""))
    with Image.new("RGB", (80, 80), "white") as image:
        stream = io.BytesIO()
        image.save(stream, format="PNG")
    result = parse_document(document_client, "空白.png", stream.getvalue())[-1]
    assert result["data"]["items"] == []
    assert "没有读到可拆解的文字。" in result["warnings"]


def test_saved_notice_timing_can_be_corrected_and_cleared(document_client):
    response = document_client.post("/api/notice/confirm", json={"items": [
        {"text": "请上传报告", "deadline_hint": "2026-12-03T18:00:00+08:00"},
    ]})
    response.raise_for_status()
    [task] = response.json()["created"]
    endpoint = f"/api/todos/{task['id']}"
    updated = document_client.patch(endpoint, json={
        "title": "将签字版报告上传到课程平台", "deadline": None, "time_hint": "12 月 4 日下午",
    })
    updated.raise_for_status()
    [saved] = document_client.get("/api/todos").json()["data"]
    assert saved["title"] == "将签字版报告上传到课程平台"
    assert saved["gap"] == ""
    assert saved["deadline"] is None
    assert saved["time_hint"] == "12 月 4 日下午"
    cleared = document_client.patch(endpoint, json={"time_hint": None})
    assert cleared.json()["data"]["time_hint"] is None


def test_export_shows_the_same_local_deadline_and_time_note(document_client):
    from docx import Document

    deadline = "2027-01-05T12:00:00+00:00"
    response = document_client.post("/api/notice/confirm", json={"items": [
        {"text": "上传最终报告", "deadline_hint": deadline, "time_hint": "先找组长签字"},
    ]})
    response.raise_for_status()
    [task] = response.json()["created"]
    export = document_client.post("/api/export/docx", json={"todo_ids": [task["id"]]})
    export.raise_for_status()
    file = document_client.get(export.json()["download_url"])
    file.raise_for_status()
    text = "\n".join(p.text for p in Document(io.BytesIO(file.content)).paragraphs)
    assert datetime.fromisoformat(deadline).astimezone().strftime("%Y-%m-%d %H:%M") in text
    assert "时间备注：先找组长签字" in text


def test_document_confirmation_keeps_date_arrangements_without_a_deadline(document_client):
    response = document_client.post("/api/notice/confirm", json={"items": [
        {"text": "买车票", "time_hint": "2026-12-16 之前"},
        {"text": "到车站乘车", "time_hint": "2026-12-17"},
    ]})
    response.raise_for_status()
    expected = [("买车票", None, "2026-12-16 之前"), ("到车站乘车", None, "2026-12-17")]
    for items in (response.json()["created"], document_client.get("/api/todos").json()["data"]):
        assert [(item["title"], item["deadline"], item["time_hint"]) for item in items] == expected


def test_existing_todos_survive_time_hint_column_upgrade(tmp_path):
    with closing(storage.get_connection(tmp_path / "older.db")) as conn:
        storage.init_schema(conn)
        original = storage.create_todo(conn, "existing-user", title="旧记录", deadline=None, gap="", source="notice")
        conn.execute("ALTER TABLE todos DROP COLUMN time_hint")
        conn.commit()

        storage.init_schema(conn)
        storage.init_schema(conn)

        [todo] = storage.list_todos(conn, "existing-user")
        assert todo == original


def test_invalid_document_type_is_rejected(document_client):
    response = document_client.post("/api/notice/document", params={"filename": "文件.exe"}, content=b"ignored")
    assert response.status_code == 415


def test_mixed_pdf_keeps_text_and_ocr_sources_in_both_modes(document_client, monkeypatch):
    from pypdf import PdfWriter

    from tests.backend.test_notice_document_extraction import add_text_page, image_pdf, windows_font

    writer = PdfWriter()
    for _ in range(30):
        writer.add_blank_page(width=500, height=500)
    mixed = add_text_page(writer, "Submit project brief")
    mixed.merge_page(image_pdf("请上传演示录屏", windows_font("msyh.ttc")))
    stream = io.BytesIO()
    writer.write(stream)

    events = parse_document(document_client, "混合通知.pdf", stream.getvalue())
    rules = events[-1]
    assert rules["type"] == "result" and rules["mode"] == "rules"

    async def review(**kwargs):
        assert kwargs["route"] == "notice/document/agent-review"
        items = json.loads(kwargs["messages"][-1]["content"])["items"]
        assert {item["source"] for item in items} == {"第 31 页", "第 31 页 · 图片"}
        return Outcome(kwargs["schema"](items=[
            {"text": item["text"], "evidence_ids": [item["id"]]} for item in items
        ]), False, "")

    document_client.post("/api/agent/mode", json={"enabled": True}).raise_for_status()
    monkeypatch.setattr(gateway, "invoke", review)
    agent = parse_document(document_client, "混合通知.pdf", stream.getvalue(), mode="agent")[-1]
    assert agent["type"] == "result" and agent["mode"] == "agent"
    for result in (rules, agent):
        items = {item["text"]: item for item in result["data"]["items"]}
        assert items["Submit project brief"]["source"] == "第 31 页"
        assert items["请上传演示录屏"]["source"] == "第 31 页 · 图片"
        assert items["请上传演示录屏"]["needs_review"]
    assert document_client.get("/api/todos").json()["data"] == []
