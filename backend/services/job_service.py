"""
Background jobs for work that takes minutes: transcription and writing the
minutes. A job runs in its own thread, independent of the request that started
it, so closing the tab, a sleeping laptop or a dropped connection no longer
throws the work away. Any number of pages can follow a job's events; a page that
reconnects gets every event again from the start.

Progress (stage, step, the minutes written so far) is saved to the jobs table
every few seconds, so after a server restart the UI can still say what happened.
"""
import json
import threading
import time
from datetime import datetime
from typing import Any, Callable, Dict, Iterator, List, Optional

from backend import models
from backend.database import SessionLocal
from backend.services.llm import LLMError

SAVE_EVERY_SECONDS = 3.0
# Finished jobs stay in memory this long so a page that reconnects can replay them.
KEEP_FINISHED_SECONDS = 600


class _Live:
    def __init__(self, job_id: str, meeting_id: str, kind: str):
        self.id = job_id
        self.meeting_id = meeting_id
        self.kind = kind
        self.events: List[Dict[str, Any]] = []
        self.finished = False
        self.finished_at = 0.0
        self.cond = threading.Condition()


_live: Dict[str, _Live] = {}
_live_lock = threading.Lock()


def _prune() -> None:
    now = time.time()
    with _live_lock:
        for job_id in [j for j, l in _live.items() if l.finished and now - l.finished_at > KEEP_FINISHED_SECONDS]:
            del _live[job_id]


def running_job(meeting_id: str, kind: Optional[str] = None) -> Optional[str]:
    with _live_lock:
        for live in _live.values():
            if live.meeting_id == meeting_id and not live.finished and (kind is None or live.kind == kind):
                return live.id
    return None


def job_dict(job: models.Job) -> Dict[str, Any]:
    return {"id": job.id, "meeting_id": job.meeting_id, "kind": job.kind, "status": job.status,
            "stage": job.stage or "", "step": job.step, "total": job.total, "error": job.error or "",
            "partial_text": job.partial_text or "", "created_at": job.created_at, "updated_at": job.updated_at}


def start(meeting_id: str, kind: str, body: Callable[[], Iterator[Dict[str, Any]]],
          params: Optional[Dict[str, Any]] = None) -> str:
    """Run body() (a generator of events) in the background and return the job
    id. If the meeting already has this kind of job running, that one is returned
    instead of starting a second."""
    _prune()
    with _live_lock:
        for live in _live.values():
            if live.meeting_id == meeting_id and live.kind == kind and not live.finished:
                return live.id
        db = SessionLocal()
        try:
            job = models.Job(meeting_id=meeting_id, kind=kind, status="running", stage="Starting",
                             params_json=json.dumps(params or {}))
            db.add(job)
            db.commit()
            job_id = job.id
        finally:
            db.close()
        live = _Live(job_id, meeting_id, kind)
        _live[job_id] = live

    threading.Thread(target=_run, args=(live, body), daemon=True, name=f"job-{kind}-{job_id[:8]}").start()
    return job_id


def _run(live: _Live, body: Callable[[], Iterator[Dict[str, Any]]]) -> None:
    state = {"stage": "", "step": None, "total": None, "text": ""}
    last_save = 0.0

    def save(status: Optional[str] = None, error: str = "") -> None:
        db = SessionLocal()
        try:
            job = db.get(models.Job, live.id)
            if not job:
                return
            job.stage, job.step, job.total = state["stage"], state["step"], state["total"]
            job.partial_text = state["text"]
            if status:
                job.status = status
                job.error = error
            job.updated_at = datetime.utcnow()
            db.commit()
        except Exception as e:  # progress bookkeeping must never kill the job
            print(f"⚠️ Could not save job {live.id}: {e!r}")
        finally:
            db.close()

    def emit(event: Dict[str, Any]) -> None:
        with live.cond:
            live.events.append(event)
            live.cond.notify_all()

    status, error = "done", ""
    try:
        for event in body():
            kind = event.get("type")
            if kind == "progress":
                state["stage"] = event.get("stage", state["stage"])
                state["step"] = event.get("step", state["step"])
                state["total"] = event.get("total", state["total"])
            elif kind == "token":
                state["text"] += event.get("text", "")
            elif kind == "error":
                status, error = "error", event.get("detail", "Failed")
            emit(event)
            if time.time() - last_save > SAVE_EVERY_SECONDS:
                save()
                last_save = time.time()
    except (LLMError, ValueError) as e:
        status, error = "error", str(e)
        emit({"type": "error", "detail": error})
    except Exception as e:
        print(f"⚠️ Job {live.kind} {live.id} failed: {e!r}")
        status, error = "error", f"Unexpected error: {e}"
        emit({"type": "error", "detail": error})
    finally:
        if status == "done" and not any(e.get("type") == "done" for e in live.events[-3:]):
            emit({"type": "done"})
        save(status, error)
        with live.cond:
            live.finished = True
            live.finished_at = time.time()
            live.cond.notify_all()


def follow(job_id: str) -> Iterator[Dict[str, Any]]:
    """Every event of the job from the start, then new ones as they happen,
    until it finishes. Stopping iteration (client gone) doesn't affect the job."""
    with _live_lock:
        live = _live.get(job_id)
    if live is None:
        db = SessionLocal()
        try:
            job = db.get(models.Job, job_id)
            if not job:
                yield {"type": "error", "detail": "Job not found"}
                return
            yield {"type": "job", "job": job_dict(job)}
            if job.status == "error":
                yield {"type": "error", "detail": job.error or "The job failed"}
            elif job.status == "done":
                yield {"type": "done"}
            else:
                yield {"type": "error", "detail": "The job is no longer running"}
        finally:
            db.close()
        return

    yield {"type": "job", "job": {"id": live.id, "meeting_id": live.meeting_id, "kind": live.kind}}
    sent = 0
    while True:
        with live.cond:
            while sent >= len(live.events) and not live.finished:
                live.cond.wait(timeout=15)
                if sent >= len(live.events) and not live.finished:
                    break  # heartbeat below keeps idle connections alive
            batch = live.events[sent:]
            finished = live.finished
        if not batch and not finished:
            yield {"type": "heartbeat"}
            continue
        for event in batch:
            yield event
        sent += len(batch)
        if finished and sent >= len(live.events):
            return


def mark_interrupted() -> None:
    """Jobs still 'running' in the table when the server starts died with the
    previous process."""
    db = SessionLocal()
    try:
        for job in db.query(models.Job).filter(models.Job.status == "running").all():
            job.status = "error"
            job.error = "Interrupted: the server restarted before this finished."
        db.commit()
    finally:
        db.close()


def latest_jobs(db, meeting_id: str) -> List[Dict[str, Any]]:
    """The newest job of each kind for a meeting, with whether it is still running."""
    out = []
    for kind in ("transcribe", "mom"):
        job = db.query(models.Job).filter(models.Job.meeting_id == meeting_id, models.Job.kind == kind)\
                .order_by(models.Job.created_at.desc()).first()
        if job:
            data = job_dict(job)
            data["running"] = running_job(meeting_id, kind) == job.id
            out.append(data)
    return out
