"""
Live transcription while a meeting is still being recorded.

The browser uploads the recording in pieces as it goes. The pieces are
consecutive parts of one WEBM stream, so appending them yields a valid, growing
live.webm. After each upload, only the audio past the last committed segment is
extracted and transcribed. The newest segment may have been cut mid-sentence, so
it is held back and transcribed again, whole, from the next upload.
"""
import json
import os
import threading
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Dict, Optional

from sqlalchemy import func

from backend import models
from backend.config import (
    MEETINGS_STORAGE_DIR, STT_MODEL_SIZE, STT_BEAM_SIZE, STT_WORD_TIMESTAMPS,
    OLLAMA_LIVE_MODEL, LIVE_SUMMARY_ENABLED, LIVE_SUMMARY_MIN_SECONDS, LIVE_STT_THREADS,
)
from backend.services import llm
from backend.database import SessionLocal
from backend.services.audio_service import extract_audio
from backend.services.stt_service import _probe_duration, _run_whisper, _shift

LIVE_FILE = "live.webm"
HEARTBEAT_FILE = "live.heartbeat"   # touched by the recorder every 30 s, also while paused
LAYOUT_FILE = "live.layout"         # channel layout, so a recovered recording keeps speaker labels
# No upload and no heartbeat for this long: the browser crashed or the tab was
# closed, and the recording is finished from what the server already has.
ABANDONED_AFTER_SECONDS = 600

# Don't start a pass for less new audio than this (the final pass ignores it).
MIN_NEW_SECONDS = 15.0
# A segment ending this close to the end of the received audio may be cut off;
# it is held back until more audio arrives.
TAIL_GUARD_SECONDS = 1.5
# One unbroken monologue can leave nothing safe to commit. Past this much pending
# audio, commit everything rather than fall further behind.
MAX_PENDING_SECONDS = 150.0

# Few threads on purpose: a 30 s slice still finishes well inside the next
# upload, and the recording itself always has the CPU it needs.
LIVE_CPU_THREADS = LIVE_STT_THREADS


class _LiveState:
    def __init__(self):
        self.lock = threading.Lock()  # one transcription pass per meeting at a time
        self.scheduled = False
        self.committed_until: Optional[float] = None  # audio seconds already transcribed
        self.error: Optional[str] = None
        # Running summary, updated by the small live model as speech comes in.
        self.summary: str = ""
        self.summary_until: int = 0  # segment_index already covered by the summary
        self.summary_scheduled = False
        self.summary_error: Optional[str] = None


_states: Dict[str, _LiveState] = {}
_states_lock = threading.Lock()
# A single worker: live passes run one after another, never competing for CPU.
_executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="live-stt")
# Summaries get their own worker so a slow model never delays transcription.
_summary_executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="live-summary")

SUMMARY_PROMPT = (
    "You keep a running summary of a meeting that is still in progress. Update the summary with the "
    "new transcript lines. Output at most 8 short Markdown bullets covering the main points, decisions "
    "and action items so far (prefix them with **Decision:** or **Action:** where relevant). "
    "Only use what was said. Never repeat a point. Output only the bullets."
)


def _state(meeting_id: str) -> _LiveState:
    with _states_lock:
        if meeting_id not in _states:
            _states[meeting_id] = _LiveState()
        return _states[meeting_id]


def live_path(meeting_id: str) -> Path:
    return MEETINGS_STORAGE_DIR / meeting_id / LIVE_FILE


def append_chunk(meeting_id: str, offset: int, data: bytes) -> int:
    """Append data at byte offset of live.webm and return the new size. A retried
    upload of the last chunk is ignored; any other gap raises ValueError."""
    path = live_path(meeting_id)
    path.parent.mkdir(exist_ok=True, parents=True)
    size = path.stat().st_size if path.exists() else 0

    if offset < size and offset + len(data) == size:
        return size  # the browser retried a chunk that already arrived
    if offset != size:
        raise ValueError(f"expected offset {size}, got {offset}")

    with open(path, "ab") as f:
        f.write(data)
    return size + len(data)


def schedule_pass(meeting_id: str) -> None:
    """Queue a transcription pass unless one is already queued or running."""
    state = _state(meeting_id)
    with _states_lock:
        if state.scheduled:
            return
        state.scheduled = True

    def run():
        with _states_lock:
            state.scheduled = False
        if transcribe_pending(meeting_id):
            schedule_summary(meeting_id)

    _executor.submit(run)


def schedule_summary(meeting_id: str) -> None:
    """Refresh the running summary once enough new speech has been transcribed."""
    if not LIVE_SUMMARY_ENABLED:
        return
    state = _state(meeting_id)
    with _states_lock:
        if state.summary_scheduled:
            return
        state.summary_scheduled = True

    def run():
        try:
            update_summary(meeting_id)
        finally:
            with _states_lock:
                state.summary_scheduled = False

    _summary_executor.submit(run)


