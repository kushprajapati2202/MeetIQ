import json
import time

import pytest

from backend import models
from backend.routers import analysis
from backend.services import job_service, insights_service, search_service
from backend.services.llm import LLMError
from tests.conftest import MINUTES


def _events(response):
    return [json.loads(line) for line in response.text.splitlines() if line.strip()]


def _wait_finished(job_id, timeout=10):
    end = time.time() + timeout
    while time.time() < end:
        live = job_service._live.get(job_id)
        if live is None or live.finished:
            return
        time.sleep(0.05)
    raise AssertionError("job did not finish")


def test_job_replays_events_and_saves_progress(db):
    def body():
        yield {"type": "progress", "stage": "Working", "step": 1, "total": 2}
        yield {"type": "token", "text": "Hello "}
        yield {"type": "token", "text": "world"}
    meeting = models.Meeting(title="t")
    db.add(meeting)
    db.commit()
    job_id = job_service.start(meeting.id, "mom", body)
    _wait_finished(job_id)
    events = list(job_service.follow(job_id))
    assert [e["type"] for e in events] == ["job", "progress", "token", "token", "done"]
    db.expire_all()
    job = db.get(models.Job, job_id)
    assert job.status == "done" and job.partial_text == "Hello world" and job.stage == "Working"


def test_job_error_is_reported_and_stored(db):
    def body():
        yield {"type": "progress", "stage": "Working"}
        raise LLMError("Ollama is down")
    meeting = models.Meeting(title="t")
    db.add(meeting)
    db.commit()
    job_id = job_service.start(meeting.id, "mom", body)
    _wait_finished(job_id)
    events = list(job_service.follow(job_id))
    assert events[-1] == {"type": "error", "detail": "Ollama is down"}
    db.expire_all()
    assert db.get(models.Job, job_id).status == "error"


def test_second_start_joins_running_job(db):
    import threading
    release = threading.Event()

    def body():
        release.wait(5)
        yield {"type": "done"}
    meeting = models.Meeting(title="t")
    db.add(meeting)
    db.commit()
    first = job_service.start(meeting.id, "transcribe", body)
    second = job_service.start(meeting.id, "transcribe", body)
    assert first == second
    assert job_service.running_job(meeting.id, "transcribe") == first
    release.set()
    _wait_finished(first)
    assert job_service.running_job(meeting.id) is None


def test_mark_interrupted(db):
    meeting = models.Meeting(title="t")
    db.add(meeting)
    db.flush()
    db.add(models.Job(meeting_id=meeting.id, kind="mom", status="running"))
    db.commit()
    job_service.mark_interrupted()
    db.expire_all()
    job = db.query(models.Job).one()
    assert job.status == "error" and "restarted" in job.error


@pytest.fixture
def fake_ollama(monkeypatch):
    def fake_events(segments, title, model, **kwargs):
        yield {"type": "progress", "stage": "Writing the minutes", "step": 1, "total": 1}
        for piece in MINUTES.split("\n"):
            yield {"type": "token", "text": piece + "\n"}

    def no_insights(*args, **kwargs):
        raise LLMError("no model in tests")

    monkeypatch.setattr(analysis, "generate_mom_events", fake_events)
    monkeypatch.setattr(insights_service, "generate_insights", no_insights)
    monkeypatch.setattr(search_service, "index_meeting_in_background", lambda meeting_id: None)


def test_minutes_stream_runs_as_job_and_saves(client, db, make_meeting, fake_ollama):
    m = make_meeting(segments=[(0, 5, "Manny will replace the keys by Friday.")])
    r = client.post(f"/api/meetings/{m.id}/mom/analyze/stream", json={"model_name": "llama3.2:latest",
                                                                     "template": "client"})
    events = _events(r)
    kinds = [e["type"] for e in events]
    assert kinds[0] == "job" and "mom" in kinds and kinds[-1] == "done"
    assert any(e["type"] == "warning" for e in events)  # chapters failed, minutes still saved
    items = next(e for e in events if e["type"] == "action_items")["items"]
    assert [i["description"] for i in items] == ["Replace the API keys", "Send the report"]
    mom = client.get(f"/api/meetings/{m.id}/mom").json()
    assert mom["template"] == "client" and "Replace the API keys" in mom["markdown_content"]

    jobs = client.get(f"/api/meetings/{m.id}/jobs").json()
    assert jobs[0]["kind"] == "mom" and jobs[0]["status"] == "done"
    replay = _events(client.get(f"/api/jobs/{jobs[0]['id']}/events"))
    assert replay[-1]["type"] == "done"


