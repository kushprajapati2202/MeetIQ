import os
import shutil
import tempfile
import time
from datetime import date, datetime
from pathlib import Path
from fastapi import APIRouter, Depends, HTTPException, UploadFile, File, Form, status
from sqlalchemy.orm import Session
from backend.database import get_db
from backend import models, schemas
from backend.config import MEETINGS_STORAGE_DIR, RECORDINGS_WATCH_DIR, FULL_MODE
from backend.services.audio_service import extract_audio, convert_to_mp3, probe_media
from backend.services import slides_service

router = APIRouter(prefix="/api/meetings", tags=["imports"])

# Containers FFmpeg can pull an audio track out of. Video files (MP4 etc.) are
# converted to MP3 so the archive keeps a small, playable copy of the audio.
ALLOWED_EXTENSIONS = {
    "mp4", "m4v", "mov", "mkv", "webm", "avi", "wmv", "flv", "mpeg", "mpg", "3gp",
    "mp3", "m4a", "aac", "wav", "ogg", "oga", "opus", "flac", "wma",
}

# A file modified this recently is most likely still being written by OBS.
IN_PROGRESS_SECONDS = 10


def _extension_of(name: str) -> str:
    return Path(name).suffix.lower().lstrip(".")


def _import_media_file(
    db: Session,
    source_path: Path,
    original_name: str,
    title: str,
    meeting_date: str,
    move_source: bool
) -> models.Meeting:
    """Convert source_path to MP3, extract the 16kHz WAV used by Whisper, and
    create a meeting ready for transcription. With move_source=False the source
    file is left untouched (e.g. an OBS recording in the watched folder)."""
    meeting = models.Meeting(
        title=title.strip() or Path(original_name).stem,
        meeting_date=meeting_date or date.today().isoformat(),
        description=f"Imported from {original_name}",
        status="created"
    )
    db.add(meeting)
    db.flush()  # assigns meeting.id

    meeting_dir = MEETINGS_STORAGE_DIR / meeting.id
    meeting_dir.mkdir(exist_ok=True, parents=True)
    mp3_path = meeting_dir / "recording.mp3"
    audio_path = meeting_dir / "audio_extracted.wav"

    try:
        duration_seconds, has_audio = probe_media(str(source_path))
        if not has_audio:
            raise HTTPException(status_code=422, detail="This file has no audio track to transcribe")

        if not extract_audio(str(source_path), str(audio_path)):
            raise HTTPException(status_code=422, detail="Could not extract audio from this file")

        if source_path.suffix.lower() == ".mp3":
            (shutil.move if move_source else shutil.copyfile)(str(source_path), str(mp3_path))
        elif not convert_to_mp3(str(source_path), str(mp3_path)):
            raise HTTPException(status_code=422, detail="MP3 conversion failed for this file")

        db.add(models.Recording(
            meeting_id=meeting.id,
            file_name=original_name,
            file_type="mp3",
            file_size=os.path.getsize(mp3_path),
            file_path=str(mp3_path),
            audio_path=str(audio_path),
            duration_seconds=duration_seconds
        ))
        meeting.status = "recorded"
        meeting.duration_seconds = duration_seconds
        db.commit()
    except Exception:
        db.rollback()
        shutil.rmtree(meeting_dir, ignore_errors=True)
        raise

    # Video recordings: capture slides/screen-share frames for the vision model.
    # An uploaded temp file is moved aside first, since the caller deletes it.
    if FULL_MODE and source_path.exists() and slides_service.has_video(str(source_path)):
        if move_source:
            kept = meeting_dir / f"source_video{source_path.suffix.lower()}"
            shutil.move(str(source_path), str(kept))
            slides_service.schedule_extraction(meeting.id, str(kept), delete_after=True)
        else:
            slides_service.schedule_extraction(meeting.id, str(source_path))

    db.refresh(meeting)
    return meeting


@router.post("/import", response_model=schemas.MeetingResponse, status_code=status.HTTP_201_CREATED)
def import_media(
    file: UploadFile = File(...),
    title: str = Form(""),
    meeting_date: str = Form(""),
    db: Session = Depends(get_db)
):
    """Import an uploaded recording (e.g. MP4). Only the converted audio is kept."""
    original_name = file.filename or "recording"
    extension = _extension_of(original_name)
    if extension not in ALLOWED_EXTENSIONS:
        raise HTTPException(
            status_code=400,
            detail=f"Unsupported file type '.{extension or '?'}'. Supported: {', '.join(sorted(ALLOWED_EXTENSIONS))}"
        )

    fd, tmp_name = tempfile.mkstemp(suffix=f".{extension}", dir=MEETINGS_STORAGE_DIR)
    tmp_path = Path(tmp_name)
    try:
        with os.fdopen(fd, "wb") as buffer:
            shutil.copyfileobj(file.file, buffer)
        return _import_media_file(db, tmp_path, original_name, title, meeting_date, move_source=True)
    finally:
        tmp_path.unlink(missing_ok=True)


@router.get("/import/folder")
def list_folder_recordings(db: Session = Depends(get_db)):
    """List media files in the watched recordings folder (where OBS saves)."""
    folder = RECORDINGS_WATCH_DIR
    if not folder.is_dir():
        return {"folder": str(folder), "exists": False, "files": []}

    entries = [
        p for p in folder.iterdir()
        if p.is_file() and not p.name.startswith(".") and _extension_of(p.name) in ALLOWED_EXTENSIONS
    ]

    imported = {}
    if entries:
        rows = db.query(models.Recording.file_name, models.Recording.meeting_id)\
                 .filter(models.Recording.file_name.in_([p.name for p in entries]))\
                 .all()
        imported = {name: meeting_id for name, meeting_id in rows}

    now = time.time()
    files = []
    for p in entries:
        stat = p.stat()
        files.append({
            "name": p.name,
            "size": stat.st_size,
            "modified": datetime.fromtimestamp(stat.st_mtime).isoformat(),
            "in_progress": now - stat.st_mtime < IN_PROGRESS_SECONDS,
            "meeting_id": imported.get(p.name)
        })
    files.sort(key=lambda f: f["modified"], reverse=True)

    return {"folder": str(folder), "exists": True, "files": files}


@router.post("/import/folder", response_model=schemas.MeetingResponse, status_code=status.HTTP_201_CREATED)
def import_from_folder(req: schemas.FolderImportRequest, db: Session = Depends(get_db)):
    """Import a file from the watched folder in place, without uploading it."""
    name = req.file_name
    if not name or Path(name).name != name or _extension_of(name) not in ALLOWED_EXTENSIONS:
        raise HTTPException(status_code=400, detail="Invalid file name")

    source_path = RECORDINGS_WATCH_DIR / name
    if not source_path.is_file():
        raise HTTPException(status_code=404, detail=f"'{name}' was not found in {RECORDINGS_WATCH_DIR}")

    return _import_media_file(
        db, source_path, name, req.title or "", req.meeting_date or "", move_source=False
    )
