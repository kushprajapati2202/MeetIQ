"""Remove the extracted WAV of finished meetings to save disk space.

audio_extracted.wav is several times larger than the original recording and is
only a working copy: transcription extracts it again from the original, and
voice clips, voice matching and coverage fall back to the original when it is
gone. Recording.audio_path keeps pointing at it so re-transcribing re-creates it.
"""
import time
from pathlib import Path

from sqlalchemy.orm import Session

from backend import models
from backend.config import AUDIO_CACHE_DAYS
from backend.services import job_service

WAV_NAME = "audio_extracted.wav"


def _busy(meeting_id: str) -> bool:
    if job_service.running_job(meeting_id):
        return True
    try:
        from backend.services import voice_service
        return voice_service.is_busy(meeting_id)
    except ImportError:  # transcript-only install
        return False


def prune(db: Session, days: int = AUDIO_CACHE_DAYS) -> int:
    """Delete WAV copies older than `days` for transcribed meetings whose original
    recording is still there. Returns the bytes freed."""
    if days <= 0:
        return 0
    cutoff = time.time() - days * 86400
    freed = 0
    for rec in db.query(models.Recording).all():
        wav = Path(rec.audio_path or "")
        original = Path(rec.file_path or "")
        if wav.name != WAV_NAME or not wav.is_file() or not original.is_file() or wav == original:
            continue
        if wav.stat().st_mtime > cutoff or _busy(rec.meeting_id):
            continue
        has_transcript = db.query(models.TranscriptSegment.id)\
                           .filter(models.TranscriptSegment.meeting_id == rec.meeting_id).first()
        if not has_transcript:
            continue
        size = wav.stat().st_size
        try:
            wav.unlink()
            freed += size
        except OSError as e:
            print(f"⚠️ Could not remove {wav}: {e}")
    if freed:
        print(f"🧹 Removed cached meeting audio, freed {freed / 1e6:.0f} MB")
    return freed
