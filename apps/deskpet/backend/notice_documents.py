"""Read notices locally and keep selectable text separate from OCR evidence."""

from __future__ import annotations

import logging
import math
import os
import re
import unicodedata
from collections import OrderedDict
from contextlib import closing, contextmanager
from dataclasses import dataclass
from functools import lru_cache
from hashlib import sha256
from io import BytesIO
from pathlib import Path
from threading import Lock
from time import monotonic
from typing import BinaryIO, Iterable, Iterator
from zipfile import BadZipFile

import pypdfium2 as pdfium
from docx import Document
from docx.opc.exceptions import PackageNotFoundError
from docx.oxml.ns import qn
from docx.table import Table
from docx.text.paragraph import Paragraph
from lxml.etree import XMLSyntaxError
from PIL import Image, ImageOps

from apps.deskpet.backend.notice_actions import is_timing_line

logger = logging.getLogger(__name__)
_IMAGE_SUFFIXES = frozenset({".png", ".jpg", ".jpeg"})
DOCUMENT_SUFFIXES = frozenset({".pdf", ".docx", ".txt"}) | _IMAGE_SUFFIXES
UNSUPPORTED_NOTICE_FILE = "仅支持 PDF、DOCX、TXT、PNG、JPG 和 JPEG 文件。"
_MAX_IMAGE_SIDE = 2000
_MAX_IMAGE_PIXELS = 25_000_000
_OCR_CACHE_LIMIT = 16
_DEADLINE_HEADERS = {"截止", "截止日期", "截止时间", "提交截止", "提交截止时间", "deadline", "due date"}
_ACTION_HEADERS = {"事项", "待办", "任务", "交付事项", "提交事项", "交付物", "action", "task", "deliverable"}
_PDFIUM_LOCK = Lock()  # PDFium calls cannot run concurrently, even on separate files.
_OCR_LOCK = Lock()  # RapidOCR keeps mutable parameters on the shared engine.


class DocumentReadError(ValueError):
    """A document could not be opened or decoded."""


@dataclass(frozen=True)
class DocumentPage:
    location: str
    text: str
    ocr_text: str = ""
    warnings: tuple[str, ...] = ()
    timing_for: str = ""
    cells: tuple[tuple[int, int, int, int], ...] = ()
    original: str = ""


