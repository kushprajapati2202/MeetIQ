import json
import shutil
import threading
import time
from datetime import datetime, timedelta
from typing import List, Optional

from fastapi import APIRouter, Depends, HTTPException, Response, status
from sqlalchemy.orm import Session, joinedload

from backend.database import get_db, SessionLocal
from backend import models, schemas
from backend.config import MEETINGS_STORAGE_DIR, TRASH_RETENTION_DAYS
from backend.services import people_service
from backend.services.dates import normalize_meeting_date

router = APIRouter(prefix="/api/meetings", tags=["meetings"])
trash_router = APIRouter(prefix="/api/trash", tags=["trash"])
people_router = APIRouter(prefix="/api/people", tags=["people"])

# Status filter groups shown in the meeting list.
STATUS_GROUPS = {
    "audio": {"created", "recorded", "recording"},
    "transcribed": {"transcribed"},
    "minutes": {"analyzed"},
    "approved": {"completed", "approved"},
}


def _active(db: Session):
    return db.query(models.Meeting).filter(models.Meeting.deleted_at.is_(None))


def get_active_meeting(db: Session, meeting_id: str) -> models.Meeting:
    meeting = _active(db).filter(models.Meeting.id == meeting_id).first()
    if not meeting:
        raise HTTPException(status_code=404, detail="Meeting not found")
    return meeting


@router.post("", response_model=schemas.MeetingResponse, status_code=status.HTTP_201_CREATED)
def create_meeting(meeting: schemas.MeetingCreate, db: Session = Depends(get_db)):
    db_meeting = models.Meeting(
        title=meeting.title,
        meeting_date=normalize_meeting_date(meeting.meeting_date or ""),
        description=meeting.description or "",
        host_name=(meeting.host_name or "").strip(),
        participants=people_service.join_names([meeting.participants or ""]),
        status="created"
    )
    db.add(db_meeting)
    db.commit()
    db.refresh(db_meeting)
    return db_meeting


def _day(meeting: models.Meeting) -> str:
    """The meeting's date as YYYY-MM-DD, for filtering and sorting."""
    date = normalize_meeting_date(meeting.meeting_date or "")
    if len(date) == 10 and date[4] == "-":
        return date
    return meeting.created_at.date().isoformat() if meeting.created_at else ""


@router.get("", response_model=List[schemas.MeetingResponse])
def get_meetings(
    response: Response,
    q: Optional[str] = None,
    status: Optional[str] = None,  # comma-separated groups: audio, transcribed, minutes, approved
    tag: Optional[str] = None,
    participant: Optional[str] = None,
    date_from: Optional[str] = None,
    date_to: Optional[str] = None,
    sort: str = "newest",  # newest (recorded), date (meeting date)
    limit: Optional[int] = None,
    offset: int = 0,
    db: Session = Depends(get_db),
):
    """Meetings, newest first, optionally filtered. X-Total-Count holds the number
    of matches before limit/offset."""
    meetings = _active(db).options(joinedload(models.Meeting.insight))\
                          .order_by(models.Meeting.created_at.desc()).all()

    recognised = {}
    for meeting_id, name in db.query(models.MeetingSpeaker.meeting_id, models.Person.name)\
                              .join(models.Person, models.Person.id == models.MeetingSpeaker.person_id).all():
        recognised.setdefault(meeting_id, []).append(name)
    for m in meetings:
        m.people = people_service.split_names(
            ", ".join([m.host_name or "", m.participants or "", *recognised.get(m.id, [])]))

    if status:
        wanted = set()
        for group in status.split(","):
            wanted |= STATUS_GROUPS.get(group.strip(), {group.strip()})
        meetings = [m for m in meetings if (m.status or "created") in wanted]
    if tag:
        meetings = [m for m in meetings if tag.lower() in [t.lower() for t in m.tags]]
    if participant:
        meetings = [m for m in meetings if any(people_service.same_person(participant, p) for p in m.people)]
    if date_from:
        meetings = [m for m in meetings if _day(m) >= date_from]
    if date_to:
        meetings = [m for m in meetings if _day(m) and _day(m) <= date_to]
    if q and q.strip():
        needle = q.strip().lower()
        meetings = [m for m in meetings
                    if needle in " ".join([m.title or "", m.description or "", " ".join(m.tags),
                                           " ".join(m.people)]).lower()]
    if sort == "date":
        meetings.sort(key=lambda m: (_day(m), m.created_at or datetime.min), reverse=True)

    response.headers["X-Total-Count"] = str(len(meetings))
    if limit is not None:
        meetings = meetings[offset:offset + max(0, limit)]
    elif offset:
        meetings = meetings[offset:]
    return meetings


@router.get("/facets")
def meeting_facets(db: Session = Depends(get_db)):
    """Values for the meeting-list filters: tags and people in use."""
    tags = {}
    for (tags_json,) in db.query(models.MeetingInsight.tags_json)\
                          .join(models.Meeting, models.Meeting.id == models.MeetingInsight.meeting_id)\
                          .filter(models.Meeting.deleted_at.is_(None)).all():
        try:
            for t in json.loads(tags_json or "[]"):
                tags[t] = tags.get(t, 0) + 1
        except ValueError:
            pass
    return {
        "tags": [t for t, _ in sorted(tags.items(), key=lambda kv: (-kv[1], kv[0]))],
        "people": people_service.known_names(db),
        "total": _active(db).count(),
    }


def _trash(db: Session, meeting: models.Meeting) -> None:
    meeting.deleted_at = datetime.utcnow()


