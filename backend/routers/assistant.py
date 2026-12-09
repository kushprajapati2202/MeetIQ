"""Per-meeting AI features: chat, action items, chapters/tags, follow-up email and
translation, transcript clean-up, and screen-share frames."""
from pathlib import Path
from typing import List

import time

from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile
from sqlalchemy.orm import Session

from backend import models, schemas
from backend.config import DEFAULT_OLLAMA_MODEL, OLLAMA_VISION_MODEL, RECORDINGS_WATCH_DIR
from backend.database import get_db, SessionLocal
from backend.routers.streaming import ndjson_response, tokens_as_events
from backend.services import (
    assistant_service, cleanup_service, insights_service, search_service, slides_service, llm,
)
from backend.services.llm import LLMError

from backend.services.dates import meeting_ref_date
router = APIRouter(prefix="/api/meetings/{meeting_id}", tags=["assistant"])


def _meeting(db: Session, meeting_id: str) -> models.Meeting:
    meeting = db.get(models.Meeting, meeting_id)
    if not meeting:
        raise HTTPException(status_code=404, detail="Meeting not found")
    return meeting


def _model(name) -> str:
    model = name or DEFAULT_OLLAMA_MODEL
    try:
        return llm.check_model(model)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))


def _mom_markdown(db: Session, meeting_id: str) -> str:
    mom = db.query(models.MOM).filter(models.MOM.meeting_id == meeting_id).first()
    if not mom or not mom.markdown_content.strip():
        raise HTTPException(status_code=400, detail="Generate the minutes first.")
    return mom.markdown_content


def _segments(db: Session, meeting_id: str):
    return [
        {"start_time": s.start_time, "end_time": s.end_time, "text": s.text}
        for s in db.query(models.TranscriptSegment)
                   .filter(models.TranscriptSegment.meeting_id == meeting_id)
                   .order_by(models.TranscriptSegment.segment_index)
    ]


# ---------------------------------------------------------------------------
# Chat with the meeting
# ---------------------------------------------------------------------------
@router.post("/chat")
def chat(meeting_id: str, req: schemas.ChatRequest, db: Session = Depends(get_db)):
    _meeting(db, meeting_id)
    model = _model(req.model_name)
    if not db.query(models.TranscriptSegment).filter(models.TranscriptSegment.meeting_id == meeting_id).first():
        raise HTTPException(status_code=400, detail="This meeting has no transcript yet.")
    messages = [m.model_dump() for m in req.messages]

    def events():
        session = SessionLocal()
        try:
            yield from tokens_as_events(assistant_service.chat_with_meeting(session, meeting_id, messages, model))
        finally:
            session.close()
        yield {"type": "done"}

    return ndjson_response(events())


# ---------------------------------------------------------------------------
# Action items
# ---------------------------------------------------------------------------
@router.get("/action-items", response_model=List[schemas.ActionItemResponse])
def list_action_items(meeting_id: str, db: Session = Depends(get_db)):
    return db.query(models.ActionItem).filter(models.ActionItem.meeting_id == meeting_id)\
             .order_by(models.ActionItem.position).all()


@router.post("/action-items", response_model=schemas.ActionItemResponse)
def add_action_item(meeting_id: str, req: schemas.ActionItemCreate, db: Session = Depends(get_db)):
    meeting = _meeting(db, meeting_id)
    if not req.description.strip():
        raise HTTPException(status_code=400, detail="Description is required")
    count = db.query(models.ActionItem).filter(models.ActionItem.meeting_id == meeting_id).count()
    item = models.ActionItem(
        meeting_id=meeting_id, position=count, description=req.description.strip(),
        owner=(req.owner or "").strip(), due_date=(req.due_date or "").strip(),
        priority=req.priority if req.priority in insights_service.PRIORITIES else "Medium",
        source="manual",
    )
    insights_service.set_due(item, meeting_ref_date(meeting.meeting_date, meeting.created_at))
    db.add(item)
    db.commit()
    db.refresh(item)
    return item


