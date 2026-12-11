"""Voice library: named people, the speakers found in each meeting, and naming them."""
import os
import subprocess
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import Response
from pydantic import BaseModel
from sqlalchemy import func
from sqlalchemy.orm import Session

from backend import models
from backend.config import VOICE_MODEL_PATH, VOICE_MODEL_URL, VOICE_SEGMENTATION_PATH, VOICE_SEGMENTATION_URL
from backend.database import get_db
from backend.services import people_service, voice_service
from backend.services.audio_service import get_ffmpeg_path
from backend.services.llm import fmt_time

router = APIRouter(prefix="/api/voices", tags=["voices"])


class AssignRequest(BaseModel):
    name: Optional[str] = None
    person_id: Optional[str] = None


class RenameRequest(BaseModel):
    name: str


def _speaker_dict(s: models.MeetingSpeaker, meeting: models.Meeting) -> dict:
    return {
        "id": s.id,
        "meeting_id": s.meeting_id,
        "meeting_title": meeting.title if meeting else "",
        "meeting_date": meeting.meeting_date if meeting else "",
        "label": f"Speaker {s.label_index}",
        "person_id": s.person_id,
        "person_name": s.person.name if s.person else None,
        "confirmed": bool(s.confirmed),
        "match_score": s.match_score,
        "suggested_person_id": s.suggested_person_id,
        "suggested_name": s.suggested_person.name if s.suggested_person else None,
        "suggested_score": s.suggested_score,
        "seconds": s.seconds,
        "line_count": s.line_count,
        "sample_start": s.sample_start,
        "sample_label": fmt_time(s.sample_start),
        "channel": s.channel,
    }


@router.get("/status")
def status(db: Session = Depends(get_db)):
    with_transcript = {m for (m,) in db.query(models.TranscriptSegment.meeting_id).distinct()}
    identified = {m for (m,) in db.query(models.MeetingSpeaker.meeting_id).distinct()}
    return {
        "model_installed": voice_service.available(),
        "missing": [{"path": str(path), "url": url} for path, url in (
            (VOICE_MODEL_PATH, VOICE_MODEL_URL), (VOICE_SEGMENTATION_PATH, VOICE_SEGMENTATION_URL),
        ) if not path.is_file()],
        "meetings_with_transcript": len(with_transcript),
        "meetings_identified": len(with_transcript & identified),
        "meetings_pending": sorted(with_transcript - identified),
    }


@router.get("/people")
def list_people(db: Session = Depends(get_db)):
    stats = {pid: (n, secs) for pid, n, secs in db.query(
        models.VoiceSample.person_id, func.count(models.VoiceSample.id), func.sum(models.VoiceSample.seconds)
    ).group_by(models.VoiceSample.person_id)}
    meetings = {pid: n for pid, n in db.query(
        models.MeetingSpeaker.person_id, func.count(func.distinct(models.MeetingSpeaker.meeting_id))
    ).filter(models.MeetingSpeaker.person_id.isnot(None)).group_by(models.MeetingSpeaker.person_id)}
    out = []
    for p in db.query(models.Person).order_by(models.Person.name).all():
        n, secs = stats.get(p.id, (0, 0.0))
        # A clip to play: their longest confirmed speaker.
        sample = db.query(models.MeetingSpeaker).filter(models.MeetingSpeaker.person_id == p.id)\
                   .order_by(models.MeetingSpeaker.confirmed.desc(), models.MeetingSpeaker.seconds.desc()).first()
        out.append({
            "id": p.id, "name": p.name, "samples": n, "seconds": round(secs or 0.0, 1),
            "meetings": meetings.get(p.id, 0), "sample_speaker_id": sample.id if sample else None,
        })
    return out


@router.patch("/people/{person_id}")
def rename_person(person_id: str, req: RenameRequest, db: Session = Depends(get_db)):
    person = db.get(models.Person, person_id)
    if not person:
        raise HTTPException(status_code=404, detail="Person not found")
    name = " ".join(req.name.split())[:80]
    if not name:
        raise HTTPException(status_code=400, detail="Name cannot be empty")
    clash = db.query(models.Person).filter(models.Person.name.ilike(name), models.Person.id != person_id).first()
    if clash:
        raise HTTPException(status_code=409, detail=f"“{clash.name}” already exists")
    person.name = name
    db.commit()
    return {"id": person.id, "name": person.name}


@router.delete("/people/{person_id}", status_code=204)
def delete_person(person_id: str, db: Session = Depends(get_db)):
    """Delete the person and all their voiceprints; their lines become 'Speaker N' again."""
    person = db.get(models.Person, person_id)
    if not person:
        raise HTTPException(status_code=404, detail="Person not found")
    voice_service.delete_person(db, person)
    db.commit()
    return None


