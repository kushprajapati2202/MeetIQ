"""The cleaned WAV is removed once a meeting is transcribed and old enough, and
never while it is still the only copy of the audio or still needed."""
import os
import time

from backend import models
from backend.services import audio_cache


def _recording(db, meeting, tmp_path, age_days=10, original=True):
    folder = tmp_path / meeting.id
    folder.mkdir()
    wav = folder / "audio_extracted.wav"
    wav.write_bytes(b"x" * 1000)
    old = time.time() - age_days * 86400
    os.utime(wav, (old, old))
    src = folder / "recording.webm"
    if original:
        src.write_bytes(b"y")
    db.add(models.Recording(meeting_id=meeting.id, file_name="recording.webm", file_path=str(src), audio_path=str(wav)))
    db.commit()
    return wav


def test_old_wav_of_transcribed_meeting_is_removed(db, make_meeting, tmp_path):
    m = make_meeting(segments=[(0, 1, "hello")])
    wav = _recording(db, m, tmp_path)
    assert audio_cache.prune(db, days=3) == 1000
    assert not wav.exists()
    # The path stays, so re-transcribing extracts it again.
    assert db.query(models.Recording).first().audio_path == str(wav)


def test_wav_is_kept_when_needed(db, make_meeting, tmp_path):
    recent = _recording(db, make_meeting(segments=[(0, 1, "a")]), tmp_path, age_days=1)
    untranscribed = _recording(db, make_meeting(), tmp_path)
    only_copy = _recording(db, make_meeting(segments=[(0, 1, "a")]), tmp_path, original=False)
    assert audio_cache.prune(db, days=3) == 0
    assert recent.exists() and untranscribed.exists() and only_copy.exists()


def test_zero_days_keeps_everything(db, make_meeting, tmp_path):
    wav = _recording(db, make_meeting(segments=[(0, 1, "a")]), tmp_path)
    assert audio_cache.prune(db, days=0) == 0
    assert wav.exists()
