from sqlalchemy import create_engine, inspect, text
from sqlalchemy.orm import sessionmaker, declarative_base
from backend.config import DATABASE_URL

engine = create_engine(
    DATABASE_URL, connect_args={"check_same_thread": False}
)
SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)
Base = declarative_base()

def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


def add_missing_columns():
    """create_all() never alters existing tables; add columns introduced after a
    table was first created. SQLite supports ADD COLUMN for nullable columns."""
    added_later = {
        "transcript_segments": {"original_text": "TEXT", "original_words_json": "TEXT", "speaker": "VARCHAR",
                                "voice_speaker_id": "VARCHAR"},
        "action_items": {"source": "VARCHAR DEFAULT 'ai'", "due_on": "VARCHAR", "ai_key": "VARCHAR"},
        "meetings": {"host_name": "VARCHAR DEFAULT ''", "participants": "TEXT DEFAULT ''", "deleted_at": "DATETIME"},
        "moms": {"edited": "BOOLEAN DEFAULT 0", "template": "VARCHAR DEFAULT 'general'"},
        "recordings": {"channel_layout": "VARCHAR DEFAULT ''"},
    }
    inspector = inspect(engine)
    with engine.begin() as conn:
        for table, columns in added_later.items():
            if not inspector.has_table(table):
                continue
            existing = {c["name"] for c in inspector.get_columns(table)}
            for name, sql_type in columns.items():
                if name not in existing:
                    conn.execute(text(f"ALTER TABLE {table} ADD COLUMN {name} {sql_type}"))
