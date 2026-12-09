import json
import re
from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import FileResponse, Response
from sqlalchemy.orm import Session
from backend.database import get_db
from backend import models
from backend.config import MEETINGS_STORAGE_DIR
from backend.services.exporter_service import export_to_docx, export_to_pdf

router = APIRouter(prefix="/api/meetings/{meeting_id}/export", tags=["export"])

def _clean_filename(title: str) -> str:
    cleaned = re.sub(r'[^\w\-_.]', '_', title)
    return cleaned or "Meeting"

def _get_meeting_mom(meeting_id: str, db: Session):
    meeting = db.query(models.Meeting).filter(models.Meeting.id == meeting_id).first()
    if not meeting:
        raise HTTPException(status_code=404, detail="Meeting not found")

    mom = db.query(models.MOM).filter(models.MOM.meeting_id == meeting_id).first()
    if not mom:
        raise HTTPException(status_code=404, detail="MOM not generated yet")

    return meeting, mom

@router.get("/markdown")
def download_markdown(meeting_id: str, db: Session = Depends(get_db)):
    meeting, mom = _get_meeting_mom(meeting_id, db)
    safe_title = _clean_filename(meeting.title)
    filename = f"MOM_{safe_title}.md"
    return Response(
        content=mom.markdown_content,
        media_type="text/markdown",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'}
    )

@router.get("/docx")
def download_docx(meeting_id: str, db: Session = Depends(get_db)):
    meeting, mom = _get_meeting_mom(meeting_id, db)
    out_dir = MEETINGS_STORAGE_DIR / meeting_id / "exports"
    out_dir.mkdir(exist_ok=True, parents=True)
    out_path = str(out_dir / "mom_document.docx")
    export_to_docx(mom.markdown_content, out_path)
    safe_title = _clean_filename(meeting.title)
    return FileResponse(
        out_path,
        media_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        filename=f"MOM_{safe_title}.docx"
    )

@router.get("/pdf")
def download_pdf(meeting_id: str, db: Session = Depends(get_db)):
    meeting, mom = _get_meeting_mom(meeting_id, db)
    out_dir = MEETINGS_STORAGE_DIR / meeting_id / "exports"
    out_dir.mkdir(exist_ok=True, parents=True)
    out_path = str(out_dir / "mom_document.pdf")
    export_to_pdf(mom.markdown_content, out_path)
    safe_title = _clean_filename(meeting.title)
    return FileResponse(
        out_path,
        media_type="application/pdf",
        filename=f"MOM_{safe_title}.pdf"
    )

@router.get("/json")
def download_json(meeting_id: str, db: Session = Depends(get_db)):
    meeting, mom = _get_meeting_mom(meeting_id, db)
    full_data = {
        "meeting": {
            "id": meeting.id,
            "title": meeting.title,
            "meeting_date": meeting.meeting_date,
            "duration_seconds": meeting.duration_seconds
        },
        "mom": {
            "id": mom.id,
            "markdown_content": mom.markdown_content,
            "model_used": mom.model_used,
            "status": mom.status
        }
    }
    safe_title = _clean_filename(meeting.title)
    return Response(
        content=json.dumps(full_data, indent=2),
        media_type="application/json",
        headers={"Content-Disposition": f'attachment; filename="MOM_{safe_title}.json"'}
    )


# ---------------------------------------------------------------------------
# Transcript exports (the only exports in the transcript-only edition)
# ---------------------------------------------------------------------------
def _clock(seconds: float, sep: str = ",") -> str:
    ms = int(round((seconds or 0) * 1000))
    h, ms = divmod(ms, 3_600_000)
    m, ms = divmod(ms, 60_000)
    s, ms = divmod(ms, 1000)
    return f"{h:02d}:{m:02d}:{s:02d}{sep}{ms:03d}"


def _short(seconds: float) -> str:
    s = int(seconds or 0)
    return f"{s // 3600}:{s % 3600 // 60:02d}:{s % 60:02d}" if s >= 3600 else f"{s // 60:02d}:{s % 60:02d}"


def _who(seg: dict, host: str = "") -> str:
    """The voice's name, else the recorder's side: "me" (microphone) or "them" (call)."""
    return seg.get("speaker_name") or {"me": host or "You", "them": "Others"}.get(seg.get("speaker") or "", "")


@router.get("/transcript/{fmt}")
def download_transcript(meeting_id: str, fmt: str, db: Session = Depends(get_db)):
    from backend.routers.transcripts import get_transcript  # avoids an import cycle
    meeting = db.query(models.Meeting).filter(models.Meeting.id == meeting_id).first()
    if not meeting:
        raise HTTPException(status_code=404, detail="Meeting not found")
    segments = get_transcript(meeting_id, db)
    if not segments:
        raise HTTPException(status_code=404, detail="No transcript yet")
    name = f"Transcript_{_clean_filename(meeting.title)}"

    def line(seg):
        who = _who(seg, meeting.host_name or "")
        return f"{who}: {seg['text']}" if who else seg["text"]

    if fmt == "txt":
        body = "\n".join(f"[{_short(s['start_time'])}] {line(s)}" for s in segments)
        return Response(f"{meeting.title}\n{meeting.meeting_date or ''}\n\n{body}\n", media_type="text/plain; charset=utf-8",
                        headers={"Content-Disposition": f'attachment; filename="{name}.txt"'})
    if fmt in ("srt", "vtt"):
        sep = "," if fmt == "srt" else "."
        cues = [f"{_clock(s['start_time'], sep)} --> {_clock(s['end_time'], sep)}\n{line(s)}" for s in segments]
        body = ("\n\n".join(f"{i}\n{c}" for i, c in enumerate(cues, 1)) if fmt == "srt"
                else "WEBVTT\n\n" + "\n\n".join(cues))
        return Response(body + "\n", media_type="text/vtt" if fmt == "vtt" else "application/x-subrip",
                        headers={"Content-Disposition": f'attachment; filename="{name}.{fmt}"'})
    if fmt in ("docx", "pdf"):
        markdown = f"# {meeting.title}\n\n" + (f"{meeting.meeting_date}\n\n" if meeting.meeting_date else "") + \
            "\n\n".join(f"**[{_short(s['start_time'])}]** {line(s)}" for s in segments)
        out_dir = MEETINGS_STORAGE_DIR / meeting_id / "exports"
        out_dir.mkdir(exist_ok=True, parents=True)
        out_path = str(out_dir / f"transcript.{fmt}")
        (export_to_docx if fmt == "docx" else export_to_pdf)(markdown, out_path)
        media = ("application/pdf" if fmt == "pdf"
                 else "application/vnd.openxmlformats-officedocument.wordprocessingml.document")
        return FileResponse(out_path, media_type=media, filename=f"{name}.{fmt}")
    raise HTTPException(status_code=400, detail="Format must be txt, srt, vtt, docx or pdf")
