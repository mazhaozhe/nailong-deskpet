from io import BytesIO
from pathlib import Path

import pytest
from docx import Document
from PIL import Image, ImageDraw, ImageFont
from pypdf import PdfReader, PdfWriter
from pypdf.generic import DecodedStreamObject, DictionaryObject, NameObject


def read(file, name):
    from apps.deskpet.backend.notice_documents import read_document

    with read_document(file, name) as (total, pages):
        result = list(pages)
    assert total == len(result)
    return result


def test_ocr_rejoins_wrapped_lines_and_keeps_distinct_paragraphs():
    from apps.deskpet.backend.notice_documents import _merge_wrapped_ocr_lines

    lines = ("实验课提醒", "请提交P", "DF格式的实验报告。", "在群里回复座位号")
    bounds = [(0, 0, 60, 16), (1, 34, 150, 50), (2, 55, 115, 71), (0, 90, 100, 106)]
    boxes = [[(left, top), (right, top), (right, bottom), (left, bottom)]
             for left, top, right, bottom in bounds]
    assert _merge_wrapped_ocr_lines(lines, boxes) == (
        "实验课提醒", "请提交PDF格式的实验报告。", "在群里回复座位号",
    )


def test_ocr_reuses_identical_pixels_within_document_only(monkeypatch):
    from types import SimpleNamespace
    from apps.deskpet.backend import notice_documents

    calls = []

    def recognize(image):
        color = image.getpixel((0, 0))
        calls.append(color)
        return SimpleNamespace(txts=[str(color)], boxes=None)

    monkeypatch.setattr(notice_documents, "_local_ocr", lambda: recognize)
    ocr = notice_documents._DocumentOcr()
    with Image.new("RGB", (20, 10), "white") as first, Image.new("RGB", (20, 10), "black") as second:
        assert ocr.recognize(first) == (("(255, 255, 255)",), "")
        assert ocr.recognize(first) == (("(255, 255, 255)",), "")
        assert ocr.recognize(second) == (("(0, 0, 0)",), "")
        notice_documents._DocumentOcr().recognize(first)
    assert calls == [(255, 255, 255), (0, 0, 0), (255, 255, 255)]


def test_word_cells_keep_run_order_breaks_and_nested_tables():
    document = Document()
    table = document.add_table(rows=1, cols=3)
    left, center, right = table.rows[0].cells
    left.text = "提交"
    left.paragraphs[0].add_run("报告").bold = True
    center.text = "甲\t乙\n丙"
    right.text = "另附"
    right.add_table(rows=1, cols=1).cell(0, 0).text = "签名页"
    stream = BytesIO()
    document.save(stream)
    [page] = read(stream, "混排.docx")
    assert page.text == "提交报告 | 甲\t乙\n丙 | 另附 / 签名页"


def test_word_preserves_paragraphs_and_tables():
    document = Document()
    document.add_heading("交付要求", level=1)
    document.add_paragraph("提交源代码")
    table = document.add_table(rows=2, cols=2)
    table.cell(0, 0).text = "交付物"
    table.cell(0, 1).text = "日期"
    table.cell(1, 0).text = "提交答辩稿"
    table.cell(1, 1).text = "12月3日 18:00"
    document.add_paragraph("提交测试报告")
    file = BytesIO()
    document.save(file)
    file.seek(0)

    pages = read(file, "作业.docx")
    text = "\n".join(page.text for page in pages)
    assert text.index("提交源代码") < text.index("提交答辩稿") < text.index("提交测试报告")
    table_page = next(page for page in pages if "提交答辩稿" in page.text)
    assert "表格" in table_page.location
    assert "12月3日 18:00" in table_page.text


def test_pdf_reconnects_wrapped_prose_without_erasing_list_boundaries():
    from apps.deskpet.backend.notice_documents import _join_pdf_prose

    text = ("出游前的通知\n明天傍晚六点我下课，出教室就\n"
            "会把名单发给老师。你把紧急联系\n人补好后私发给我。\n1. 提交报告\n2. 提交照片")
    assert _join_pdf_prose(text) == (
        "出游前的通知\n明天傍晚六点我下课，出教室就会把名单发给老师。"
        "你把紧急联系人补好后私发给我。\n1. 提交报告\n2. 提交照片"
    )


def test_pdf_ocr_deduplicates_prose_with_different_wrapping_without_losing_image_actions():
    from apps.deskpet.backend.notice_documents import _additional_text

    text = "你把紧急联系\n人补全。线下截止2027-01-10 18:00。"
    lines = ("你把紧急联系人", "补全。请购买车票。", "线下截止2027-01-11 18:00。")
    assert _additional_text(text, lines) == "请购买车票。\n线下截止2027-01-11 18:00。"


def test_pdf_keeps_unbulleted_actions_with_separate_deadlines_on_separate_lines():
    from apps.deskpet.backend.notice_documents import _join_pdf_prose

    text = "请提交阶段总结，格式为PDF，截止2027年1月5日18:00\n请上传预算审批表，截止2027年1月6日20:00"
    assert _join_pdf_prose(text) == text