@lru_cache(maxsize=1)
def _local_ocr():
    import rapidocr

    models = Path(rapidocr.__file__).resolve().parent / "models"
    # Explicit paths keep missing assets from triggering an automatic download.
    return rapidocr.RapidOCR(params={
        "Det.model_path": str(models / "PP-OCRv6_det_small.onnx"),
        "Cls.model_path": str(models / "ch_ppocr_mobile_v2.0_cls_mobile.onnx"),
        "Rec.model_path": str(models / "PP-OCRv6_rec_small.onnx"),
        "EngineConfig.onnxruntime.intra_op_num_threads": max(1, min(6, (os.cpu_count() or 4) // 2)),
        "EngineConfig.onnxruntime.inter_op_num_threads": 1,
        "Global.log_level": "warning",
    })


class PixelCache:
    """Short-lived recognized lines only. Never cache images, page links or tasks."""
    ttl = 120
    max_chars = 16_384
    limit = 32

    def __init__(self):
        self._entries = OrderedDict()
        self._lock = Lock()

    def get(self, owner, key):
        with self._lock:
            now = monotonic()
            while self._entries and now - next(iter(self._entries.values()))[0] >= self.ttl:
                self._entries.popitem(last=False)
            entry = self._entries.get((owner, key))
            return entry[1] if entry else None

    def put(self, owner, key, lines):
        if not owner or not lines or sum(map(len, lines)) > self.max_chars:
            return
        with self._lock:
            self._entries.pop((owner, key), None)
            self._entries[owner, key] = monotonic(), tuple(lines)
            if len(self._entries) > self.limit:
                self._entries.popitem(last=False)


class _DocumentOcr:
    def __init__(self, cache: PixelCache | None = None, owner: str = ""):
        self.cache = cache if owner and owner != "anon-smoke" else None
        self.owner = owner
        self.unavailable = False
        self.results: OrderedDict[tuple[str, tuple[int, int], bytes], tuple[str, ...]] = OrderedDict()

    def recognize(self, image: Image.Image) -> tuple[tuple[str, ...], str]:
        unavailable_warning = "本地 OCR 无法启动，图片文字可能缺失。"
        if self.unavailable:
            return (), unavailable_warning
        key = (image.mode, image.size, sha256(image.tobytes()).digest())
        if key in self.results:
            self.results.move_to_end(key)
            return self.results[key], ""
        if self.cache and (hit := self.cache.get(self.owner, key)):
            return hit, ""
        with _OCR_LOCK:
            # Another document may have finished identical pixels while we waited.
            if self.cache and (hit := self.cache.get(self.owner, key)):
                return hit, ""
            try:
                engine = _local_ocr()
            except Exception:
                self.unavailable = True
                logger.exception("Unable to initialize local notice OCR")
                return (), unavailable_warning
            try:
                result = engine(image)
                lines = _merge_wrapped_ocr_lines(tuple(result.txts or ()), result.boxes)
            except Exception:
                logger.exception("Local notice OCR failed on an image")
                return (), "图片识别失败，图片文字可能缺失。"
            if self.cache:
                self.cache.put(self.owner, key, lines)
        self.results[key] = lines
        if len(self.results) > _OCR_CACHE_LIMIT:
            self.results.popitem(last=False)
        return lines, ""


_OWNER = re.compile(r"(?P<who>[\w·]{1,16})(?:负责|的任务|的分工)[：:]?")
_READER = {"你", "您", "我方", "我们", "本人", "自己"}


def _role_columns(lines, bounds):
    """Only transpose a grid with aligned owner headings and clear gutters."""
    if len(lines) < 4:
        return None
    top = min(b[1] for b in bounds)
    height = sorted(b[3] - b[1] for b in bounds)[len(lines)//2]
    if height <= 0:
        return None
    heads = sorted((i for i,b in enumerate(bounds) if b[1]-top < height*.6),
                   key=lambda i: bounds[i][0])
    if not 2 <= len(heads) <= 12 or not all(_OWNER.fullmatch(lines[i].strip()) for i in heads):
        return None
    starts = [bounds[i][0] for i in heads]
    columns = [[] for _ in starts]
    for i, (left, y, right, _) in enumerate(bounds):
        ix = min(range(len(starts)), key=lambda j: abs(starts[j]-left))
        if abs(starts[ix]-left) > height*1.5:
            return None
        if ix+1 < len(starts) and right > starts[ix+1]-height*.5:
            return None
        columns[ix].append(i)
    groups = []
    for head, indices in zip(heads, columns):
        indices.sort(key=lambda i: bounds[i][1])
        if len(indices) < 2 or indices[0] != head:
            return None
        body = _wrap_lines([lines[i] for i in indices[1:]], [bounds[i] for i in indices[1:]])
        groups.append("\n".join([lines[head], *body]))
    # Keep repetitions under distinct owners through _additional_text deduplication.
    return tuple(groups)


def reader_column(text: str) -> str | None:
    """Local fallback only. None indicates a flattened, unattributable owner grid."""
    lines = text.splitlines()
    headings = [(i, match["who"]) for i, line in enumerate(lines)
                if (match := _OWNER.fullmatch(line.strip()))]
    if len(headings) < 2 or headings[0][0] != 0:
        return text
    sections = [(i+1, headings[k+1][0] if k+1 < len(headings) else len(lines), who)
                for k, (i, who) in enumerate(headings)]
    if any(start >= end for start, end, _ in sections):
        return None
    own = ["\n".join(lines[start:end]) for start, end, who in sections if who in _READER]
    return "\n".join(own) if own else None


def _merge_wrapped_ocr_lines(lines, boxes) -> tuple[str, ...]:
    """Reassemble tightly spaced, aligned lines when the preceding line fills the text width."""
    if boxes is None or len(lines) != len(boxes) or len(lines) < 2:
        return lines
    bounds = []
    for box in boxes:
        xs, ys = zip(*box)
        bounds.append((min(xs), min(ys), max(xs), max(ys)))
    return _role_columns(lines, bounds) or _wrap_lines(lines, bounds)


def _wrap_lines(lines, bounds):
    right_edge = max(right for _, _, right, _ in bounds)
    merged = [lines[0]]
    for index in range(1, len(lines)):
        previous = lines[index - 1].rstrip()
        current = lines[index].lstrip()
        left, top, right, bottom = bounds[index - 1]
        next_left, next_top, _, next_bottom = bounds[index]
        height = bottom - top
        continuation = (
            len(previous) >= 2 and current and not previous.endswith(tuple("。！？!?；;."))
            and not re.match(r"(?:[•●▪]|\d+[、.)]|[一二三四五六七八九十]+、)", current)
            and right_edge - right <= height and abs(left - next_left) <= height * 0.5
            and 0 <= next_top - bottom <= height * 0.65
            and height * 0.75 <= next_bottom - next_top <= height * 1.35
        )
        if continuation:
            end_word = re.search(r"[A-Za-z0-9]+$", previous)
            start_word = re.match(r"[A-Za-z0-9]+", current)
            separator = ""
            if end_word and start_word:
                combined = (end_word[0] + start_word[0]).upper()
                if combined not in {"PDF", "DOCX", "PPTX", "XLSX"}:
                    separator = " "
            merged[-1] = merged[-1].rstrip() + separator + current
        else:
            merged.append(lines[index])
    return tuple(merged)


def _normalized_line(line: str) -> str:
    return " ".join(unicodedata.normalize("NFKC", line).casefold().split())


_PROSE_PUNCTUATION = re.compile(r"[，、。；！？]|[,;]")
_LIST_LINE = re.compile(r"^\s*(?:[-•▪]|[（(]?[一二三四五六七八九十0-9]{1,3}[、.)）])")
_REQUEST_LINE = re.compile(r"^(?:请|麻烦|务必|记得|必须|须)")
_SENTENCE_END = re.compile(r"(?<=[。！？；!?;])")


def _join_pdf_prose(text: str) -> str:
    """Join likely PDF text-layer wraps without flattening headings or lists."""
    lines = text.splitlines()
    if not lines:
        return text
    width = max(len(line.strip()) for line in lines)
    joined = [lines[0].strip()]
    for before, after in zip(lines, lines[1:]):
        before, after = before.strip(), after.strip()
        if (after and len(before) >= max(10, width * 0.76) and _PROSE_PUNCTUATION.search(before)
                and not before.endswith(tuple("。！？；.!?;：:"))
                and not (_LIST_LINE.match(after) or _REQUEST_LINE.match(after))):
            separator = " " if before[-1].isascii() and after[0].isascii() else ""
            joined[-1] += separator + after
        else:
            joined.append(after)
    return "\n".join(joined)


def _additional_text(text: str, lines: Iterable[str]) -> str:
    from collections import Counter
    # OCR line numbers carry position. Identical rows can belong to different people.
    additional = [line.strip() for line in lines if any(c.isalnum() for c in line)]
    if not text:
        return "\n".join(additional)
    # Match whole selectable lines one-for-one first. OCR can place an
    # independent unpunctuated image caption after a complete printed line.
    printed = [_normalized_line(line) for line in text.splitlines() if line.strip()]
    visible = Counter(printed)
    remaining = []
    for line in additional:
        key = _normalized_line(line)
        if visible[key] and len(key) >= 8 and not re.search(r"不|无须|不用|取消|作废", key):
            visible[key] -= 1
        else:
            remaining.append(line)
    additional = remaining
    unmatched = []
    for line in printed:
        if visible[line]:
            unmatched.append(line)
            visible[line] -= 1
    selectable = Counter(_normalized_line(part).replace(" ", "")
                         for part in _SENTENCE_END.split("\n".join(unmatched)))
    # OCR can wrap a sentence over several lines. Compare the full sentence so
    # a shorter instruction cannot be mistaken for a longer one containing a negation.
    kept = []
    for part in _SENTENCE_END.split("\n".join(additional)):
        key = _normalized_line(part).replace(" ", "")
        if key and selectable[key]:
            selectable[key] -= 1
        else:
            kept.append(part)
    return "".join(kept).strip()


def _pdf_page_content(pdf, index: int) -> tuple[str, Image.Image | None, list[str]]:
    warnings = []
    with _PDFIUM_LOCK, closing(pdf[index]) as page:
        try:
            with closing(page.get_textpage()) as text_page:
                text = text_page.get_text_bounded().replace("\r\n", "\n").strip()
        except pdfium.PdfiumError:
            text = ""
            warnings.append("读取 PDF 文本层失败。")

        try:
            objects = [pdfium.raw.FPDF_PAGEOBJ_IMAGE] if text else None
            has_content = next(page.get_objects(filter=objects), None) is not None
            has_annotations = not text and pdfium.raw.FPDFPage_GetAnnotCount(page) > 0
            if not (has_content or has_annotations):
                return text, None, warnings
            width, height = page.get_size()
            longest_side = max(width, height)
            if min(width, height) <= 0 or not math.isfinite(longest_side):
                raise ValueError("Invalid PDF page size")
            scale = min(3, _MAX_IMAGE_SIDE / longest_side)
            with closing(page.render(scale=scale, rev_byteorder=True)) as bitmap:
                return text, bitmap.to_pil().copy(), warnings
        except (pdfium.PdfiumError, ValueError, OSError):
            warnings.append("无法渲染 PDF 页面，图片文字可能缺失。")
            return text, None, warnings


def _pdf_pages(pdf, total: int, ocr: _DocumentOcr) -> Iterator[DocumentPage]:
    for index in range(total):
        location = f"第 {index + 1} 页"
        try:
            text, image, warnings = _pdf_page_content(pdf, index)
        except pdfium.PdfiumError:
            yield DocumentPage(location, "", warnings=("无法打开这一页。",))
            continue
        ocr_text = ""
        if image is not None:
            with image:
                lines, warning = ocr.recognize(image)
            if warning:
                warnings.append(warning)
            ocr_text = _additional_text(text, lines)
        yield DocumentPage(location, _join_pdf_prose(text), ocr_text, tuple(warnings), original=text)


_CELL_PROPERTIES, _PARAGRAPH, _RUN, _TEXT = map(qn, ("w:tcPr", "w:p", "w:r", "w:t"))


def _cell_text(cell) -> str:
    # Plain cells have one paragraph, one run and one text node. Let python-docx
    # handle breaks, links, styled runs and nested tables in document order.
    tc = cell._tc
    if len(tc) == 2 and tc[0].tag == _CELL_PROPERTIES and tc[1].tag == _PARAGRAPH:
        paragraph = tc[1]
        if len(paragraph) == 1 and paragraph[0].tag == _RUN:
            run = paragraph[0]
            if len(run) == 1 and run[0].tag == _TEXT:
                return (run[0].text or "").strip()
    parts = (block.text if isinstance(block, Paragraph) else _table_text(block)
             for block in cell.iter_inner_content())
    return " / ".join(part.strip() for part in parts if part.strip())


def _plain_grid(table: Table) -> str | None:
    """Fast traversal for rectangular, single-run tables. Fall back as a unit."""
    if table._tbl.xpath(".//w:vMerge|.//w:gridSpan|.//w:gridBefore|.//w:gridAfter|.//w:tbl"):
        return None
    lines = []
    columns = len(table.columns)
    for row in table._tbl.tr_lst:
        cells = row.tc_lst
        if len(cells) != columns:
            return None
        fields = []
        for tc in cells:
            if len(tc) != 2 or tc[0].tag != _CELL_PROPERTIES or tc[1].tag != _PARAGRAPH:
                return None
            para = tc[1]
            if len(para) != 1 or para[0].tag != _RUN or len(para[0]) != 1 or para[0][0].tag != _TEXT:
                return None
            fields.append((para[0][0].text or "").strip())
        if not lines:
            headers = [_normalized_line(x).rstrip(":") for x in fields]
            if not any(fields) or any(x in _ACTION_HEADERS for x in headers[1:]):
                return None
            deadlines = [i for i, name in enumerate(headers) if name in _DEADLINE_HEADERS]
        else:
            for i in deadlines:
                if fields[i]:
                    fields[i] = f"截止：{fields[i]}"
        if any(fields):
            lines.append(" | ".join(fields))
    return "\n".join(lines)


def _table_text(table: Table, positions=None) -> str:
    plain = _plain_grid(table)
    if plain is not None:
        if positions is not None:
            start = 0
            for row, line in enumerate(plain.splitlines(), 1):
                for column, field in enumerate(line.split(" | "), 1):
                    positions.append((start, start + len(field), row, column))
                    start += len(field) + 3
                start -= 2
        return plain
    rows = []
    coordinates = []
    seen = {}
    deadline_columns = set()
    action_columns = set()
    action_rows = {}
    for row_index, row in enumerate(table.rows):
        cells = {}
        continued_row = None
        for column, cell in enumerate(row.cells, start=row.grid_cols_before):
            tc = cell._tc
            if tc in seen:
                first_column, value = seen[tc]
                if column != first_column:
                    continue  # same horizontal span
                if tc in action_rows:
                    continued_row = action_rows[tc]
                elif column in deadline_columns:
                    cells[column] = value
                continue
            text = _cell_text(cell)
            if row_index == 0:
                header = _normalized_line(text).rstrip(":")
                if header in _DEADLINE_HEADERS:
                    deadline_columns.add(column)
                elif header in _ACTION_HEADERS:
                    action_columns.add(column)
            elif text:
                if column in deadline_columns:
                    text = f"截止：{text}"
                elif column in action_columns:
                    action_rows[tc] = len(rows)
            seen[tc] = column, text
            cells[column] = text
        if any(cells.values()):
            # Rules expect the action first, even in a table sorted by owner or date.
            order = sorted(cells, key=lambda col: col not in action_columns)
            fields = [cells[col] for col in order]
            coords = [(row_index + 1, col + 1, len(cells[col])) for col in order]
            text = " | ".join(fields)
            if continued_row is not None:
                rows[continued_row] += f" | {text}"
                coordinates[continued_row].extend(coords)
            else:
                rows.append(text)
                coordinates.append(coords)
    if positions is not None:
        start = 0
        for line in coordinates:
            for row, column, size in line:
                positions.append((start, start + size, row, column))
                start += size + 3
            start -= 2
    return "\n".join(rows)


def _recognize_image(source: Image.Image, ocr: _DocumentOcr) -> tuple[tuple[str, ...], str]:
    if source.width * source.height > _MAX_IMAGE_PIXELS:
        raise DocumentReadError("图片像素过多，请缩小图片后再试。")
    with ImageOps.exif_transpose(source) as image:
        image.thumbnail((_MAX_IMAGE_SIDE, _MAX_IMAGE_SIDE))
        with image.convert("RGBA") as rgba, Image.new("RGB", image.size, "white") as rgb:
            rgb.paste(rgba, mask=rgba.getchannel("A"))
            return ocr.recognize(rgb)


def _image_pages(file: BinaryIO, ocr: _DocumentOcr) -> Iterator[DocumentPage]:
    try:
        with Image.open(file, formats=("PNG", "JPEG")) as source:
            lines, warning = _recognize_image(source, ocr)
    except DocumentReadError:
        raise
    except (OSError, ValueError, SyntaxError, Image.DecompressionBombError) as exc:
        raise DocumentReadError("无法读取图片，请选择完整的 PNG、JPG 或 JPEG 文件。") from exc
    yield DocumentPage("第 1 张", "", _additional_text("", lines), (warning,) if warning else ())


def _word_image_lines(block: Paragraph | Table, ocr: _DocumentOcr, warnings: list[str]) -> Iterator[str]:
    image_ids = (blip.get(qn("r:embed")) for blip in block._element.xpath(".//a:blip"))
    for image_id in image_ids:
        if image_id is None:
            continue
        try:
            part = block.part.related_parts[image_id]
            with Image.open(BytesIO(part.blob)) as source:
                lines, warning = _recognize_image(source, ocr)
        except (KeyError, OSError, ValueError, Image.DecompressionBombError):
            warnings.append("无法读取 Word 内嵌图片，图片文字可能缺失。")
            continue
        if warning:
            warnings.append(warning)
        yield from lines


def _word_pages(blocks: list[Paragraph | Table], ocr: _DocumentOcr) -> Iterator[DocumentPage]:
    heading = ""
    preceding = ""
    para_count = table_count = 0
    for block in blocks:
        paragraph = False
        positions = []
        if isinstance(block, Table):
            table_count += 1
            location = f"表格 {table_count}"
            text = _table_text(block, positions)
        else:
            para_count += 1
            location = f"第 {para_count} 段"
            text = block.text.strip()
            if text and block.style.style_id.startswith(("Heading", "Title")):
                heading = " ".join(text.split())[:100]
            else:
                paragraph = bool(text)
        if heading:
            location = f"{heading} · {location}"
        warnings: list[str] = []
        # Embedded illustrations and typed text occupy distinct locations.
        ocr_text = _additional_text("", _word_image_lines(block, ocr, warnings))
        # Keep the original paragraph and its source for model review. Blank paragraphs,
        # headings and tables end the preceding task's chain of timing corrections.
        timing_for = preceding if paragraph and preceding and is_timing_line(text) else ""
        preceding = timing_for or (location if paragraph else "")
        yield DocumentPage(location, text, ocr_text, tuple(dict.fromkeys(warnings)), timing_for, tuple(positions))


def _plain_text(file: BinaryIO) -> str:
    data = file.read()
    encodings = ("utf-16",) if data.startswith((b"\xff\xfe", b"\xfe\xff")) else ("utf-8-sig", "gb18030")
    for encoding in encodings:
        try:
            return data.decode(encoding).strip()
        except UnicodeDecodeError:
            continue
    raise DocumentReadError("无法读取 TXT 编码，请另存为 UTF-8 后重试。")


@contextmanager
def read_document(file: BinaryIO, filename: str, *, pixels: PixelCache | None = None, owner: str = "") -> Iterator[tuple[int, Iterator[DocumentPage]]]:
    """Yield the section count and a streaming iterator over the selected document."""
    ocr = _DocumentOcr(pixels, owner)
    suffix = Path(filename).suffix.lower()
    file.seek(0)
    if suffix == ".pdf":
        try:
            with _PDFIUM_LOCK:
                pdf = pdfium.PdfDocument(file)
        except pdfium.PdfiumError as exc:
            if exc.err_code == pdfium.raw.FPDF_ERR_PASSWORD:
                raise DocumentReadError("请先解除 PDF 密码保护，再选择文件。") from exc
            raise DocumentReadError("无法打开 PDF，请检查文件是否完整。") from exc
        try:
            with _PDFIUM_LOCK:
                total = len(pdf)
            yield total, _pdf_pages(pdf, total, ocr)
        finally:
            with _PDFIUM_LOCK:
                pdf.close()
    elif suffix == ".docx":
        try:
            blocks = list(Document(file).iter_inner_content())
        except (BadZipFile, PackageNotFoundError, XMLSyntaxError, KeyError, ValueError) as exc:
            raise DocumentReadError("无法打开 Word 文档，请检查文件是否完整。") from exc
        yield len(blocks), _word_pages(blocks, ocr)
    elif suffix == ".txt":
        yield 1, iter((DocumentPage("TXT 全文", _plain_text(file)),))
    elif suffix in _IMAGE_SUFFIXES:
        yield 1, _image_pages(file, ocr)
    else:
        raise DocumentReadError(UNSUPPORTED_NOTICE_FILE)
