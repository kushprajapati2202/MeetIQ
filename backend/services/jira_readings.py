"""Read a Jira attachment into text.

Images and a few video frames go through the local vision model. Documents are
extracted as text. Jira itself is only read with GET. The text is cached so a
file is not read twice.
"""
import json
import re
import subprocess
import tempfile
import threading
import zipfile
from pathlib import Path
from xml.etree import ElementTree as ET

from backend.config import OLLAMA_VISION_MODEL, STORAGE_DIR
from backend.services.audio_service import get_ffmpeg_path
from backend.services.jira_service import (
    JiraError,
    MAX_ATTACHMENT_BYTES,
    attachment_meta,
)

_ID = re.compile(r"\d{1,20}")
from backend.services import llm

READ_DIR = STORAGE_DIR / "jira_reads"
TEXT_LIMIT = 2500
_SHEET_NS = {"m": "http://schemas.openxmlformats.org/spreadsheetml/2006/main"}
_locks: dict[str, threading.Lock] = {}
_locks_guard = threading.Lock()
_read_lock = threading.Lock()

IMAGE_PROMPT = (
    "This image is attached to a Jira case about WolfPAC AI work. "
    "Transcribe the important visible text (titles, labels, numbers, table cells, error messages) "
    "and say what the screen is showing. Be factual, at most 160 words, and start with the content."
)


def cached_reading(attachment_id: str) -> str:
    if not _ID.fullmatch(attachment_id or ""):
        return ""
    path = READ_DIR / f"{attachment_id}.json"
    if not path.is_file():
        return ""
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return ""
    return (data.get("text") or "").strip()


def read_attachment(attachment_id: str, *, refresh: bool = False, describer=None) -> dict:
    """Download one file and return what it says. `describer` replaces the vision model in tests."""
    info = attachment_meta(attachment_id)
    if not refresh:
        cached = cached_reading(attachment_id)
        if cached:
            return {"id": attachment_id, "filename": info["filename"], "kind": "cached", "text": cached}
    lock = _lock_for(attachment_id)
    with lock:
        if not refresh:
            cached = cached_reading(attachment_id)
            if cached:
                return {"id": attachment_id, "filename": info["filename"], "kind": "cached", "text": cached}
        suffix = _suffix(info["filename"], info["mime"])
        remote = info["client"].open_get(f"/rest/api/3/attachment/content/{attachment_id}")
        try:
            blob = _read_limited(remote, MAX_ATTACHMENT_BYTES)
        finally:
            remote.close()
        with tempfile.TemporaryDirectory(prefix="jira-read-") as folder:
            path = Path(folder) / f"file{suffix}"
            path.write_bytes(blob)
            with _read_lock:
                kind, text = _read_file(path, info["mime"], info["filename"], describer)
        text = _clip(text)
        if text:
            _store(attachment_id, info["filename"], kind, text)
        return {"id": attachment_id, "filename": info["filename"], "kind": kind, "text": text}


def _lock_for(attachment_id: str) -> threading.Lock:
    with _locks_guard:
        return _locks.setdefault(attachment_id, threading.Lock())


def _read_limited(remote, limit: int) -> bytes:
    chunks = []
    total = 0
    while True:
        block = remote.read(65536)
        if not block:
            break
        total += len(block)
        if total > limit:
            raise JiraError("This file is over 50 MB. Open the Jira case to download it.", 413)
        chunks.append(block)
    return b"".join(chunks)


def _suffix(filename: str, mime: str) -> str:
    ext = Path(filename or "").suffix.lower()
    if re.fullmatch(r"\.[a-z0-9]{1,8}", ext or ""):
        return ext
    return {
        "image/png": ".png",
        "image/jpeg": ".jpg",
        "image/gif": ".gif",
        "image/webp": ".webp",
        "application/pdf": ".pdf",
        "text/csv": ".csv",
        "text/plain": ".txt",
    }.get(mime, ".bin")


def _read_file(path: Path, mime: str, filename: str, describer) -> tuple[str, str]:
    name = (filename or "").lower()
    mime = (mime or "").lower()
    if mime.startswith("image/") or name.endswith((".png", ".jpg", ".jpeg", ".gif", ".webp", ".bmp")):
        return "image", _read_image(path, describer)
    if mime.startswith("video/") or name.endswith((".webm", ".mp4", ".mov", ".mkv")):
        return "video", _read_video(path, describer)
    if mime == "application/pdf" or name.endswith(".pdf"):
        return "pdf", _read_pdf(path)
    if name.endswith(".docx") or "wordprocessingml" in mime:
        return "docx", _read_docx(path)
    if name.endswith(".xlsx") or "spreadsheetml" in mime:
        return "sheet", _read_xlsx(path)
    if name.endswith((".csv", ".txt", ".md", ".json", ".log")) or mime.startswith("text/"):
        return "text", path.read_text(encoding="utf-8", errors="replace")
    return "unsupported", "This file type is not read here. Open it from the link above."