def test_minutes_without_transcript_is_400(client, make_meeting, fake_ollama):
    m = make_meeting()
    assert client.post(f"/api/meetings/{m.id}/mom/analyze/stream", json={}).status_code == 400


def test_transcription_job_keeps_old_transcript_on_failure(client, db, make_meeting, monkeypatch, tmp_path):
    from backend.routers import transcripts
    audio = tmp_path / "audio.wav"
    audio.write_bytes(b"RIFF")
    m = make_meeting(segments=[(0, 2, "old line")])
    db.add(models.Recording(meeting_id=m.id, file_name="a.wav", file_path=str(audio), audio_path=str(audio)))
    db.commit()

    def broken(*args, **kwargs):
        raise RuntimeError("whisper crashed")
    monkeypatch.setattr(transcripts, "transcribe_audio", broken)
    job_id = client.post(f"/api/meetings/{m.id}/transcript/generate").json()["job_id"]
    events = _events(client.get(f"/api/jobs/{job_id}/events"))
    assert events[-1]["type"] == "error"
    assert [s["text"] for s in client.get(f"/api/meetings/{m.id}/transcript").json()] == ["old line"]


def test_transcription_job_replaces_transcript(client, db, make_meeting, monkeypatch, tmp_path):
    from backend.routers import transcripts
    from backend.services import speaker_service, voice_service
    audio = tmp_path / "audio.wav"
    audio.write_bytes(b"RIFF")
    m = make_meeting(segments=[(0, 2, "old line")])
    db.add(models.Recording(meeting_id=m.id, file_name="a.wav", file_path=str(audio), audio_path=str(audio)))
    db.commit()

    def fake(path, title, names="", on_progress=None):
        on_progress(1, 2)
        on_progress(2, 2)
        return [{"segment_index": 0, "start_time": 0, "end_time": 3, "text": "new line", "words": []}]
    monkeypatch.setattr(transcripts, "transcribe_audio", fake)
    monkeypatch.setattr(speaker_service, "label_speakers", lambda db, mid: 0)
    monkeypatch.setattr(voice_service, "identify_in_background", lambda mid: None)
    monkeypatch.setattr(search_service, "index_meeting_in_background", lambda mid: None)
    job_id = client.post(f"/api/meetings/{m.id}/transcript/generate").json()["job_id"]
    events = _events(client.get(f"/api/jobs/{job_id}/events"))
    assert {"type": "progress", "stage": "Transcribed part 2 of 2", "step": 2, "total": 2} in events
    assert events[-1]["type"] == "done"
    assert [s["text"] for s in client.get(f"/api/meetings/{m.id}/transcript").json()] == ["new line"]


def test_transcription_chains_minutes(client, db, make_meeting, monkeypatch, tmp_path, fake_ollama):
    from backend.routers import transcripts
    from backend.services import speaker_service, voice_service
    audio = tmp_path / "audio.wav"
    audio.write_bytes(b"RIFF")
    m = make_meeting()
    db.add(models.Recording(meeting_id=m.id, file_name="a.wav", file_path=str(audio), audio_path=str(audio)))
    db.commit()
    monkeypatch.setattr(transcripts, "transcribe_audio", lambda *a, **k: [
        {"segment_index": 0, "start_time": 0, "end_time": 3, "text": "Manny will replace the keys.", "words": []}])
    monkeypatch.setattr(speaker_service, "label_speakers", lambda db, mid: 0)
    monkeypatch.setattr(voice_service, "identify_in_background", lambda mid: None)
    job_id = client.post(f"/api/meetings/{m.id}/transcript/generate",
                         json={"minutes": True, "model_name": "llama3.2:latest"}).json()["job_id"]
    events = _events(client.get(f"/api/jobs/{job_id}/events"))
    nxt = next(e for e in events if e["type"] == "next_job")
    assert _events(client.get(f"/api/jobs/{nxt['job_id']}/events"))[-1]["type"] == "done"
    assert "Replace the API keys" in client.get(f"/api/meetings/{m.id}/mom").json()["markdown_content"]