@router.post("/action-items/extract", response_model=List[schemas.ActionItemResponse])
def extract_action_items(meeting_id: str, req: schemas.AnalyzeRequest = None, db: Session = Depends(get_db)):
    """Re-read the action items from the minutes with the model (not just the table)."""
    markdown = _mom_markdown(db, meeting_id)
    model = _model(req.model_name if req else None)
    try:
        return insights_service.sync_action_items(db, meeting_id, markdown, model, force_llm=True) or []
    except LLMError as e:
        raise HTTPException(status_code=503, detail=str(e))


# ---------------------------------------------------------------------------
# Chapters, tags, suggested title
# ---------------------------------------------------------------------------
@router.get("/insights")
def get_insights(meeting_id: str, db: Session = Depends(get_db)):
    return insights_service.insight_dict(db.get(models.MeetingInsight, meeting_id))


@router.post("/insights")
def regenerate_insights(meeting_id: str, req: schemas.AnalyzeRequest = None, db: Session = Depends(get_db)):
    _meeting(db, meeting_id)
    model = _model(req.model_name if req else None)
    mom = db.query(models.MOM).filter(models.MOM.meeting_id == meeting_id).first()
    segments = _segments(db, meeting_id)
    if not segments:
        raise HTTPException(status_code=400, detail="This meeting has no transcript yet.")
    try:
        insight = insights_service.generate_insights(
            db, meeting_id, mom.markdown_content if mom else "", segments, model)
    except LLMError as e:
        raise HTTPException(status_code=503, detail=str(e))
    return insights_service.insight_dict(insight)


# ---------------------------------------------------------------------------
# Follow-up email / translation of the minutes
# ---------------------------------------------------------------------------
@router.post("/mom/compose")
def compose(meeting_id: str, req: schemas.ComposeRequest, db: Session = Depends(get_db)):
    meeting = _meeting(db, meeting_id)
    markdown = _mom_markdown(db, meeting_id)
    model = _model(req.model_name)
    try:
        tokens = assistant_service.compose_from_minutes(
            meeting, markdown, req.kind, model, req.language or "", req.recipients or "")
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))

    def events():
        yield from tokens_as_events(tokens)
        yield {"type": "done"}

    return ndjson_response(events())


# ---------------------------------------------------------------------------
# Transcript clean-up
# ---------------------------------------------------------------------------
@router.post("/transcript/cleanup")
def cleanup(meeting_id: str, req: schemas.AnalyzeRequest = None, db: Session = Depends(get_db)):
    _meeting(db, meeting_id)
    model = _model(req.model_name if req else None)

    def events():
        session = SessionLocal()
        try:
            yield from cleanup_service.cleanup_transcript(session, meeting_id, model)
        finally:
            session.close()
        search_service.index_meeting_in_background(meeting_id)

    return ndjson_response(events())


@router.post("/transcript/cleanup/revert")
def revert_cleanup(meeting_id: str, db: Session = Depends(get_db)):
    reverted = cleanup_service.revert_cleanup(db, meeting_id)
    if reverted:
        search_service.index_meeting_in_background(meeting_id)
    return {"reverted": reverted}


# ---------------------------------------------------------------------------
# Screen-share frames
# ---------------------------------------------------------------------------
@router.get("/slides")
def list_slides(meeting_id: str, db: Session = Depends(get_db)):
    frames = db.query(models.SlideFrame).filter(models.SlideFrame.meeting_id == meeting_id)\
               .order_by(models.SlideFrame.time_seconds).all()
    return {
        "frames": [{
            "id": f.id,
            "time_seconds": f.time_seconds,
            "label": llm.fmt_time(f.time_seconds),
            "image_url": f"/archive_meetings/{meeting_id}/{slides_service.FRAMES_DIR}/{f.image_name}",
            "description": f.description,
            "status": f.status,
        } for f in frames],
        "job": slides_service.job_status(meeting_id),
        "vision_model": OLLAMA_VISION_MODEL,
        "vision_installed": llm.is_installed(OLLAMA_VISION_MODEL),
    }


@router.post("/slides/extract")
def extract_slides(meeting_id: str, db: Session = Depends(get_db)):
    """Take frames from the original video, if it is still in the watched folder."""
    _meeting(db, meeting_id)
    rec = db.query(models.Recording).filter(models.Recording.meeting_id == meeting_id).first()
    candidates = []
    if rec:
        candidates.append(RECORDINGS_WATCH_DIR / Path(rec.file_name).name)
        candidates.append(Path(rec.file_path))
    for path in candidates:
        if path.is_file() and slides_service.has_video(str(path)):
            slides_service.schedule_extraction(meeting_id, str(path))
            return {"status": "started", "source": path.name}
    raise HTTPException(
        status_code=400,
        detail="No video found for this meeting. Screen frames are only available for video "
               f"recordings that are still in {RECORDINGS_WATCH_DIR}, or for videos imported from now on."
    )