def _read_image(path: Path, describer) -> str:
    from PIL import Image

    jpg = path.with_suffix(".jpg")
    with Image.open(path) as image:
        image = image.convert("RGB")
        image.thumbnail((1280, 1280))
        image.save(jpg, "JPEG", quality=80)
    return _describe(jpg, describer)


def _read_video(path: Path, describer) -> str:
    notes = []
    with tempfile.TemporaryDirectory(prefix="jira-frames-") as folder:
        for index, second in enumerate((1, 8, 20), start=1):
            frame = Path(folder) / f"f{index}.jpg"
            res = subprocess.run(
                [get_ffmpeg_path(), "-hide_banner", "-nostats", "-ss", str(second), "-i", str(path),
                 "-frames:v", "1", "-vf", "scale='min(1280,iw)':-2", str(frame)],
                stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            )
            if res.returncode != 0 or not frame.is_file() or frame.stat().st_size == 0:
                continue
            notes.append(f"Frame {index}: {_describe(frame, describer)}")
    if not notes:
        return "No frames could be read from this video."
    return "\n".join(notes)


def _describe(path: Path, describer) -> str:
    if describer is not None:
        return (describer(path) or "").strip()
    text = llm.describe_image(path, IMAGE_PROMPT, llm.check_model(OLLAMA_VISION_MODEL))
    return re.sub(r"^\s*(here'?s|here is|this (image|screenshot))[^\n]*:\s*\n+", "", llm.strip_code_fence(text), flags=re.I).strip()


def _read_pdf(path: Path) -> str:
    try:
        from pypdf import PdfReader
    except ImportError:
        return "PDF text extraction is not available on this machine."
    reader = PdfReader(str(path))
    parts = []
    for page in reader.pages[:8]:
        parts.append(page.extract_text() or "")
    text = "\n".join(parts).strip()
    return text or "This PDF has no extractable text. It may be a scan."


def _read_docx(path: Path) -> str:
    from docx import Document

    document = Document(str(path))
    parts = [paragraph.text for paragraph in document.paragraphs if paragraph.text.strip()]
    for table in document.tables:
        for row in table.rows:
            cells = [cell.text.strip() for cell in row.cells if cell.text.strip()]
            if cells:
                parts.append(" | ".join(cells))
    return "\n".join(parts)


def _read_xlsx(path: Path) -> str:
    with zipfile.ZipFile(path) as book:
        shared = _shared_strings(book)
        sheets = [name for name in book.namelist() if name.startswith("xl/worksheets/sheet")][:3]
        parts = []
        for name in sheets:
            rows = _sheet_rows(book.read(name), shared)
            if rows:
                parts.append("\n".join(rows))
    return "\n\n".join(parts)


def _shared_strings(book: zipfile.ZipFile) -> list[str]:
    if "xl/sharedStrings.xml" not in book.namelist():
        return []
    root = ET.fromstring(book.read("xl/sharedStrings.xml"))
    strings = []
    for item in root.findall("m:si", _SHEET_NS):
        strings.append("".join(node.text or "" for node in item.iter(f"{{{_SHEET_NS['m']}}}t")))
    return strings


def _sheet_rows(payload: bytes, shared: list[str]) -> list[str]:
    root = ET.fromstring(payload)
    lines = []
    for row in root.findall(".//m:sheetData/m:row", _SHEET_NS)[:40]:
        cells = []
        for cell in row.findall("m:c", _SHEET_NS):
            kind = cell.get("t")
            value = cell.find("m:v", _SHEET_NS)
            if kind == "s" and value is not None and value.text and value.text.isdigit():
                index = int(value.text)
                cells.append(shared[index] if index < len(shared) else "")
            elif kind == "inlineStr":
                cells.append("".join(node.text or "" for node in cell.iter(f"{{{_SHEET_NS['m']}}}t")))
            elif value is not None and value.text:
                cells.append(value.text)
        if any(cells):
            lines.append(" | ".join(cells))
    return lines


def _store(attachment_id: str, filename: str, kind: str, text: str) -> None:
    if not _ID.fullmatch(attachment_id or ""):
        return
    READ_DIR.mkdir(parents=True, exist_ok=True)
    payload = {"id": attachment_id, "filename": filename, "kind": kind, "text": text}
    (READ_DIR / f"{attachment_id}.json").write_text(json.dumps(payload), encoding="utf-8")


def _clip(text: str) -> str:
    text = (text or "").strip()
    if len(text) <= TEXT_LIMIT:
        return text
    clipped = text[:TEXT_LIMIT].rsplit(" ", 1)[0]
    return (clipped or text[:TEXT_LIMIT]).rstrip() + "…"
