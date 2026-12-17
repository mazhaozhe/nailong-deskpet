"""Synthetic OCR boxes. No OCR engine, HTTP, provider, or personal material."""
from datetime import datetime
from io import BytesIO
from types import SimpleNamespace

import pytest
from PIL import Image

from apps.deskpet.backend import notice_documents as docs, notice_document_service as service


def box(x, y, width=235):
    return [(x, y), (x+width, y), (x+width, y+22), (x, y+22)]


def page(left, right, *, scale=1, reverse=False):
    rows = [(title, box(x, i*50+5, 88 if not i else 235))
            for x, col in ((30, left), (450, right)) for i, title in enumerate(col)]
    rows.sort(key=lambda r: r[1][0][1], reverse=reverse)
    lines, boxes = zip(*rows)
    boxes = [[(x*scale, y*scale) for x, y in rect] for rect in boxes]
    return docs._additional_text("", docs._merge_wrapped_ocr_lines(lines, boxes))


def preview(text):
    blocks = []
    service._append_block(blocks, text, "第 1 张 · 图片", ocr=True)
    work = service._finish_notice(blocks, "agent", False, [], {},
                                  received_at=datetime.fromisoformat("2033-02-14T12:00:00+08:00"))
    with pytest.raises(StopIteration) as result:
        work.send(None)
    return result.value.value.model_dump(mode="json")


@pytest.mark.parametrize("switch", [True, False])
@pytest.mark.parametrize("reverse,scale", [(False, 1), (True, 3)])
def test_separate_responsibility_columns(switch, reverse, scale):
    ours = ("你负责", "请上传海岸照片。", "请交回计数器。")
    others = ("组长负责", "请归还备用话筒。", "取消上传海岸照片。")
    cols = (others, ours) if switch else (ours, others)
    text = page(*cols, reverse=reverse, scale=scale)
    rows = preview(text)["data"]["items"]
    assert [r["text"] for r in rows] == ["请上传海岸照片", "请交回计数器"]
    assert all(r["needs_review"] and r["source"] == "第 1 张 · 图片" for r in rows)
    for col in cols:
        assert "\n".join(col) in text
    # Nothing disappears from the original evidence provided to model routes.
    evidence = []
    service._append_evidence(evidence, text, "第 1 张 · 图片", ocr=True)
    assert "".join(block.text for block in evidence) == text


def test_identical_lines_belong_to_both_roles():
    text = page(("值班员负责", "请提交工作记录。"), ("你负责", "请提交工作记录。"))
    assert text.count("请提交工作记录。") == 2
    assert [r["text"] for r in preview(text)["data"]["items"]] == ["请提交工作记录"]


def test_another_column_cannot_supply_a_publication_date():
    text = page(("我方负责", "请在明天15:30前提交出勤表。"),
                ("运营组负责", "通知日期2033年4月8日。"))
    row, = preview(text)["data"]["items"]
    assert not row["deadline_hint"] and "15:30" in row["time_hint"]


def test_own_date_retained_with_different_peer_date():
    text = page(("我方负责", "通知日期2033年4月7日。", "请在明天15:30前提交出勤表。"),
                ("运营组负责", "通知日期2033年4月8日。"))
    row, = preview(text)["data"]["items"]
    assert row["deadline_hint"] and row["deadline_hint"].startswith("2033-04-08")


def test_spanning_text_must_not_be_assigned_by_guessing_its_owner():
    raw = ("你负责", "管理员负责", "请上传明细。", "请核对日期。", "请审阅横跨两栏的说明。")
    boxes = (box(0,0), box(400,0), box(0,40), box(400,40), box(0,80,650))
    assert docs._merge_wrapped_ocr_lines(raw, boxes) == raw


def test_unordered_headers_need_confirmation():
    data = preview("你负责\n前台负责\n请上交蓝卡。\n请上交红卡。")
    assert data["warnings"] and "核对" in data["warnings"][0]
    assert not data["data"]["items"]


def test_plain_columns_keep_row_order():
    assert page(("事项", "确认雨量"), ("时限", "明早")) == "事项\n时限\n确认雨量\n明早"


def test_wrapping_in_a_single_column():
    assert docs._merge_wrapped_ocr_lines(("请提交港口巡检", "报告。"),
                                         (box(0, 5), box(1, 31))) == ("请提交港口巡检报告。",)


def test_three_columns_survive_image_reader_and_scoped_pixel_cache(monkeypatch):
    calls = []
    def recognize(image):
        calls.append(image.size)
        return SimpleNamespace(
            txts=("外勤负责", "您负责", "仓库负责", "请归还工作牌。", "请上传路线图。", "请提交库存表。"),
            boxes=[box(x, y) for y in [8, 52] for x in [10, 378, 760]])

    monkeypatch.setattr(docs, "_local_ocr", lambda: recognize)
    cache = docs.PixelCache()
    buf = BytesIO()
    with Image.new("RGB", (1100, 180), "white") as blank:
        blank.save(buf, "PNG")
    for owner in ("synthetic-one", "synthetic-one", "synthetic-two"):
        with docs.read_document(buf, "虚构.png", pixels=cache, owner=owner) as (count, pages):
            item, = pages
            assert count == 1 and not item.warnings
            assert "仓库负责\n请提交库存表。" in item.ocr_text
            row, = preview(item.ocr_text)["data"]["items"]
            assert row["text"] == "请上传路线图"
    assert len(calls) == 2

