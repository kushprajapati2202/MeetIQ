"""Feature tracker. This router exposes GET only; Jira itself is read-only too."""
from urllib.parse import quote

from fastapi import APIRouter, HTTPException, Query
from fastapi.responses import Response, StreamingResponse

from backend.services.jira_readings import read_attachment
from backend.services.jira_sheet import NOTE, sheet_rows, workbook_bytes
from backend.services.llm import LLMError
from backend.services.jira_service import (
    JiraConfigError, JiraError, JiraReadOnlyError, ai_document, attachment_meta, feature_board, issue_comments,
)

router = APIRouter(prefix="/api/jira", tags=["jira"])


@router.get("/features")
def jira_features(
    scope: str = Query("open", pattern="^(open|done)$"),
    refresh: bool = False,
):
    """Open (or recently done) Jira issues that have a module, grouped by module."""
    try:
        return feature_board(scope=scope, refresh=refresh)
    except JiraConfigError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    except JiraReadOnlyError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except JiraError as exc:
        raise HTTPException(status_code=exc.status, detail=str(exc)) from exc


@router.get("/ai")
def jira_ai(refresh: bool = False):
    """AI assistant, API, integration and product AI work, in one read-only document."""
    try:
        return ai_document(refresh=refresh)
    except JiraConfigError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    except JiraReadOnlyError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except JiraError as exc:
        raise HTTPException(status_code=exc.status, detail=str(exc)) from exc


@router.get("/sheet")
def jira_sheet(refresh: bool = False):
    """Every epic and linked case as rows, with the Jira write-up left as written."""
    try:
        doc = ai_document(refresh=refresh)
    except JiraConfigError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    except JiraReadOnlyError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except JiraError as exc:
        raise HTTPException(status_code=exc.status, detail=str(exc)) from exc
    rows = sheet_rows(doc)
    return {"note": NOTE, "rows": rows, "summary": doc.get("summary") or {}}


@router.get("/sheet.xlsx")
def jira_sheet_xlsx(refresh: bool = False):
    """The same sheet as an Excel file."""
    try:
        doc = ai_document(refresh=refresh)
    except JiraConfigError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    except JiraReadOnlyError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except JiraError as exc:
        raise HTTPException(status_code=exc.status, detail=str(exc)) from exc
    return Response(
        content=workbook_bytes(doc),
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": 'attachment; filename="ai-work.xlsx"'},
    )


@router.get("/issues/{issue_key}/comments")
def jira_issue_comments(issue_key: str):
    """The full comment thread for one case."""
    try:
        return issue_comments(issue_key)
    except JiraConfigError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    except JiraReadOnlyError as exc:
        raise HTTPException(status_code=404, detail="Case not found") from exc
    except JiraError as exc:
        raise HTTPException(status_code=exc.status, detail=str(exc)) from exc


@router.get("/attachments/{attachment_id}/reading")
def jira_attachment_reading(attachment_id: str, refresh: bool = False):
    """What an attached file says. Images use the local vision model; documents are extracted."""
    try:
        return read_attachment(attachment_id, refresh=refresh)
    except JiraConfigError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    except JiraReadOnlyError as exc:
        raise HTTPException(status_code=404, detail="File not found") from exc
    except JiraError as exc:
        raise HTTPException(status_code=exc.status, detail=str(exc)) from exc
    except LLMError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc


@router.get("/attachments/{attachment_id}")
def jira_attachment(attachment_id: str):
    """Stream one Jira file. The API token stays on the server."""
    try:
        info = attachment_meta(attachment_id)
        remote = info["client"].open_get(f"/rest/api/3/attachment/content/{attachment_id}")
    except JiraConfigError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    except JiraReadOnlyError as exc:
        raise HTTPException(status_code=404, detail="File not found") from exc
    except JiraError as exc:
        raise HTTPException(status_code=exc.status, detail=str(exc)) from exc

    def chunks():
        try:
            while True:
                block = remote.read(65536)
                if not block:
                    break
                yield block
        finally:
            remote.close()

    filename = (info["filename"] or "attachment").replace("\r", "").replace("\n", "")
    return StreamingResponse(
        chunks(),
        media_type=info["mime"],
        headers={
            "Content-Disposition": f"inline; filename*=UTF-8''{quote(filename)}",
            "Cache-Control": "private, max-age=300",
        },
    )
