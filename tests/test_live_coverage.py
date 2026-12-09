import wave

from backend import models
from backend.services import live_service


def _silent_wav(path, seconds):
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(16000)
        w.writeframes(b"\x00\x00" * 16000 * seconds)


def test_coverage_reports_long_untranscribed_stretches(db, make_meeting, tmp_path):
    m = make_meeting(segments=[(0, 20, "hello"), (21, 40, "plan"), (100, 120, "later")])
    wav = tmp_path / "audio_extracted.wav"
    _silent_wav(wav, 200)
    db.add(models.Recording(meeting_id=m.id, file_name="recording.webm", file_path=str(wav), audio_path=str(wav)))
    db.commit()

    report = live_service.coverage(db, m.id)
    assert report["audio_seconds"] == 200.0
    # 40-100 (60 s) and 120-200 (80 s, the end) are gaps; the 1 s pause is not.
    assert report["gaps"] == [[40.0, 100.0], [120.0, 200.0]]


def test_coverage_without_audio(db, make_meeting):
    m = make_meeting(segments=[(0, 5, "hi")])
    assert live_service.coverage(db, m.id) == {"audio_seconds": 0.0, "gaps": []}


def test_transcript_exports(client, make_meeting):
    m = make_meeting(title="Sync", segments=[(1.5, 4.0, "hello all"), (3700, 3702.25, "bye")])
    txt = client.get(f"/api/meetings/{m.id}/export/transcript/txt")
    assert txt.status_code == 200 and "[00:01] hello all" in txt.text and "[1:01:40] bye" in txt.text
    srt = client.get(f"/api/meetings/{m.id}/export/transcript/srt").text
    assert srt.startswith("1\n00:00:01,500 --> 00:00:04,000\nhello all")
    vtt = client.get(f"/api/meetings/{m.id}/export/transcript/vtt").text
    assert vtt.startswith("WEBVTT") and "01:01:40.000 --> 01:01:42.250" in vtt
    for fmt in ("docx", "pdf"):
        assert client.get(f"/api/meetings/{m.id}/export/transcript/{fmt}").status_code == 200
    assert client.get(f"/api/meetings/{m.id}/export/transcript/xls").status_code == 400
