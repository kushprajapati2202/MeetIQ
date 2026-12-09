"""
Slides and screen-share capture from video recordings.

When a video is imported, frames are taken wherever the picture changes (plus
one every couple of minutes) and kept as JPEGs next to the audio. A local vision
model then reads each frame: slide text, numbers, code, diagrams. Those
descriptions are fed into the minutes and the meeting chat as [ON SCREEN] lines.

Only keyframes are decoded, which keeps extraction to a fraction of the video's
length even for hour-long 1080p recordings.
"""
import difflib
import re
import shutil
import subprocess
import threading
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Dict, Optional

from backend import models
from backend.config import MEETINGS_STORAGE_DIR, OLLAMA_VISION_MODEL
from backend.database import SessionLocal
from backend.services import llm
from backend.services.audio_service import get_ffmpeg_path

FRAMES_DIR = "frames"
MAX_FRAMES = 60
SCENE_THRESHOLD = 0.02   # a text-only slide change scores ~0.03-0.04 between keyframes
MIN_GAP_SECONDS = 10     # ignore changes closer together than this (animations, scrolling)
PERIODIC_SECONDS = 120   # still take a frame this often on a static screen
NO_CONTENT = "NO_CONTENT"

VISION_PROMPT = (
    "This is a frame from a screen share during a meeting. Transcribe the important visible text "
    "(titles, bullet points, numbers, table values, code) and briefly describe any chart or diagram. "
    "Be factual and concise, at most 120 words, and start directly with the content (no preamble). "
    "If the frame shows only people, a webcam, a desktop, "
    f"or a blank/loading screen, reply exactly: {NO_CONTENT}"
)

_PREAMBLE_RE = re.compile(r"^\s*(here'?s|here is|this (image|frame|screenshot))[^\n]*:\s*\n+", re.I)

_VIDEO_STREAM_RE = re.compile(r"Stream #\d+:\d+.*?: Video: (?!mjpeg|png)")  # cover art isn't video
_PTS_RE = re.compile(r"pts_time:\s*([\d.]+)")

_jobs: Dict[str, Dict] = {}
_jobs_lock = threading.Lock()
_extract_pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="frames")
_vision_pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="vision")


def frames_dir(meeting_id: str) -> Path:
    return MEETINGS_STORAGE_DIR / meeting_id / FRAMES_DIR


def has_video(path: str) -> bool:
    res = subprocess.run([get_ffmpeg_path(), "-hide_banner", "-i", path],
                         stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, errors="replace")
    return bool(_VIDEO_STREAM_RE.search(res.stderr))


def job_status(meeting_id: str) -> Optional[Dict]:
    with _jobs_lock:
        job = _jobs.get(meeting_id)
        return dict(job) if job else None


def _set_job(meeting_id: str, **fields) -> None:
    with _jobs_lock:
        _jobs.setdefault(meeting_id, {}).update(fields)


def extract_frames(meeting_id: str, video_path: str) -> int:
    """Write changed frames to frames/ and record them. Returns the frame count."""
    out_dir = frames_dir(meeting_id)
    shutil.rmtree(out_dir, ignore_errors=True)
    out_dir.mkdir(parents=True)
    select = (f"select='isnan(prev_selected_t)+gte(t-prev_selected_t\\,{PERIODIC_SECONDS})"
              f"+gt(scene\\,{SCENE_THRESHOLD})*gte(t-prev_selected_t\\,{MIN_GAP_SECONDS})'")
    cmd = [
        get_ffmpeg_path(), "-hide_banner", "-nostats",
        "-skip_frame", "nokey", "-i", video_path, "-an",
        "-vf", f"{select},showinfo,scale='min(1280,iw)':-2",
        "-fps_mode", "vfr", "-q:v", "4",
        str(out_dir / "f_%04d.jpg"),
    ]
    res = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, errors="replace")
    times = [float(t) for t in _PTS_RE.findall(res.stderr)]
    files = sorted(out_dir.glob("f_*.jpg"))
    if res.returncode != 0 and not files:
        raise RuntimeError(f"ffmpeg could not read frames: {res.stderr[-400:]}")

    pairs = list(zip(times, files))
    if len(pairs) > MAX_FRAMES:  # keep an even spread
        step = len(pairs) / MAX_FRAMES
        keep = {int(i * step) for i in range(MAX_FRAMES)}
        for i, (_, f) in enumerate(pairs):
            if i not in keep:
                f.unlink(missing_ok=True)
        pairs = [p for i, p in enumerate(pairs) if i in keep]
    for f in files[len(times):]:
        f.unlink(missing_ok=True)  # no timestamp parsed for it

    db = SessionLocal()
    try:
        db.query(models.SlideFrame).filter(models.SlideFrame.meeting_id == meeting_id).delete()
        for t, f in pairs:
            db.add(models.SlideFrame(meeting_id=meeting_id, time_seconds=round(t, 2),
                                     image_name=f.name, status="pending"))
        db.commit()
    finally:
        db.close()
    return len(pairs)


