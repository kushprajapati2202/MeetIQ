from datetime import datetime
from typing import List, Optional

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session
from backend.database import get_db, SessionLocal
from backend import models, schemas
from backend.config import DEFAULT_OLLAMA_MODEL, ALLOWED_MODELS, is_model_allowed
from backend.routers.streaming import ndjson_response
from backend.services import insights_service, job_service, llm, search_service, voice_service
from backend.services.llm import LLMError
from backend.services.ollama_service import (
    analyze_transcript_to_markdown, generate_mom_events, load_meeting_material, template_key,
)

router = APIRouter(prefix="/api/meetings/{meeting_id}/mom", tags=["analysis"])


def chat_models():
    """Installed, policy-allowed models that can generate text (not embedders),
    and the default resolved to an installed name."""
    installed = []
    for m in llm.list_models():
        name = m.get("name", "")
        caps = m.get("capabilities") or ["completion"]
        if is_model_allowed(name) and "completion" in caps:
            installed.append({"name": name, "vision": "vision" in caps,
                              "size": m.get("details", {}).get("parameter_size", "")})
    names = [m["name"] for m in installed]
    default = DEFAULT_OLLAMA_MODEL
    if names and default not in names:
        default = f"{default}:latest" if f"{default}:latest" in names else names[0]
    return installed, default


@router.get("/ollama-models")
def get_available_models():
    installed, default = chat_models()
    return {
        "available_allowed_models": [m["name"] for m in installed] or ALLOWED_MODELS,
        "models": installed,
        "default_model": default,
        "ollama_online": bool(installed),
    }


def _load_for_analysis(db: Session, meeting_id: str, model_name: str):
    if not is_model_allowed(model_name):
        raise HTTPException(
            status_code=400,
            detail=f"Model '{model_name}' violates model policy. Only non-Chinese models (llama, mistral, gemma, phi) are allowed."
        )
    meeting = db.query(models.Meeting).filter(models.Meeting.id == meeting_id).first()
    if not meeting:
        raise HTTPException(status_code=404, detail="Meeting not found")
    material = load_meeting_material(db, meeting_id)
    if not material["segments"]:
        raise HTTPException(status_code=400, detail="No transcript available for analysis.")
    return meeting, material


def _mom_kwargs(material, template: str = "general"):
    return dict(screen_notes=material["screen_notes"], notes=material["notes"],
                names=material["names"], participants=material["participants"], template=template)


# Earlier versions kept per meeting; the oldest are dropped beyond this.
MAX_VERSIONS = 50


def snapshot_mom(db: Session, mom: models.MOM, reason: str) -> None:
    """Keep the current minutes as a version before they are replaced."""
    if not (mom.markdown_content or "").strip():
        return
    db.add(models.MOMVersion(
        meeting_id=mom.meeting_id, markdown_content=mom.markdown_content, model_used=mom.model_used or "",
        status=mom.status or "draft", edited=bool(mom.edited), template=mom.template or "general",
        reason=reason, created_at=mom.updated_at or mom.created_at,
    ))
    db.flush()
    old = db.query(models.MOMVersion).filter(models.MOMVersion.meeting_id == mom.meeting_id)\
            .order_by(models.MOMVersion.replaced_at.desc()).offset(MAX_VERSIONS).all()
    for v in old:
        db.delete(v)


def current_mom(db: Session, meeting_id: str) -> Optional[models.MOM]:
    return db.query(models.MOM).filter(models.MOM.meeting_id == meeting_id)\
             .order_by(models.MOM.updated_at.desc()).first()


def _save_mom(db: Session, meeting_id: str, md_content: str, model_name: str,
              template: str = "general") -> models.MOM:
    """Store newly generated minutes. The previous minutes become a version
    instead of being deleted."""
    mom = current_mom(db, meeting_id)
    if mom:
        snapshot_mom(db, mom, "regenerated")
        # Older databases can hold more than one row per meeting; keep one.
        db.query(models.MOM).filter(models.MOM.meeting_id == meeting_id, models.MOM.id != mom.id)\
          .delete(synchronize_session=False)
    else:
        mom = models.MOM(meeting_id=meeting_id)
        db.add(mom)
    mom.markdown_content = md_content
    mom.model_used = model_name
    mom.status = "draft"
    mom.edited = False
    mom.template = template_key(template)
    mom.created_at = datetime.utcnow()
    meeting_obj = db.query(models.Meeting).filter(models.Meeting.id == meeting_id).first()
    if meeting_obj:
        meeting_obj.status = "analyzed"
    db.commit()
    db.refresh(mom)
    return mom

