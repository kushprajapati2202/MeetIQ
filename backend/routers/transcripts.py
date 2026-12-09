import os
import json
import queue
import threading
from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.orm import Session
from pathlib import Path
from typing import List, Optional
from backend.database import get_db, SessionLocal
from backend import models, schemas
from backend.config import FULL_MODE
from backend.services.audio_service import extract_audio
from backend.services.stt_service import transcribe_audio
from backend.services import job_service, search_service, speaker_service, voice_service

router = APIRouter(prefix="/api/meetings/{meeting_id}/transcript", tags=["transcripts"])

@router.get("", response_model=List[schemas.TranscriptSegmentResponse])
def get_transcript(meeting_id: str, db: Session = Depends(get_db)):
    segments = db.query(models.TranscriptSegment)\
                 .filter(models.TranscriptSegment.meeting_id == meeting_id)\
                 .order_by(models.TranscriptSegment.segment_index.asc())\
                 .all()
    
    names = voice_service.speaker_names(db, meeting_id)
    results = []
    for s in segments:
        words_data = []
        if s.words_json:
            try:
                words_data = json.loads(s.words_json)
            except Exception:
                words_data = []

        results.append({
            "id": s.id,
            "segment_index": s.segment_index,
            "start_time": s.start_time,
            "end_time": s.end_time,
            "text": s.text,
            "confidence": s.confidence,
            "words": words_data,
            "cleaned": s.original_text is not None,
            "speaker": s.speaker,
            "voice_speaker_id": s.voice_speaker_id,
            "speaker_name": names.get(s.voice_speaker_id)
        })
    return results

def _transcribe_job_events(meeting_id: str, then_minutes: Optional[schemas.TranscribeRequest] = None):
    """Transcribe the meeting's recording in a background job. The old transcript
    stays in place until the new one is complete, so a failure loses nothing."""
    db = SessionLocal()
    try:
        meeting = db.get(models.Meeting, meeting_id)
        rec = db.query(models.Recording).filter(models.Recording.meeting_id == meeting_id).first()
        if not meeting or not rec:
            raise ValueError("Recording audio file not found for this meeting")

        # Re-extract from the original recording so the current noise-cancellation
        # settings apply, including to meetings recorded before they were enabled.
        yield {"type": "progress", "stage": "Preparing the audio"}
        if rec.file_path and os.path.exists(rec.file_path) and rec.file_path != rec.audio_path:
            wav_path = str(Path(rec.file_path).with_name("audio_extracted.wav"))
            if extract_audio(rec.file_path, wav_path):
                rec.audio_path = wav_path
                db.commit()

        if not rec.audio_path or not os.path.exists(rec.audio_path):
            raise ValueError("Recording audio file not found for this meeting")

        target_stt_file = rec.audio_path if os.path.exists(rec.audio_path) else rec.file_path
        names = ", ".join(n for n in [meeting.host_name, meeting.participants] if n)
        title = meeting.title
        db.close()  # don't hold a connection for the minutes Whisper takes

        # Whisper runs in this thread; progress arrives from its callback.
        progress: "queue.Queue" = queue.Queue()
        result: dict = {}

        def run():
            try:
                result["segments"] = transcribe_audio(
                    target_stt_file, title, names=names,
                    on_progress=lambda done, total: progress.put((done, total)))
            except Exception as e:  # reported below
                result["error"] = e
            finally:
                progress.put(None)

        threading.Thread(target=run, daemon=True, name=f"stt-{meeting_id[:8]}").start()
        yield {"type": "progress", "stage": "Transcribing with Whisper"}
        while True:
            item = progress.get()
            if item is None:
                break
            done, total = item
            yield {"type": "progress", "stage": f"Transcribed part {done} of {total}", "step": done, "total": total}
        if "error" in result:
            raise result["error"]
        segments_data = result.get("segments") or []

        yield {"type": "progress", "stage": "Saving the transcript"}
        db = SessionLocal()
        meeting = db.get(models.Meeting, meeting_id)
        if not meeting:
            raise ValueError("The meeting was deleted while it was being transcribed")
        # Swap old for new in one transaction.
        db.query(models.TranscriptSegment).filter(models.TranscriptSegment.meeting_id == meeting_id).delete()
        for seg in segments_data:
            db.add(models.TranscriptSegment(
                meeting_id=meeting_id,
                segment_index=seg["segment_index"],
                start_time=seg["start_time"],
                end_time=seg["end_time"],
                text=seg["text"],
                confidence=seg.get("confidence", 0.95),
                words_json=json.dumps(seg.get("words", []))
            ))
        meeting.status = "transcribed"
        db.commit()
        speaker_service.label_speakers(db, meeting_id)
        voice_service.identify_in_background(meeting_id)
        search_service.index_meeting_in_background(meeting_id)
        yield {"type": "transcribed", "segment_count": len(segments_data)}
        if then_minutes and then_minutes.minutes and FULL_MODE:
            # Chained here, not by the page, so it also happens if the page was closed.
            from backend.routers.analysis import start_mom_job
            try:
                job_id = start_mom_job(db, meeting_id, then_minutes.model_name, then_minutes.template)
                yield {"type": "next_job", "job_id": job_id, "kind": "mom"}
            except HTTPException as e:
                yield {"type": "warning", "detail": f"Minutes not started: {e.detail}"}
        yield {"type": "done"}
    finally:
        db.close()


@router.post("/generate")
def generate_or_regenerate_transcript(meeting_id: str, req: Optional[schemas.TranscribeRequest] = None,
                                      db: Session = Depends(get_db)):
    """Starts transcription in the background and returns its job id at once.
    Follow it with GET /api/jobs/{job_id}/events. With minutes=true the minutes
    are written right after, as a second job (announced by a next_job event)."""
    meeting = db.query(models.Meeting).filter(models.Meeting.id == meeting_id,
                                              models.Meeting.deleted_at.is_(None)).first()
    if not meeting:
        raise HTTPException(status_code=404, detail="Meeting not found")
    rec = db.query(models.Recording).filter(models.Recording.meeting_id == meeting_id).first()
    if not rec or not any(p and os.path.exists(p) for p in (rec.file_path, rec.audio_path)):
        raise HTTPException(status_code=400, detail="Recording audio file not found for this meeting")
    job_id = job_service.start(meeting_id, "transcribe", lambda: _transcribe_job_events(meeting_id, req),
                               params=req.model_dump() if req else {})
    return {"status": "started", "job_id": job_id}