@router.post("/bulk-delete")
def bulk_delete_meetings(req: schemas.BulkDeleteRequest, db: Session = Depends(get_db)):
    """Moves the meetings to the trash; they can be restored for TRASH_RETENTION_DAYS."""
    if not req.meeting_ids:
        return {"status": "success", "message": "No meeting IDs provided", "deleted_count": 0}
    deleted_count = 0
    for meeting in _active(db).filter(models.Meeting.id.in_(req.meeting_ids)).all():
        _trash(db, meeting)
        deleted_count += 1
    db.commit()
    return {"status": "success", "message": f"Moved {deleted_count} meetings to the trash",
            "deleted_count": deleted_count, "retention_days": TRASH_RETENTION_DAYS}


@router.get("/{meeting_id}", response_model=schemas.MeetingResponse)
def get_meeting(meeting_id: str, db: Session = Depends(get_db)):
    meeting = get_active_meeting(db, meeting_id)
    meeting.people = people_service.meeting_people(db, meeting)
    return meeting


@router.patch("/{meeting_id}", response_model=schemas.MeetingResponse)
def update_meeting(meeting_id: str, req: schemas.MeetingUpdate, db: Session = Depends(get_db)):
    meeting = get_active_meeting(db, meeting_id)
    for field, value in req.model_dump(exclude_none=True).items():
        if field == "title" and not value.strip():
            raise HTTPException(status_code=400, detail="Title cannot be empty")
        if field == "meeting_date":
            value = normalize_meeting_date(value)
        elif field == "participants":
            value = people_service.join_names([value])
        setattr(meeting, field, value.strip() if isinstance(value, str) else value)
    db.commit()
    db.refresh(meeting)
    meeting.people = people_service.meeting_people(db, meeting)
    return meeting


@router.delete("/{meeting_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_meeting(meeting_id: str, db: Session = Depends(get_db)):
    """Moves the meeting to the trash. DELETE /api/trash/{id} removes it for good."""
    _trash(db, get_active_meeting(db, meeting_id))
    db.commit()
    return None


@router.post("/{meeting_id}/restore", response_model=schemas.MeetingResponse)
def restore_meeting(meeting_id: str, db: Session = Depends(get_db)):
    meeting = db.get(models.Meeting, meeting_id)
    if not meeting:
        raise HTTPException(status_code=404, detail="Meeting not found")
    meeting.deleted_at = None
    db.commit()
    db.refresh(meeting)
    return meeting


# ---------------------------------------------------------------------------
# Trash
# ---------------------------------------------------------------------------
def purge_meeting(db: Session, meeting: models.Meeting) -> None:
    """Delete a meeting and its files permanently."""
    meeting_id = meeting.id
    db.delete(meeting)
    db.commit()
    meeting_dir = MEETINGS_STORAGE_DIR / meeting_id
    if meeting_dir.exists():
        try:
            shutil.rmtree(meeting_dir)
        except Exception as e:
            print(f"Error removing directory {meeting_dir}: {e}")


def purge_expired(db: Session) -> int:
    cutoff = datetime.utcnow() - timedelta(days=TRASH_RETENTION_DAYS)
    expired = db.query(models.Meeting).filter(models.Meeting.deleted_at.isnot(None),
                                              models.Meeting.deleted_at < cutoff).all()
    for meeting in expired:
        purge_meeting(db, meeting)
    if expired:
        print(f"🗑️ Emptied {len(expired)} meetings from the trash (older than {TRASH_RETENTION_DAYS} days)")
    return len(expired)


def start_trash_sweeper() -> None:
    """Empty expired meetings from the trash and drop cached meeting audio,
    at start-up and then daily."""
    from backend.services import audio_cache

    def loop():
        while True:
            db = SessionLocal()
            try:
                purge_expired(db)
            except Exception as e:
                print(f"⚠️ Trash sweep failed: {e!r}")
            try:
                audio_cache.prune(db)
            except Exception as e:
                print(f"⚠️ Audio cache sweep failed: {e!r}")
            finally:
                db.close()
            time.sleep(24 * 3600)

    threading.Thread(target=loop, daemon=True, name="trash-sweeper").start()


@trash_router.get("")
def list_trash(db: Session = Depends(get_db)):
    rows = db.query(models.Meeting).filter(models.Meeting.deleted_at.isnot(None))\
             .order_by(models.Meeting.deleted_at.desc()).all()
    return [{
        "id": m.id, "title": m.title, "meeting_date": m.meeting_date, "status": m.status,
        "deleted_at": m.deleted_at,
        "purge_at": m.deleted_at + timedelta(days=TRASH_RETENTION_DAYS),
    } for m in rows]


@trash_router.delete("/{meeting_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_forever(meeting_id: str, db: Session = Depends(get_db)):
    meeting = db.get(models.Meeting, meeting_id)
    if not meeting or meeting.deleted_at is None:
        raise HTTPException(status_code=404, detail="Meeting is not in the trash")
    purge_meeting(db, meeting)
    return None


@trash_router.delete("", status_code=status.HTTP_204_NO_CONTENT)
def empty_trash(db: Session = Depends(get_db)):
    for meeting in db.query(models.Meeting).filter(models.Meeting.deleted_at.isnot(None)).all():
        purge_meeting(db, meeting)
    return None


# ---------------------------------------------------------------------------
# People
# ---------------------------------------------------------------------------
@people_router.get("/names")
def people_names(db: Session = Depends(get_db)):
    """Names for participant suggestions: the Voices library, then names used before."""
    return people_service.known_names(db)
