"""
Speaker labels from a dual-channel recording.

The recorder puts the microphone on the left channel and the call audio on the
right. For each transcript line, whichever channel is clearly louder over that
line's time span tells who was speaking: "me" (the person recording) or "them"
(everyone on the call). Lines where both are similar (cross-talk, or call audio
leaking into the mic without headphones) stay unlabelled rather than guessed.
"""
import subprocess
from pathlib import Path
from typing import List, Optional

import numpy as np
from sqlalchemy.orm import Session

from backend import models
from backend.services.audio_service import get_ffmpeg_path

SAMPLE_RATE = 4000     # plenty to compare loudness, and keeps an hour to ~57 MB
DOMINANCE_DB = 6.0     # one side must be this much louder to be labelled
SILENCE_RMS = 60.0     # int16 RMS below which a channel counts as silent


def _channel_rms_track(path: str) -> Optional[np.ndarray]:
    """Decode to stereo int16 and return an (N, 2) array, or None if the file
    isn't stereo."""
    cmd = [get_ffmpeg_path(), "-v", "error", "-i", path, "-vn",
           "-ac", "2", "-ar", str(SAMPLE_RATE), "-f", "s16le", "-acodec", "pcm_s16le", "-"]
    res = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    if res.returncode != 0 or not res.stdout:
        print(f"⚠️ Speaker labelling could not decode {path}: {res.stderr[-300:]!r}")
        return None
    samples = np.frombuffer(res.stdout, dtype=np.int16)
    return samples[: len(samples) // 2 * 2].reshape(-1, 2).astype(np.float32)


def label_segment(pcm: np.ndarray, start: float, end: float) -> Optional[str]:
    a, b = int(start * SAMPLE_RATE), int(end * SAMPLE_RATE)
    window = pcm[max(0, a):max(a + 1, b)]
    if len(window) == 0:
        return None
    rms = np.sqrt(np.mean(window ** 2, axis=0))
    left, right = float(rms[0]), float(rms[1])
    if max(left, right) < SILENCE_RMS:
        return None
    ratio_db = 20 * np.log10((left + 1e-6) / (right + 1e-6))
    if ratio_db >= DOMINANCE_DB:
        return "me"
    if ratio_db <= -DOMINANCE_DB:
        return "them"
    return None


def label_speakers(db: Session, meeting_id: str) -> int:
    """Label the meeting's transcript lines. Returns how many got a label.
    Only runs for recordings made with the dual-channel recorder."""
    rec = db.query(models.Recording).filter(models.Recording.meeting_id == meeting_id).first()
    if not rec or rec.channel_layout != "dual" or not Path(rec.file_path).is_file():
        return 0
    pcm = _channel_rms_track(rec.file_path)
    if pcm is None:
        return 0
    segments: List[models.TranscriptSegment] = db.query(models.TranscriptSegment)\
        .filter(models.TranscriptSegment.meeting_id == meeting_id).all()
    labelled = 0
    for seg in segments:
        seg.speaker = label_segment(pcm, seg.start_time, seg.end_time)
        labelled += seg.speaker is not None
    db.commit()
    print(f"🗣️ Labelled {labelled}/{len(segments)} lines by speaker ({meeting_id})")
    return labelled


def speaker_names(meeting: Optional[models.Meeting]) -> dict:
    """Display names for the labels, used in prompts."""
    me = (meeting.host_name if meeting else "") or "Me (the person who recorded)"
    others = (meeting.participants if meeting else "") or ""
    them = f"Others on the call ({others})" if others else "Others on the call"
    return {"me": me, "them": them}