def _action_item_dicts(items):
    return [schemas.ActionItemResponse.model_validate(i).model_dump() for i in items]


@router.post("/analyze", response_model=schemas.MOMResponse)
def generate_mom(
    meeting_id: str,
    req: schemas.AnalyzeRequest = None,
    db: Session = Depends(get_db)
):
    model_name = req.model_name if req and req.model_name else DEFAULT_OLLAMA_MODEL
    template = template_key(req.template if req else None)
    voice_service.ensure_identified(db, meeting_id)
    meeting, material = _load_for_analysis(db, meeting_id, model_name)
    try:
        md_content = analyze_transcript_to_markdown(material["segments"], meeting.title, model_name,
                                                    **_mom_kwargs(material, template))
    except LLMError as e:
        raise HTTPException(status_code=503, detail=str(e))

    db_mom = _save_mom(db, meeting_id, md_content, model_name, template)
    insights_service.sync_action_items(db, meeting_id, md_content)
    return db_mom


def _mom_job_events(meeting_id: str, title: str, model_name: str, template: str, material):
    """The work of writing the minutes, run as a background job."""
    segments_data = material["segments"]
    # Names in the minutes need the voices recognised first.
    if voice_service.is_busy(meeting_id):
        yield {"type": "progress", "stage": "Recognising voices"}
        session = SessionLocal()
        try:
            voice_service.ensure_identified(session, meeting_id)
            material = load_meeting_material(session, meeting_id)
            segments_data = material["segments"]
        finally:
            session.close()
    pieces = []
    for event in generate_mom_events(segments_data, title, model_name, **_mom_kwargs(material, template)):
        if event["type"] == "token":
            pieces.append(event["text"])
        yield event
    content = llm.strip_code_fence("".join(pieces))
    if not content:
        raise LLMError(f"Model '{model_name}' returned empty minutes.")

    session = SessionLocal()
    try:
        mom = _save_mom(session, meeting_id, content, model_name, template)
        yield {"type": "mom", "mom": schemas.MOMResponse.model_validate(mom).model_dump()}

        yield {"type": "progress", "stage": "Extracting action items"}
        try:
            items = insights_service.sync_action_items(session, meeting_id, content, model_name) or []
            yield {"type": "action_items", "items": _action_item_dicts(items)}
        except LLMError as e:
            yield {"type": "warning", "detail": f"Action items not extracted: {e}"}

        yield {"type": "progress", "stage": "Finding chapters and tags"}
        try:
            insight = insights_service.generate_insights(session, meeting_id, content, segments_data, model_name)
            yield {"type": "insights", "insights": insights_service.insight_dict(insight)}
            # Nobody named the meeting: use the suggested title.
            current = session.get(models.Meeting, meeting_id)
            if (current and insights_service.is_default_title(current.title)
                    and insights_service.is_specific_title(insight.suggested_title)):
                current.title = insight.suggested_title
                session.commit()
                yield {"type": "renamed", "title": current.title}
        except LLMError as e:
            yield {"type": "warning", "detail": f"Chapters/tags not generated: {e}"}
    finally:
        session.close()

    search_service.index_meeting_in_background(meeting_id)
    yield {"type": "done"}


def start_mom_job(db: Session, meeting_id: str, model_name: Optional[str], template: Optional[str]) -> str:
    """Start writing the minutes in the background (or return the job already
    doing it). Raises HTTPException when the meeting can't be analysed."""
    running = job_service.running_job(meeting_id, "mom")
    if running:
        return running
    model_name = model_name or DEFAULT_OLLAMA_MODEL
    template = template_key(template)
    meeting, material = _load_for_analysis(db, meeting_id, model_name)
    title = meeting.title
    return job_service.start(
        meeting_id, "mom", lambda: _mom_job_events(meeting_id, title, model_name, template, material),
        params={"model": model_name, "template": template})


