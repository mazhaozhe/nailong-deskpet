"""Generate repeatable notice stress cases and run the local API in an isolated database.

Run from the repository root: python -m scripts.benchmark_notice --repeats 5 --verify
"""

from __future__ import annotations

import argparse
import io
import json
import os
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from statistics import median
from tempfile import TemporaryDirectory
from time import perf_counter
from uuid import uuid4

from docx import Document
from fastapi.testclient import TestClient
from PIL import Image, ImageDraw, ImageFont
from pypdf import PdfReader, PdfWriter
from pypdf.generic import DecodedStreamObject, DictionaryObject, NameObject


EXPECTED_QUALITY = {
    "pdf_completed_pages": 121,
    "pdf_last_scan_found": True,
    "pdf_repeated_scan_sources": 12,
    "word_actions": 300,
    "word_correct_deadlines": 300,
    "paste_actions": 1200,
    "paste_correct_deadlines": 1200,
    "revision_deadlines": ["2027-01-05T18:00:00+08:00"],
    "damaged_pdf_signaled": True,
    "oversize_upload_rejected": True,
    "concurrent_list_ok": True,
    "parallel_pdfs_completed": 4,
    "todos_created_without_confirmation": 0,
}


def scanned_pdf_page(text: str):
    font = Path(os.environ.get("WINDIR", "C:/Windows")) / "Fonts" / "arial.ttf"
    with Image.new("RGB", (960, 300), "white") as image:
        draw = ImageDraw.Draw(image)
        draw.text((42, 38), text, font=ImageFont.truetype(str(font), 49), fill="black")
        data = io.BytesIO()
        image.save(data, format="PDF", resolution=144)
    return PdfReader(io.BytesIO(data.getvalue())).pages[0]


def native_pdf_page(writer: PdfWriter, text: str):
    page = writer.add_blank_page(width=500, height=500)
    font = DictionaryObject({NameObject("/Type"): NameObject("/Font"),
                             NameObject("/Subtype"): NameObject("/Type1"),
                             NameObject("/BaseFont"): NameObject("/Helvetica")})
    page[NameObject("/Resources")] = DictionaryObject({
        NameObject("/Font"): DictionaryObject({NameObject("/F1"): font})
    })
    content = DecodedStreamObject()
    content.set_data(f"BT /F1 14 Tf 30 440 Td ({text}) Tj ET".encode("ascii"))
    page[NameObject("/Contents")] = writer._add_object(content)
    return page


def mixed_pdf() -> bytes:
    writer = PdfWriter()
    repeated_scan = scanned_pdf_page("Submit archive A\ndeadline: 2027-01-08 18:00")
    for index in range(1, 121):
        if index % 10 == 0:
            writer.add_page(repeated_scan)
        else:
            native_pdf_page(writer, "General introduction to the semester handover")
    writer.add_page(scanned_pdf_page("Submit addendum B\ndeadline: 2027-01-09 20:00"))
    result = io.BytesIO()
    writer.write(result)
    return result.getvalue()


def word_table() -> bytes:
    document = Document()
    document.add_heading("项目交接与截止清单", level=1)
    table = document.add_table(rows=1, cols=3)
    for cell, value in zip(table.rows[0].cells, ("交付事项", "截止时间", "提交格式")):
        cell.text = value
    for index in range(1, 301):
        cells = table.add_row().cells
        cells[0].text = f"提交交接材料 {index:03d}"
        cells[1].text = f"2027-01-{(index - 1) % 28 + 1:02d} 18:30"
        cells[2].text = "PDF"
    result = io.BytesIO()
    document.save(result)
    return result.getvalue()


def long_paste() -> str:
    return "\n".join(f"请上传材料 {index:04d}，截止 2027-01-08 20:00，使用 PDF。" for index in range(1, 1201))


def parse_file(client, name, data, *, mode="standard"):
    response = client.post("/api/notice/document", params={"filename": name, "mode": mode}, content=data,
                           headers={"Content-Type": "application/octet-stream"})
    response.raise_for_status()
    return [json.loads(line) for line in response.iter_lines()]