def update_summary(meeting_id: str, min_seconds: float = LIVE_SUMMARY_MIN_SECONDS) -> None:
    state = _state(meeting_id)
    db = SessionLocal()
    try:
        new = db.query(models.TranscriptSegment)\
                .filter(models.TranscriptSegment.meeting_id == meeting_id,
                        models.TranscriptSegment.segment_index > state.summary_until)\
                .order_by(models.TranscriptSegment.segment_index).all()
        if not new or new[-1].end_time - new[0].start_time < min_seconds:
            return
        lines = [f"[{llm.fmt_time(s.start_time)}] {s.text}" for s in new]
        # A long backlog (the model fell behind): keep the most recent speech.
        while len(lines) > 1 and llm.estimate_tokens("\n".join(lines)) > 5000:
            lines.pop(0)
        summary = llm.chat([
            {"role": "system", "content": SUMMARY_PROMPT},
            {"role": "user", "content": f"Current summary:\n{state.summary or '(none yet)'}\n\n"
                                        "New transcript lines:\n" + "\n".join(lines)},
        ], OLLAMA_LIVE_MODEL, num_predict=400, temperature=0.1)
        summary = llm.strip_code_fence(summary)
        if summary:
            state.summary = summary
            state.summary_until = new[-1].segment_index
        state.summary_error = None
    except Exception as e:
        state.summary_error = str(e)
        print(f"⚠️ Live summary ({meeting_id}): {e}")
    finally:
        db.close()


def transcribe_pending(meeting_id: str, final: bool = False) -> int:
    """Transcribe the audio received since the last committed segment and store
    the new segments. Returns how many were added."""
    state = _state(meeting_id)
    src = live_path(meeting_id)
    wav = src.with_name("live_slice.wav")

    with state.lock:
        if not src.exists():
            return 0
        db = SessionLocal()
        try:
            if state.committed_until is None:
                last_end = db.query(func.max(models.TranscriptSegment.end_time))\
                             .filter(models.TranscriptSegment.meeting_id == meeting_id).scalar()
                state.committed_until = float(last_end or 0.0)
            start = state.committed_until

            if not extract_audio(str(src), str(wav), start=start):
                raise RuntimeError("could not extract audio from the live recording")
            available = _probe_duration(str(wav))
            if available < 0.5 or (not final and available < MIN_NEW_SECONDS):
                return 0

            meeting = db.get(models.Meeting, meeting_id)
            names = ", ".join(n for n in [meeting.host_name, meeting.participants] if n) if meeting else ""
            segments = _run_whisper(str(wav), STT_MODEL_SIZE, LIVE_CPU_THREADS,
                                    STT_BEAM_SIZE, STT_WORD_TIMESTAMPS, use_vad=True, names=names)

            if final or available >= MAX_PENDING_SECONDS:
                keep, until = segments, available
            else:
                keep = [s for s in segments if s["end_time"] <= available - TAIL_GUARD_SECONDS]
                if keep:
                    until = keep[-1]["end_time"]
                elif not segments:
                    until = max(0.0, available - TAIL_GUARD_SECONDS)  # silence so far
                else:
                    until = 0.0  # only an unfinished sentence; wait for the rest

            next_index = db.query(func.count(models.TranscriptSegment.id))\
                           .filter(models.TranscriptSegment.meeting_id == meeting_id).scalar()
            for seg in _shift(keep, start):
                next_index += 1
                db.add(models.TranscriptSegment(
                    meeting_id=meeting_id,
                    segment_index=next_index,
                    start_time=seg["start_time"],
                    end_time=seg["end_time"],
                    text=seg["text"],
                    confidence=seg["confidence"],
                    words_json=json.dumps(seg["words"])
                ))
            db.commit()

            state.committed_until = start + until
            state.error = None
            return len(keep)
        except Exception as e:
            db.rollback()
            state.error = str(e)
            print(f"⚠️ Live transcription ({meeting_id}): {e}")
            return 0
        finally:
            db.close()
            wav.unlink(missing_ok=True)


def status(meeting_id: str) -> dict:
    state = _state(meeting_id)
    return {
        "busy": state.lock.locked() or state.scheduled,
        "transcribed_until": state.committed_until or 0.0,
        "error": state.error,
        "summary": state.summary,
        "summary_busy": state.summary_scheduled,
        "summary_error": state.summary_error,
    }


def forget(meeting_id: str) -> None:
    with _states_lock:
        _states.pop(meeting_id, None)


def touch_heartbeat(meeting_id: str) -> None:
    path = live_path(meeting_id).with_name(HEARTBEAT_FILE)
    path.parent.mkdir(exist_ok=True, parents=True)
    path.touch()


