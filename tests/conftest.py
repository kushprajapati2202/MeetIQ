"""Tests run against a throwaway SQLite database, with Ollama and Whisper
replaced by stubs, so they need no running server or models."""
import os
import sys
import tempfile
from pathlib import Path

_DB_DIR = tempfile.mkdtemp(prefix="smartmom-tests-")
os.environ["DATABASE_URL"] = f"sqlite:///{_DB_DIR}/test.db"
os.environ.pop("SMARTMOM_TOKEN", None)
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from backend import models  # noqa: E402
from backend.database import Base, SessionLocal, engine  # noqa: E402


@pytest.fixture(autouse=True)
def clean_db():
    Base.metadata.drop_all(bind=engine)
    Base.metadata.create_all(bind=engine)
    yield


@pytest.fixture
def db():
    session = SessionLocal()
    try:
        yield session
    finally:
        session.close()


@pytest.fixture
def client():
    from backend.main import app
    # No lifespan: the background sweepers aren't wanted in tests.
    return TestClient(app)


@pytest.fixture
def make_meeting(db):
    def make(title="Meeting", meeting_date="2026-09-29", host_name="", participants="", status="analyzed",
             created_at=None, segments=None):
        meeting = models.Meeting(title=title, meeting_date=meeting_date, host_name=host_name,
                                 participants=participants, status=status)
        if created_at:
            meeting.created_at = created_at
        db.add(meeting)
        db.flush()
        for i, (start, end, text) in enumerate(segments or []):
            db.add(models.TranscriptSegment(meeting_id=meeting.id, segment_index=i, start_time=start,
                                            end_time=end, text=text))
        db.commit()
        return meeting
    return make


MINUTES = """# Minutes of Meeting (MOM): Test

## Key Points
1. **Keys**: Manny confirmed the keys will be replaced. *(⏱️ 00:10)*

## Action Items
| # | Action Item | Owner | Due Date | Priority | Timestamp |
|---|-------------|-------|----------|----------|-----------|
| 1 | Replace the API keys | Manny | Friday | High | ⏱️ 00:10 |
| 2 | Send the report | Not specified | Not specified | Low | ⏱️ 00:20 |
"""