@router.get("/speakers")
def list_speakers(meeting_id: Optional[str] = None, unnamed: bool = False, db: Session = Depends(get_db)):
    q = db.query(models.MeetingSpeaker, models.Meeting)\
          .join(models.Meeting, models.Meeting.id == models.MeetingSpeaker.meeting_id)\
          .filter(models.Meeting.deleted_at.is_(None))
    if meeting_id:
        q = q.filter(models.MeetingSpeaker.meeting_id == meeting_id)
    if unnamed:
        q = q.filter(models.MeetingSpeaker.person_id.is_(None))
    rows = q.order_by(models.Meeting.created_at.desc(), models.MeetingSpeaker.label_index).all()
    return [_speaker_dict(s, m) for s, m in rows]


@router.post("/speakers/{speaker_id}/assign")
def assign_speaker(speaker_id: str, req: AssignRequest, db: Session = Depends(get_db)):
    speaker = db.get(models.MeetingSpeaker, speaker_id)
    if not speaker:
        raise HTTPException(status_code=404, detail="Speaker not found")
    if req.person_id:
        person = db.get(models.Person, req.person_id)
        if not person:
            raise HTTPException(status_code=404, detail="Person not found")
    else:
        try:
            person = voice_service.get_or_create_person(db, req.name or "")
        except ValueError as e:
            raise HTTPException(status_code=400, detail=str(e))
    before = {s.id for s in db.query(models.MeetingSpeaker).filter(models.MeetingSpeaker.person_id.isnot(None))}
    voice_service.assign(db, speaker, person)
    db.commit()
    newly = db.query(models.MeetingSpeaker, models.Meeting)\
              .join(models.Meeting, models.Meeting.id == models.MeetingSpeaker.meeting_id)\
              .filter(models.MeetingSpeaker.person_id.isnot(None), models.MeetingSpeaker.id != speaker.id,
                      models.Meeting.deleted_at.is_(None)).all()
    recognised = [_speaker_dict(s, m) for s, m in newly if s.id not in before]
    # The named person took part in those meetings: list them as participants.
    for meeting_id in {speaker.meeting_id, *(r["meeting_id"] for r in recognised)}:
        people_service.sync_participants(db, meeting_id)
    db.commit()
    return {"speaker": _speaker_dict(speaker, db.get(models.Meeting, speaker.meeting_id)),
            "recognised_elsewhere": recognised}


@router.post("/speakers/{speaker_id}/unassign")
def unassign_speaker(speaker_id: str, db: Session = Depends(get_db)):
    speaker = db.get(models.MeetingSpeaker, speaker_id)
    if not speaker:
        raise HTTPException(status_code=404, detail="Speaker not found")
    voice_service.unassign(db, speaker)
    db.commit()
    return _speaker_dict(speaker, db.get(models.Meeting, speaker.meeting_id))


@router.get("/speakers/{speaker_id}/clip")
def speaker_clip(speaker_id: str, db: Session = Depends(get_db)):
    """A few seconds of this voice as WAV, from the channel it was heard on."""
    speaker = db.get(models.MeetingSpeaker, speaker_id)
    rec = speaker and db.query(models.Recording).filter(models.Recording.meeting_id == speaker.meeting_id).first()
    if not speaker or not rec:
        raise HTTPException(status_code=404, detail="Clip not available")
    use_original = rec.channel_layout == "dual" and speaker.channel in ("left", "right")
    # The cleaned WAV may have been removed to save space (audio_cache).
    has_wav = rec.audio_path and os.path.isfile(rec.audio_path)
    source = rec.file_path if use_original or not has_wav else rec.audio_path
    pan = ["-af", "pan=mono|c0=c0" if speaker.channel == "left" else "pan=mono|c0=c1"] if use_original else []
    duration = max(1.0, min(12.0, speaker.sample_end - speaker.sample_start))
    res = subprocess.run(
        [get_ffmpeg_path(), "-v", "error", "-ss", f"{speaker.sample_start:.2f}", "-t", f"{duration:.2f}",
         "-i", source, *pan, "-ac", "1", "-ar", "16000", "-f", "wav", "-"],
        stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    if res.returncode != 0 or not res.stdout:
        raise HTTPException(status_code=500, detail="Could not cut the clip")
    return Response(res.stdout, media_type="audio/wav", headers={"Cache-Control": "max-age=300"})


@router.post("/meetings/{meeting_id}/identify")
def identify_meeting(meeting_id: str, db: Session = Depends(get_db)):
    if not voice_service.available():
        raise HTTPException(status_code=400, detail="Voice models missing, see the Voices page.")
    if not db.query(models.TranscriptSegment).filter(models.TranscriptSegment.meeting_id == meeting_id).first():
        raise HTTPException(status_code=400, detail="This meeting has no transcript yet.")
    voice_service.identify_in_background(meeting_id)
    return {"status": "started"}


@router.post("/identify-all")
def identify_all(db: Session = Depends(get_db)):
    """Queue every transcribed meeting that hasn't been through voice recognition."""
    pending = status(db)["meetings_pending"]
    for meeting_id in pending:
        voice_service.identify_in_background(meeting_id)
    return {"started": len(pending)}


@router.get("/meetings/{meeting_id}/status")
def meeting_status(meeting_id: str):
    return voice_service.job_status(meeting_id) or {"stage": "idle"}
