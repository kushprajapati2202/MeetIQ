"""Workspace-wide AI features: model status, search and Q&A across meetings, the
action-item tracker, and the glossary."""
import re
from datetime import date, timedelta
from typing import List, Optional

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session

from backend import models, schemas
from backend.config import (
    DEFAULT_OLLAMA_MODEL, OLLAMA_EMBED_MODEL, OLLAMA_VISION_MODEL, OLLAMA_LIVE_MODEL, OLLAMA_NUM_CTX,
)
from backend.database import get_db, SessionLocal
from backend.routers.analysis import chat_models
from backend.routers.streaming import ndjson_response, tokens_as_events
from backend.services import assistant_service, glossary, insights_service, llm, people_service, search_service
from backend.services.dates import meeting_ref_date
from backend.services.ollama_service import MOM_TEMPLATES

router = APIRouter(prefix="/api", tags=["ai"])


@router.get("/ai/status")
def ai_status():
    installed, default = chat_models()
    names = {m.get("name", "") for m in llm.list_models()}
    has = lambda m: m in names or f"{m}:latest" in names
    return {
        "ollama_online": bool(names),
        "models": installed,
        "default_model": default,
        "num_ctx": OLLAMA_NUM_CTX,
        "embed_model": {"name": OLLAMA_EMBED_MODEL, "installed": has(OLLAMA_EMBED_MODEL)},
        "vision_model": {"name": OLLAMA_VISION_MODEL, "installed": has(OLLAMA_VISION_MODEL)},
        "live_model": {"name": OLLAMA_LIVE_MODEL, "installed": has(OLLAMA_LIVE_MODEL)},
    }


# ---------------------------------------------------------------------------
# Search and Q&A across meetings
# ---------------------------------------------------------------------------
@router.get("/search")
def search(q: str, limit: int = 12, db: Session = Depends(get_db)):
    if not q.strip():
        return {"hits": []}
    search_service.ensure_indexed(db)
    return {"hits": search_service.search(db, q.strip(), limit=min(max(limit, 1), 50))}


@router.post("/search/ask")
def ask(req: schemas.AskRequest):
    if not req.question.strip():
        raise HTTPException(status_code=400, detail="Ask a question.")
    try:
        model = llm.check_model(req.model_name or DEFAULT_OLLAMA_MODEL)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))

    def events():
        session = SessionLocal()
        try:
            sources, tokens = assistant_service.ask_across_meetings(session, req.question.strip(), model)
            yield {"type": "sources", "sources": sources}
            yield from tokens_as_events(tokens)
        finally:
            session.close()
        yield {"type": "done"}

    return ndjson_response(events())


@router.post("/search/reindex")
def reindex(db: Session = Depends(get_db)):
    meeting_ids = [m for (m,) in db.query(models.TranscriptSegment.meeting_id).distinct()]
    chunks = sum(search_service.index_meeting(db, m) for m in meeting_ids)
    return {"meetings": len(meeting_ids), "chunks": chunks}


# ---------------------------------------------------------------------------
# Action-item tracker
# ---------------------------------------------------------------------------
@router.get("/action-items", response_model=List[schemas.ActionItemWithMeeting])
def all_action_items(status: Optional[str] = None, owner: Optional[str] = None,
                     due: Optional[str] = None, db: Session = Depends(get_db)):
    """Action items of every meeting. due: overdue (open, due before today) or
    week (open, due within the next 7 days, overdue included)."""
    q = db.query(models.ActionItem, models.Meeting)\
          .join(models.Meeting, models.Meeting.id == models.ActionItem.meeting_id)\
          .filter(models.Meeting.deleted_at.is_(None))
    if status in ("open", "done"):
        q = q.filter(models.ActionItem.status == status)
    today = date.today()
    if due == "overdue":
        q = q.filter(models.ActionItem.status == "open", models.ActionItem.due_on < today.isoformat())
    elif due == "week":
        q = q.filter(models.ActionItem.status == "open",
                     models.ActionItem.due_on <= (today + timedelta(days=7)).isoformat())
    rows = q.order_by(models.Meeting.created_at.desc(), models.ActionItem.position).all()
    if owner:
        rows = [(i, m) for i, m in rows if people_service.same_person(owner, i.owner or "")]
    return [_with_meeting(item, meeting) for item, meeting in rows]


