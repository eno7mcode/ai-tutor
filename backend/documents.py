from io import BytesIO
from pathlib import Path
from fastapi import UploadFile
from pypdf import PdfReader
from docx import Document
from pptx import Presentation
from openpyxl import load_workbook
from ebooklib import epub, ITEM_DOCUMENT
from bs4 import BeautifulSoup

SUPPORTED = {".pdf", ".docx", ".pptx", ".xlsx", ".epub", ".txt", ".md"}


def extract_text(filename: str, data: bytes) -> str:
    ext = Path(filename).suffix.lower()
    stream = BytesIO(data)
    if ext == ".pdf":
        # Page markers let "My Notes" answers cite "(Page 3)".
        return "\n".join(f"[Page {i}]\n{page.extract_text() or ''}" for i, page in enumerate(PdfReader(stream).pages, 1))
    if ext == ".docx":
        doc = Document(stream)
        return "\n".join(p.text for p in doc.paragraphs) + "\n" + "\n".join(
            " | ".join(cell.text for cell in row.cells)
            for table in doc.tables
            for row in table.rows
        )
    if ext == ".pptx":
        prs = Presentation(stream)
        return "\n".join(
            f"[Slide {i}]\n" + "\n".join(shape.text for shape in slide.shapes if hasattr(shape, "text_frame"))
            for i, slide in enumerate(prs.slides, 1)
        )
    if ext == ".xlsx":
        wb = load_workbook(stream, data_only=True, read_only=True)
        parts = []
        for ws in wb.worksheets:
            parts.append(f"Sheet: {ws.title}")
            for row in ws.iter_rows(values_only=True):
                vals = [str(v) for v in row if v is not None]
                if vals:
                    parts.append(" | ".join(vals))
        return "\n".join(parts)
    if ext == ".epub":
        book = epub.read_epub(stream)
        parts = []
        for item in book.get_items():
            if item.get_type() == ITEM_DOCUMENT:
                parts.append(BeautifulSoup(item.get_content(), "html.parser").get_text(" ", strip=True))
        return "\n".join(parts)
    if ext in {".txt", ".md"}:
        return data.decode("utf-8", errors="replace")
    raise ValueError(f"Unsupported file type: {ext}")


async def extract_text_from_upload(file: UploadFile) -> str:
    data = await file.read()
    filename = file.filename or "upload.txt"
    return extract_text(filename, data)


def chunks(text: str, size: int = 9000, overlap: int = 700):
    text = text.strip()
    if not text:
        return []
    out, start = [], 0
    while start < len(text):
        end = min(len(text), start + size)
        if end < len(text):
            split = text.rfind("\n", start + size // 2, end)
            if split > start:
                end = split
        out.append(text[start:end])
        if end >= len(text):
            break
        start = max(end - overlap, start + 1)
    return out