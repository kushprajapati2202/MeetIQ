import os
import shutil
from pathlib import Path
from fastapi import APIRouter, Depends, HTTPException, UploadFile, File, Form, status
from fastapi.responses import FileResponse
from sqlalchemy.orm import Session
from backend.database import get_db
from backend import models
from backend.config import MEETINGS_STORAGE_DIR
from backend.routers.export import _clean_filename
from backend.services.audio_service import extract_audio, convert_to_mp3

router = APIRouter(prefix="/api/meetings/{meeting_id}/recording", tags=["recordings"])

def store_recording(db: Session, meeting: models.Meeting, file_path: Path,
                    file_name: str, duration_seconds: int, channel_layout: str = "") -> None:
    """Register file_path (already inside the meeting folder) as the meeting's
    recording and extract the 16kHz WAV used for playback and Whisper."""
    meeting_dir = file_path.parent
    extension = file_path.suffix.lstrip(".") or "webm"
    file_size = os.path.getsize(file_path)

    # A cached MP3 from an earlier upload would no longer match this recording.
    stale_mp3 = meeting_dir / "recording.mp3"
    if extension.lower() != "mp3" and stale_mp3.exists():
        stale_mp3.unlink()

    # Extract 16kHz WAV audio using FFmpeg
    audio_path = meeting_dir / "audio_extracted.wav"
    extracted_ok = extract_audio(str(file_path), str(audio_path))

    # Save Recording model
    db_rec = db.query(models.Recording).filter(models.Recording.meeting_id == meeting.id).first()
    if not db_rec:
        db_rec = models.Recording(meeting_id=meeting.id)
        db.add(db_rec)
    db_rec.file_name = file_name
    db_rec.file_type = extension
    db_rec.file_size = file_size
    db_rec.file_path = str(file_path)
    db_rec.audio_path = str(audio_path if extracted_ok else file_path)
    db_rec.duration_seconds = duration_seconds
    db_rec.channel_layout = "dual" if channel_layout == "dual" else ""

    meeting.status = "recorded"
    meeting.duration_seconds = duration_seconds


@router.post("")
def upload_recording(
    meeting_id: str,
    file: UploadFile = File(...),
    duration_seconds: int = Form(0),
    channel_layout: str = Form(""),
    db: Session = Depends(get_db)
):
    meeting = db.query(models.Meeting).filter(models.Meeting.id == meeting_id).first()
    if not meeting:
        raise HTTPException(status_code=404, detail="Meeting not found")

    meeting_dir = MEETINGS_STORAGE_DIR / meeting_id
    meeting_dir.mkdir(exist_ok=True, parents=True)

    extension = file.filename.split(".")[-1] if "." in file.filename else "webm"
    file_path = meeting_dir / f"recording.{extension}"

    with open(file_path, "wb") as buffer:
        shutil.copyfileobj(file.file, buffer)

    store_recording(db, meeting, file_path, file.filename, duration_seconds, channel_layout)
    db.commit()

    # A live session that fell back to this full upload leaves a partial
    # live.webm behind; drop it so crash recovery never mistakes it for a
    # recording in need of rescue.
    from backend.services import live_service
    for leftover in (live_service.LIVE_FILE, live_service.HEARTBEAT_FILE, live_service.LAYOUT_FILE,
                     "live_slice.wav"):
        (meeting_dir / leftover).unlink(missing_ok=True)
    live_service.forget(meeting_id)

    return {
        "status": "success",
        "message": "Recording uploaded and saved to archive_meetings successfully",
        "meeting_id": meeting_id,
        "duration_seconds": duration_seconds
    }

@router.get("")
def get_recording_info(meeting_id: str, db: Session = Depends(get_db)):
    rec = db.query(models.Recording).filter(models.Recording.meeting_id == meeting_id).first()
    if not rec:
        raise HTTPException(status_code=404, detail="Recording not found")
    return {
        "id": rec.id,
        "meeting_id": rec.meeting_id,
        "file_name": rec.file_name,
        "file_type": rec.file_type,
        "file_size": rec.file_size,
        "duration_seconds": rec.duration_seconds,
        "created_at": rec.created_at
    }

@router.get("/mp3")
def download_recording_mp3(meeting_id: str, db: Session = Depends(get_db)):
    """Download the recording as MP3, converting on first request for recordings
    that were captured in another format (e.g. browser WEBM)."""
    meeting = db.query(models.Meeting).filter(models.Meeting.id == meeting_id).first()
    rec = db.query(models.Recording).filter(models.Recording.meeting_id == meeting_id).first()
    if not meeting or not rec:
        raise HTTPException(status_code=404, detail="Recording not found")

    source = Path(rec.file_path)
    mp3_path = source if source.suffix.lower() == ".mp3" else source.with_name("recording.mp3")

    if not mp3_path.exists():
        input_path = source if source.exists() else Path(rec.audio_path)
        if not input_path.exists():
            raise HTTPException(status_code=404, detail="Recording file is missing from the archive")
        # A dual-channel recording has you in one ear and the call in the other.
        if not convert_to_mp3(str(input_path), str(mp3_path), mono=rec.channel_layout == "dual"):
            raise HTTPException(status_code=500, detail="MP3 conversion failed")

    return FileResponse(str(mp3_path), media_type="audio/mpeg", filename=f"{_clean_filename(meeting.title)}.mp3")