def schedule_extraction(meeting_id: str, video_path: str, delete_after: bool = False) -> None:
    """Extract frames in the background (the import request doesn't wait)."""
    _set_job(meeting_id, stage="extracting", done=0, total=0, error=None)

    def run():
        try:
            count = extract_frames(meeting_id, video_path)
            print(f"🖼️ Extracted {count} screen frames for {meeting_id}")
            _set_job(meeting_id, stage="extracted", total=count)
        except Exception as e:
            print(f"⚠️ Frame extraction failed for {meeting_id}: {e}")
            _set_job(meeting_id, stage="error", error=str(e))
        finally:
            if delete_after:
                Path(video_path).unlink(missing_ok=True)

    _extract_pool.submit(run)


def schedule_analysis(meeting_id: str, model: str = OLLAMA_VISION_MODEL) -> None:
    """Describe every pending frame with the vision model, in the background."""
    llm.check_model(model)
    _set_job(meeting_id, stage="queued", error=None)

    def run():
        db = SessionLocal()
        try:
            frames = db.query(models.SlideFrame)\
                       .filter(models.SlideFrame.meeting_id == meeting_id,
                               models.SlideFrame.status.in_(["pending", "error"]))\
                       .order_by(models.SlideFrame.time_seconds).all()
            previous = db.query(models.SlideFrame)\
                         .filter(models.SlideFrame.meeting_id == meeting_id,
                                 models.SlideFrame.status == "done")\
                         .order_by(models.SlideFrame.time_seconds).all()
            last_text = previous[-1].description if previous else ""
            _set_job(meeting_id, stage="analyzing", done=0, total=len(frames))
            for i, frame in enumerate(frames, start=1):
                try:
                    text = llm.describe_image(frames_dir(meeting_id) / frame.image_name, VISION_PROMPT, model)
                    text = _PREAMBLE_RE.sub("", llm.strip_code_fence(text)).strip()
                    frame.model_used = model
                    if not text or NO_CONTENT in text[:40].upper().replace(" ", "_"):
                        frame.status, frame.description = "empty", ""
                    elif last_text and difflib.SequenceMatcher(a=last_text, b=text).ratio() > 0.85:
                        frame.status, frame.description = "duplicate", text
                    else:
                        frame.status, frame.description = "done", text
                        last_text = text
                except llm.LLMError as e:
                    frame.status, frame.description = "error", str(e)
                db.commit()
                _set_job(meeting_id, done=i)
            _set_job(meeting_id, stage="done")
        except Exception as e:
            print(f"⚠️ Slide analysis failed for {meeting_id}: {e}")
            _set_job(meeting_id, stage="error", error=str(e))
        finally:
            db.close()

    _vision_pool.submit(run)


def screen_notes(db, meeting_id: str):
    """Descriptions for the minutes/chat: [{"time_seconds", "description"}]."""
    frames = db.query(models.SlideFrame)\
               .filter(models.SlideFrame.meeting_id == meeting_id, models.SlideFrame.status == "done")\
               .order_by(models.SlideFrame.time_seconds).all()
    return [{"time_seconds": f.time_seconds, "description": f.description} for f in frames]
