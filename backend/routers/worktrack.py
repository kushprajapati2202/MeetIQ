"""Feature journey: how features were built, ticket by ticket, from Jira or
any tracker's CSV / JSON export. Read-only towards Jira."""
from typing import Optional

from fastapi import APIRouter, File, HTTPException, UploadFile
from pydantic import BaseModel

from backend.config import DEFAULT_OLLAMA_MODEL, FULL_MODE
from backend.routers.streaming import ndjson_response, tokens_as_events
from backend.services import worktrack

router = APIRouter(prefix="/api/worktrack", tags=["worktrack"])
MAX_UPLOAD = 20 * 1024 * 1024


def _load(source: str, query: str, refresh: bool):
    try:
        return worktrack.load(source, query, refresh)
    except FileNotFoundError:
        raise HTTPException(status_code=404, detail="Unknown source")
    except Exception as e:  # Jira config / network / bad JQL: show Jira's own message
        status = getattr(e, "status", 400)
        raise HTTPException(status_code=status if 400 <= status < 600 else 502, detail=str(e))


@router.get("/sources")
def sources():
    return {"sources": worktrack.sources(), "groupings": list(worktrack.GROUPINGS), "story": FULL_MODE}


@router.get("/journey")
def journey(source: str, query: str = "", group_by: str = "feature", q: str = "", refresh: bool = False):
    payload = _load(source, query, refresh)
    try:
        return worktrack.journey(payload, group_by, q)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))


@router.get("/left-behind")
def left_behind(source: str, query: str = "", idle_days: int = worktrack.LEFT_IDLE_DAYS, q: str = "",
                refresh: bool = False):
    """Work that was started, then left: no move or comment for idle_days."""
    payload = _load(source, query, refresh)
    return worktrack.left_behind(payload, max(1, min(idle_days, 3650)), q)


@router.get("/feature")
def feature(source: str, id: str = "", query: str = "", group_by: str = "feature"):
    payload = _load(source, query, False)
    try:
        return worktrack.feature_detail(payload, group_by, id)
    except FileNotFoundError:
        raise HTTPException(status_code=404, detail="That feature is not in this source any more")
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))


class StoryRequest(BaseModel):
    source: str
    id: str = ""
    query: str = ""
    group_by: str = "feature"
    model_name: Optional[str] = None
    kind: str = "story"  # story: how it was built; resume: hand-over for left-behind work


@router.post("/story")
def story(req: StoryRequest):
    """The local model's step-by-step account of how the feature was built."""
    if not FULL_MODE:
        raise HTTPException(status_code=404, detail="Stories need the full edition (Ollama)")
    from backend.services import llm
    detail = feature(req.source, req.id, req.query, req.group_by)
    messages = worktrack.story_messages(detail, kind="resume" if req.kind == "resume" else "story")

    def events():
        yield {"type": "progress", "stage": f"Reading {detail['total']} tickets"}
        yield from tokens_as_events(llm.chat_stream(messages, req.model_name or DEFAULT_OLLAMA_MODEL,
                                                    num_predict=1200, temperature=0.2))
        yield {"type": "done"}

    return ndjson_response(events())


@router.post("/files")
def upload(file: UploadFile = File(...)):
    data = file.file.read(MAX_UPLOAD + 1)
    if len(data) > MAX_UPLOAD:
        raise HTTPException(status_code=413, detail="Files up to 20 MB")
    try:
        return worktrack.save_file(file.filename or "upload.csv", data)
    except (ValueError, UnicodeError) as e:
        raise HTTPException(status_code=400, detail=f"Could not read the file: {e}")


@router.delete("/files/{file_id}")
def delete(file_id: str):
    try:
        worktrack.delete_file(f"file:{file_id}")
    except FileNotFoundError:
        raise HTTPException(status_code=404, detail="Unknown file")
    return {"ok": True}