@router.post("/slides/analyze")
def analyze_slides(meeting_id: str, req: schemas.SlidesAnalyzeRequest = None, db: Session = Depends(get_db)):
    _meeting(db, meeting_id)
    model = _model((req.model_name if req else None) or OLLAMA_VISION_MODEL)
    if not db.query(models.SlideFrame).filter(models.SlideFrame.meeting_id == meeting_id).first():
        raise HTTPException(status_code=400, detail="No screen frames to analyse.")
    if not llm.is_installed(model):
        raise HTTPException(status_code=400, detail=f"Vision model '{model}' is not installed. Run: ollama pull {model}")
    slides_service.schedule_analysis(meeting_id, model)
    return {"status": "started", "model": model}


# Live recordings: the recorder uploads a frame whenever the shared screen changes.
MAX_LIVE_FRAMES = 200
MAX_FRAME_BYTES = 3 * 1024 * 1024


@router.post("/slides/frame")
def upload_frame(meeting_id: str, time_seconds: float = Form(...), file: UploadFile = File(...),
                 db: Session = Depends(get_db)):
    _meeting(db, meeting_id)
    if db.query(models.SlideFrame).filter(models.SlideFrame.meeting_id == meeting_id).count() >= MAX_LIVE_FRAMES:
        return {"status": "skipped", "reason": "frame limit reached"}
    data = file.file.read(MAX_FRAME_BYTES + 1)
    if len(data) > MAX_FRAME_BYTES or not data.startswith(b"\xff\xd8"):
        raise HTTPException(status_code=400, detail="Frames must be JPEG images under 3 MB")
    out_dir = slides_service.frames_dir(meeting_id)
    out_dir.mkdir(parents=True, exist_ok=True)
    name = f"live_{int(time_seconds * 1000):09d}_{int(time.time() * 1000) % 100000:05d}.jpg"
    (out_dir / name).write_bytes(data)
    frame = models.SlideFrame(meeting_id=meeting_id, time_seconds=round(max(0.0, time_seconds), 2),
                              image_name=name, status="pending")
    db.add(frame)
    db.commit()
    return {"status": "stored", "id": frame.id}


# ---------------------------------------------------------------------------
# Marked moments
# ---------------------------------------------------------------------------
@router.get("/notes", response_model=List[schemas.NoteResponse])
def list_notes(meeting_id: str, db: Session = Depends(get_db)):
    return db.query(models.MeetingNote).filter(models.MeetingNote.meeting_id == meeting_id)\
             .order_by(models.MeetingNote.time_seconds).all()


@router.post("/notes", response_model=schemas.NoteResponse)
def add_note(meeting_id: str, req: schemas.NoteCreate, db: Session = Depends(get_db)):
    _meeting(db, meeting_id)
    note = models.MeetingNote(meeting_id=meeting_id, time_seconds=round(max(0.0, req.time_seconds), 2),
                              text=(req.text or "").strip()[:1000])
    db.add(note)
    db.commit()
    db.refresh(note)
    return note


@router.patch("/notes/{note_id}", response_model=schemas.NoteResponse)
def update_note(meeting_id: str, note_id: str, req: schemas.NoteCreate, db: Session = Depends(get_db)):
    note = db.get(models.MeetingNote, note_id)
    if not note or note.meeting_id != meeting_id:
        raise HTTPException(status_code=404, detail="Note not found")
    note.text = (req.text or "").strip()[:1000]
    db.commit()
    db.refresh(note)
    return note


@router.delete("/notes/{note_id}", status_code=204)
def delete_note(meeting_id: str, note_id: str, db: Session = Depends(get_db)):
    note = db.get(models.MeetingNote, note_id)
    if not note or note.meeting_id != meeting_id:
        raise HTTPException(status_code=404, detail="Note not found")
    db.delete(note)
    db.commit()
    return None