def _with_meeting(item: models.ActionItem, meeting: models.Meeting) -> dict:
    data = schemas.ActionItemResponse.model_validate(item).model_dump()
    return {**data, "meeting_title": meeting.title, "meeting_date": meeting.meeting_date}


@router.get("/meetings/{meeting_id}/action-items/carried", response_model=List[schemas.ActionItemWithMeeting])
def carried_action_items(meeting_id: str, db: Session = Depends(get_db)):
    """Open items from earlier meetings with the same people: someone who was in
    both meetings, or the item's owner is in this one."""
    meeting = db.get(models.Meeting, meeting_id)
    if not meeting:
        raise HTTPException(status_code=404, detail="Meeting not found")
    people = people_service.meeting_people(db, meeting)
    if not people:
        return []
    rows = db.query(models.ActionItem, models.Meeting)\
             .join(models.Meeting, models.Meeting.id == models.ActionItem.meeting_id)\
             .filter(models.Meeting.deleted_at.is_(None), models.ActionItem.status == "open",
                     models.Meeting.id != meeting_id, models.Meeting.created_at < meeting.created_at)\
             .order_by(models.Meeting.created_at.desc(), models.ActionItem.position).all()
    shared_cache = {}

    def shares_people(other: models.Meeting) -> bool:
        if other.id not in shared_cache:
            shared_cache[other.id] = any(people_service.same_person(a, b)
                                         for a in people_service.meeting_people(db, other) for b in people)
        return shared_cache[other.id]

    out = [_with_meeting(item, other) for item, other in rows
           if any(people_service.same_person(item.owner or "", p) for p in people) or shares_people(other)]
    return out[:30]


@router.patch("/action-items/{item_id}", response_model=schemas.ActionItemResponse)
def update_action_item(item_id: str, req: schemas.ActionItemUpdate, db: Session = Depends(get_db)):
    item = db.get(models.ActionItem, item_id)
    if not item:
        raise HTTPException(status_code=404, detail="Action item not found")
    changes = req.model_dump(exclude_none=True)
    if "status" in changes and changes["status"] not in ("open", "done"):
        raise HTTPException(status_code=400, detail="Status must be 'open' or 'done'")
    if "priority" in changes and changes["priority"] not in insights_service.PRIORITIES:
        raise HTTPException(status_code=400, detail="Priority must be High, Medium or Low")
    if "description" in changes and not changes["description"].strip():
        raise HTTPException(status_code=400, detail="Description cannot be empty")
    if "due_on" in changes:
        # A date picked in the tracker: it becomes the due date text too.
        picked = changes.pop("due_on").strip()
        if picked and not re.fullmatch(r"\d{4}-\d{2}-\d{2}", picked):
            raise HTTPException(status_code=400, detail="due_on must be YYYY-MM-DD")
        changes["due_date"] = picked
    content = {k: (v.strip() if isinstance(v, str) else v) for k, v in changes.items() if k != "status"}
    if any(getattr(item, k) != v for k, v in content.items()):
        insights_service.mark_edited(item)
    for field, value in changes.items():
        setattr(item, field, value.strip() if isinstance(value, str) else value)
    if "due_date" in changes:
        meeting = db.get(models.Meeting, item.meeting_id)
        insights_service.set_due(item, meeting_ref_date(meeting.meeting_date, meeting.created_at))
    db.commit()
    db.refresh(item)
    return item


@router.delete("/action-items/{item_id}", status_code=204)
def delete_action_item(item_id: str, db: Session = Depends(get_db)):
    item = db.get(models.ActionItem, item_id)
    if not item:
        raise HTTPException(status_code=404, detail="Action item not found")
    db.delete(item)
    db.commit()
    return None


# ---------------------------------------------------------------------------
# Glossary
# ---------------------------------------------------------------------------
@router.get("/glossary")
def get_glossary():
    return {"terms": glossary.load_glossary()}


@router.put("/glossary")
def put_glossary(req: schemas.GlossaryUpdate):
    return {"terms": glossary.save_glossary(req.terms)}


# ---------------------------------------------------------------------------
# Minutes templates
# ---------------------------------------------------------------------------
@router.get("/mom-templates")
def mom_templates():
    return [{"key": k, "label": t["label"], "description": t["description"]} for k, t in MOM_TEMPLATES.items()]