def save_layout(meeting_id: str, channel_layout: str) -> None:
    live_path(meeting_id).with_name(LAYOUT_FILE).write_text(channel_layout or "")


def _last_activity(meeting_id: str) -> float:
    times = [p.stat().st_mtime for p in (live_path(meeting_id), live_path(meeting_id).with_name(HEARTBEAT_FILE))
             if p.exists()]
    return max(times) if times else 0.0


def finalize(db, meeting: models.Meeting, duration_seconds: Optional[int] = None,
             channel_layout: Optional[str] = None) -> int:
    """Turn live.webm into the meeting's recording: transcribe the rest, store it,
    label speakers. Returns the transcript line count."""
    from backend.routers.recordings import store_recording  # avoids an import cycle
    from backend.services import search_service, speaker_service, voice_service

    meeting_id = meeting.id
    src = live_path(meeting_id)
    transcribe_pending(meeting_id, final=True)
    if channel_layout is None:
        layout_file = src.with_name(LAYOUT_FILE)
        channel_layout = layout_file.read_text().strip() if layout_file.exists() else ""

    recording_path = src.with_name("recording.webm")
    src.replace(recording_path)
    store_recording(db, meeting, recording_path, "recording.webm", duration_seconds or 0, channel_layout)
    if not duration_seconds:
        # Browser WEBM files carry no duration; measure the extracted audio.
        wav = recording_path.with_name("audio_extracted.wav")
        measured = int(round(_probe_duration(str(wav)))) if wav.exists() else 0
        meeting.duration_seconds = measured
        rec = db.query(models.Recording).filter(models.Recording.meeting_id == meeting_id).first()
        if rec:
            rec.duration_seconds = measured

    count = db.query(models.TranscriptSegment)\
              .filter(models.TranscriptSegment.meeting_id == meeting_id).count()
    if count:
        meeting.status = "transcribed"
    db.commit()
    for leftover in (HEARTBEAT_FILE, LAYOUT_FILE):
        src.with_name(leftover).unlink(missing_ok=True)
    forget(meeting_id)
    if count:
        speaker_service.label_speakers(db, meeting_id)
        voice_service.identify_in_background(meeting_id)
        search_service.index_meeting_in_background(meeting_id)
    return count


# A stretch this long with audio but no transcript line is reported as a gap.
GAP_SECONDS = 45.0


def coverage(db, meeting_id: str) -> dict:
    """How much of the saved audio the live transcript covers. The live passes
    can skip speech they took for silence (quiet call audio, a cut at a slice
    boundary), so long stretches without any line are listed as gaps."""
    rec = db.query(models.Recording).filter(models.Recording.meeting_id == meeting_id).first()
    audio = next((p for p in ((rec.audio_path, rec.file_path) if rec else ())
                  if p and os.path.exists(p)), None)
    audio_seconds = round(_probe_duration(audio), 1) if audio else 0.0
    spans = db.query(models.TranscriptSegment.start_time, models.TranscriptSegment.end_time)\
              .filter(models.TranscriptSegment.meeting_id == meeting_id)\
              .order_by(models.TranscriptSegment.start_time).all()
    gaps, cursor = [], 0.0
    for start, end in [*spans, (audio_seconds, audio_seconds)]:
        if start - cursor >= GAP_SECONDS:
            gaps.append([round(cursor, 1), round(start, 1)])
        cursor = max(cursor, end)
    return {"audio_seconds": audio_seconds, "gaps": gaps}


def recover_abandoned() -> int:
    """Finish recordings whose browser went away mid-meeting."""
    import time
    recovered = 0
    now = time.time()
    for src in MEETINGS_STORAGE_DIR.glob(f"*/{LIVE_FILE}"):
        meeting_id = src.parent.name
        state = _states.get(meeting_id)
        if (state and (state.lock.locked() or state.scheduled)) or now - _last_activity(meeting_id) < ABANDONED_AFTER_SECONDS:
            continue
        db = SessionLocal()
        try:
            meeting = db.get(models.Meeting, meeting_id)
            if not meeting:
                continue
            count = finalize(db, meeting)
            note = "Recovered after the recording was interrupted."
            meeting.description = f"{meeting.description} · {note}" if meeting.description else note
            db.commit()
            recovered += 1
            print(f"🛟 Recovered interrupted recording {meeting_id} ({count} transcript lines)")
        except Exception as e:
            print(f"⚠️ Could not recover {meeting_id}: {e}")
        finally:
            db.close()
    return recovered


def start_recovery_sweeper(interval_seconds: int = 120) -> None:
    def loop():
        import time
        while True:
            try:
                recover_abandoned()
            except Exception as e:
                print(f"⚠️ Recovery sweep failed: {e}")
            time.sleep(interval_seconds)
    threading.Thread(target=loop, daemon=True, name="live-recovery").start()