def test_pdf_does_not_discard_ocr_instruction_inside_negative_selectable_sentence():
    from apps.deskpet.backend.notice_documents import _additional_text

    assert _additional_text("旧版安排：不要上传身份证照片。", ["上传身份证照片。"]) == "上传身份证照片。"


def test_word_recognizes_an_image_inside_a_table():
    document = Document()
    cell = document.add_table(rows=1, cols=1).cell(0, 0)
    cell.text = "提交要求"
    image = BytesIO()
    transparent = Image.new("RGBA", (960, 260))
    ImageDraw.Draw(transparent).text((40, 60), "请提交实验报告", font=windows_font("msyh.ttc"), fill="black")
    transparent.save(image, format="PNG")
    cell.paragraphs[0].add_run().add_picture(image)
    file = BytesIO()
    document.save(file)
    file.seek(0)

    [section] = read(file, "图片表格.docx")
    assert section.text == "提交要求"
    assert "表格" in section.location
    assert "请提交实验报告" in section.ocr_text


@pytest.mark.parametrize("encoding", ["utf-8-sig", "gb18030"])
def test_text_encoding(encoding):
    file = BytesIO("请提交实验报告".encode(encoding))
    assert read(file, "notice.TXT")[0].text == "请提交实验报告"


def add_text_page(writer, text):
    page = writer.add_blank_page(width=500, height=500)
    font = DictionaryObject({
        NameObject("/Type"): NameObject("/Font"),
        NameObject("/Subtype"): NameObject("/Type1"),
        NameObject("/BaseFont"): NameObject("/Helvetica"),
    })
    page[NameObject("/Resources")] = DictionaryObject({
        NameObject("/Font"): DictionaryObject({NameObject("/F1"): font}),
    })
    content = DecodedStreamObject()
    content.set_data(f"BT /F1 18 Tf 50 455 Td ({text}) Tj ET".encode("ascii"))
    page[NameObject("/Contents")] = writer._add_object(content)
    return page


def notice_image(text, font):
    image = Image.new("RGB", (960, 260), "white")
    ImageDraw.Draw(image).text((40, 60), text, font=font, fill="black")
    return image


def image_pdf(text, font):
    stream = BytesIO()
    notice_image(text, font).save(stream, format="PDF", resolution=144)
    stream.seek(0)
    return PdfReader(stream).pages[0]


def windows_font(name):
    candidate = Path("C:/Windows/Fonts", name)
    if not candidate.is_file():
        pytest.skip(f"Fixture font missing: {name}")
    return ImageFont.truetype(str(candidate), 60)


def test_pdf_recognizes_mixed_image_on_page_31_and_full_scanned_page():
    font = windows_font("arial.ttf")
    writer = PdfWriter()
    for number in range(1, 31):
        add_text_page(writer, f"Background notes {number}")
    mixed = add_text_page(writer, "This is editable PDF text")
    mixed.merge_page(image_pdf("Submit the ZIP archive", font))
    writer.add_page(image_pdf("Deadline December 12", font))
    file = BytesIO()
    writer.write(file)
    file.seek(0)

    pages = read(file, "长通知.pdf")
    assert pages[30].location == "第 31 页"
    assert "This is editable PDF text" in pages[30].text
    assert "Submit the ZIP archive" in pages[30].ocr_text
    assert "This is editable PDF text" not in pages[30].ocr_text
    assert "Deadline December 12" in pages[31].ocr_text


def test_pdf_recognizes_simplified_chinese_from_a_scanned_page():
    writer = PdfWriter()
    writer.add_page(image_pdf("请提交实验报告", windows_font("msyh.ttc")))
    file = BytesIO()
    writer.write(file)
    file.seek(0)

    assert "请提交实验报告" in read(file, "扫描通知.pdf")[0].ocr_text


def test_pdf_preserves_distinct_deadlines_when_ocr_is_merged():
    writer = PdfWriter()
    page = add_text_page(writer, "Deadline 12/2")
    page.merge_page(image_pdf("Deadline 1/22", windows_font("arial.ttf")))
    file = BytesIO()
    writer.write(file)

    [result] = read(file, "日期.pdf")
    assert "Deadline 12/2" in result.text
    assert "Deadline 1/22" in result.ocr_text


def test_pdf_keeps_native_text_when_local_ocr_is_unavailable(monkeypatch):
    from apps.deskpet.backend import notice_documents

    def missing_engine():
        raise ImportError("OCR backend not installed")

    monkeypatch.setattr(notice_documents, "_local_ocr", missing_engine)
    writer = PdfWriter()
    page = add_text_page(writer, "Visible notice")
    page.merge_page(image_pdf("Submit the ZIP archive", windows_font("arial.ttf")))
    file = BytesIO()
    writer.write(file)

    [result] = read(file, "部分读取.pdf")
    assert result.text == "Visible notice"
    assert not result.ocr_text
    assert any("OCR" in warning for warning in result.warnings)
