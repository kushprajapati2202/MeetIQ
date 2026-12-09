from fastapi import APIRouter, Depends, HTTPException, UploadFile, File, Form
from pydantic import BaseModel
from sqlalchemy.orm import Session
from backend.database import get_db
from backend import models
from backend.routers.transcripts import get_transcript
from backend.services import live_service

router = APIRouter(prefix="/api/meetings/{meeting_id}/live", tags=["live"])


class LiveFinishRequest(BaseModel):
    duration_seconds: int = 0
    total_bytes: int
    channel_layout: str = ""


def _get_meeting(meeting_id: str, db: Session) -> models.Meeting:
    meeting = db.query(models.Meeting).filter(models.Meeting.id == meeting_id).first()
    if not meeting:
        raise HTTPException(status_code=404, detail="Meeting not found")
    return meeting


@router.post("/chunk")
def upload_live_chunk(
    meeting_id: str,
    offset: int = Form(...),
    file: UploadFile = File(...),
    channel_layout: str = Form(""),
    db: Session = Depends(get_db)
):
    """Append the next piece of an in-progress recording and queue transcription."""
    meeting = _get_meeting(meeting_id, db)
    try:
        size = live_service.append_chunk(meeting_id, offset, file.file.read())
    except ValueError as e:
        raise HTTPException(status_code=409, detail=str(e))
    if offset == 0:
        live_service.save_layout(meeting_id, channel_layout)
    live_service.touch_heartbeat(meeting_id)

    if meeting.status == "created":
        meeting.status = "recording"
        db.commit()

    live_service.schedule_pass(meeting_id)
    return {"received_bytes": size}


@router.post("/heartbeat")
def heartbeat(meeting_id: str):
    """The recorder is still open (also sent while paused, when no audio is uploaded)."""
    if live_service.live_path(meeting_id).exists():
        live_service.touch_heartbeat(meeting_id)
    return {"ok": True}


@router.get("")
def get_live_transcript(meeting_id: str, after: int = 0, db: Session = Depends(get_db)):
    """Segments transcribed so far with segment_index > after, plus progress."""
    segments = [s for s in get_transcript(meeting_id, db) if s["segment_index"] > after]
    return {"segments": segments, **live_service.status(meeting_id)}


@router.post("/finish")
def finish_live_recording(meeting_id: str, req: LiveFinishRequest, db: Session = Depends(get_db)):
    """Transcribe the last unprocessed seconds and keep live.webm as the meeting's
    recording. Answers 409 if the server is missing part of the recording, in which
    case the browser uploads the full file instead."""
    meeting = _get_meeting(meeting_id, db)
    src = live_service.live_path(meeting_id)
    received = src.stat().st_size if src.exists() else 0
    if received != req.total_bytes:
        raise HTTPException(
            status_code=409,
            detail=f"Live upload incomplete ({received} of {req.total_bytes} bytes)"
        )

    segment_count = live_service.finalize(db, meeting, req.duration_seconds, req.channel_layout)
    # audio_seconds lets the recorder confirm the whole recording was saved;
    # gaps are long stretches the live transcript may have missed.
    return {"status": "success", "segment_count": segment_count,
            **live_service.coverage(db, meeting_id)}