def run_cases(client, repeats: int):
    pdf, word, pasted = mixed_pdf(), word_table(), long_paste()
    timings = {}
    quality = {}

    def run(label, operation):
        durations = []
        for _ in range(repeats):
            start = perf_counter()
            result = operation()
            durations.append(round((perf_counter() - start) * 1000, 1))
        timings[label] = {"first_ms": durations[0], "warm_median_ms": median(durations[1:] or durations),
                          "max_ms": max(durations), "runs_ms": durations}
        return result

    def parse_paste(text, mode="standard"):
        return client.post("/api/notice/parse", json={"notice_text": text, "mode": mode}).raise_for_status().json()

    pdf_events = run("mixed_pdf_121_pages_13_scans", lambda: parse_file(client, "交接档案.pdf", pdf))
    pdf_items = pdf_events[-1]["data"]["items"]
    quality["pdf_completed_pages"] = pdf_events[-2]["processed"]
    quality["pdf_last_scan_found"] = any("addendum B" in item["text"] and "121" in item["source"] for item in pdf_items)
    quality["pdf_repeated_scan_sources"] = max(len(item["sources"]) for item in pdf_items if "archive A" in item["text"])

    word_events = run("word_table_300_rows", lambda: parse_file(client, "交付表.docx", word))
    word_items = [item for item in word_events[-1]["data"]["items"] if item["text"].startswith("提交交接材料")]
    quality["word_actions"] = len(word_items)
    quality["word_correct_deadlines"] = sum(item["deadline_hint"] == f"2027-01-{i % 28 + 1:02d}T18:30:00+08:00"
                                            for i, item in enumerate(word_items))

    pasted_items = run("pasted_1200_actions", lambda: parse_paste(pasted))["data"]["items"]
    quality["paste_actions"] = len(pasted_items)
    quality["paste_correct_deadlines"] = sum(item["deadline_hint"] == "2027-01-08T20:00:00+08:00" for item in pasted_items)

    revision = "通知日期 2026年12月28日。旧通知要求12月30日 18:00前上传登记单，已作废。请在下周二 18:00 前上传登记单。"
    revision_items = parse_paste(revision)["data"]["items"]
    quality["revision_deadlines"] = [item["deadline_hint"] for item in revision_items if item["deadline_hint"]]

    quality["damaged_pdf_signaled"] = parse_file(client, "坏文件.pdf", b"%PDF-invalid")[-1]["type"] == "error"
    resp = client.post("/api/notice/document", params={"filename": "过大.pdf"}, content=b"",
                       headers={"Content-Length": str(51 * 1024 * 1024)})
    quality["oversize_upload_rejected"] = resp.status_code == 413

    with ThreadPoolExecutor(max_workers=5) as pool:
        start = perf_counter()
        work = [pool.submit(parse_file, client, "并行交接.pdf", pdf) for _ in range(4)]
        ping_started = perf_counter()
        ping = pool.submit(client.get, "/api/todos")
        quality["concurrent_list_ok"] = ping.result().status_code == 200
        timings["todo_list_during_four_uploads_ms"] = round((perf_counter() - ping_started) * 1000, 1)
        quality["parallel_pdfs_completed"] = sum(job.result()[-1]["type"] == "result" for job in work)
        timings["four_concurrent_pdfs_total_ms"] = round((perf_counter() - start) * 1000, 1)
    quality["todos_created_without_confirmation"] = len(client.get("/api/todos").json()["data"])
    return {"quality": quality, "timings": timings}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repeats", type=int, default=3)
    parser.add_argument("--verify", action="store_true", help="Fail if any quality check differs from the expected result.")
    args = parser.parse_args()
    if args.repeats < 1:
        parser.error("--repeats must be at least 1")
    with TemporaryDirectory(prefix="deskpet-notice-benchmark-") as directory:
        os.environ["DESKPET_DATA_DIR"] = directory
        from apps.deskpet.backend.app import create_app

        with TestClient(create_app(), headers={"X-User-Id": str(uuid4())}) as client:
            client.post("/api/settings/model-switch", json={"state": "off"}).raise_for_status()
            result = run_cases(client, args.repeats)
    print(json.dumps(result, ensure_ascii=True, indent=2))
    if args.verify:
        mismatches = [f"{key}: got {result['quality'][key]!r}, expected {value!r}"
                      for key, value in EXPECTED_QUALITY.items() if result["quality"][key] != value]
        if mismatches:
            raise SystemExit("\n".join(mismatches))


if __name__ == "__main__":
    main()
