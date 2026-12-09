"""Background jobs (transcription, minutes): follow their progress, including
after the page that started them was closed or reloaded."""
from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session

from backend import models
from backend.database import get_db
from backend.routers.streaming import ndjson_response
from backend.services import job_service

router = APIRouter(prefix="/api", tags=["jobs"])


@router.get("/jobs/{job_id}")
def get_job(job_id: str, db: Session = Depends(get_db)):
    job = db.get(models.Job, job_id)
    if not job:
        raise HTTPException(status_code=404, detail="Job not found")
    return {**job_service.job_dict(job), "running": job_service.running_job(job.meeting_id, job.kind) == job.id}


@router.get("/jobs/{job_id}/events")
def job_events(job_id: str):
    """NDJSON: every event of the job from its start, then live ones until it ends."""
    return ndjson_response(job_service.follow(job_id))


@router.get("/meetings/{meeting_id}/jobs")
def meeting_jobs(meeting_id: str, db: Session = Depends(get_db)):
    """The newest transcription and minutes job of the meeting."""
    return job_service.latest_jobs(db, meeting_id)