@router.post("/analyze/job")
def start_mom(meeting_id: str, req: schemas.AnalyzeRequest = None, db: Session = Depends(get_db)):
    """Start writing the minutes in the background; follow GET /api/jobs/{job_id}/events."""
    job_id = start_mom_job(db, meeting_id, req.model_name if req else None, req.template if req else None)
    return {"status": "started", "job_id": job_id}


@router.post("/analyze/stream")
def generate_mom_stream(meeting_id: str, req: schemas.AnalyzeRequest = None, db: Session = Depends(get_db)):
    """Writes the minutes in a background job and streams its progress and text.
    The job carries on if this connection drops; GET /api/jobs/{id}/events
    picks it up again. A second request while one is running follows that one."""
    job_id = start_mom_job(db, meeting_id, req.model_name if req else None, req.template if req else None)
    return ndjson_response(job_service.follow(job_id))


@router.get("", response_model=Optional[schemas.MOMResponse])
def get_mom_details(meeting_id: str, db: Session = Depends(get_db)):
    """The current minutes, or null when none have been written yet (not a 404:
    that is the normal state of a new meeting, and the browser logs every 404)."""
    return current_mom(db, meeting_id)


@router.put("", response_model=schemas.MOMResponse)
def update_mom_content(meeting_id: str, req: schemas.MOMUpdate, db: Session = Depends(get_db)):
    mom = current_mom(db, meeting_id)
    if not mom:
        raise HTTPException(status_code=404, detail="MOM not found")
    if req.markdown_content != mom.markdown_content:
        snapshot_mom(db, mom, "edited")
        mom.markdown_content = req.markdown_content
        mom.edited = True
    db.commit()
    db.refresh(mom)
    # Keep the tracker in step with edits to the action-items table.
    insights_service.sync_action_items(db, meeting_id, req.markdown_content)
    return mom


@router.put("/approve")
def approve_mom(meeting_id: str, db: Session = Depends(get_db)):
    mom = current_mom(db, meeting_id)
    if not mom:
        raise HTTPException(status_code=404, detail="MOM not found")
    mom.status = "approved"
    meeting = db.query(models.Meeting).filter(models.Meeting.id == meeting_id).first()
    if meeting:
        meeting.status = "completed"
    db.commit()
    return {"status": "success", "message": "MOM approved successfully", "mom_id": mom.id}


# ---------------------------------------------------------------------------
# Version history
# ---------------------------------------------------------------------------
@router.get("/versions", response_model=List[schemas.MOMVersionSummary])
def list_versions(meeting_id: str, db: Session = Depends(get_db)):
    rows = db.query(models.MOMVersion).filter(models.MOMVersion.meeting_id == meeting_id)\
             .order_by(models.MOMVersion.replaced_at.desc()).all()
    return [{**schemas.MOMVersionSummary.model_validate(v).model_dump(), "length": len(v.markdown_content or "")}
            for v in rows]


def _version(db: Session, meeting_id: str, version_id: str) -> models.MOMVersion:
    version = db.get(models.MOMVersion, version_id)
    if not version or version.meeting_id != meeting_id:
        raise HTTPException(status_code=404, detail="Version not found")
    return version


@router.get("/versions/{version_id}", response_model=schemas.MOMVersionResponse)
def get_version(meeting_id: str, version_id: str, db: Session = Depends(get_db)):
    return _version(db, meeting_id, version_id)


@router.post("/versions/{version_id}/restore", response_model=schemas.MOMResponse)
def restore_version(meeting_id: str, version_id: str, db: Session = Depends(get_db)):
    """Make an earlier version current again. The minutes it replaces are kept
    as a version too, so a restore can itself be undone."""
    version = _version(db, meeting_id, version_id)
    mom = current_mom(db, meeting_id)
    if mom:
        snapshot_mom(db, mom, "restored")
    else:
        mom = models.MOM(meeting_id=meeting_id)
        db.add(mom)
    mom.markdown_content = version.markdown_content
    mom.model_used = version.model_used
    mom.status = version.status
    mom.edited = version.edited
    mom.template = version.template
    db.commit()
    db.refresh(mom)
    insights_service.sync_action_items(db, meeting_id, mom.markdown_content)
    return mom
