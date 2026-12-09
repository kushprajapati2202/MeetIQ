import json
import uuid
from datetime import datetime
from sqlalchemy import Column, String, Float, Integer, ForeignKey, Text, DateTime, LargeBinary, Boolean
from sqlalchemy.orm import relationship
from backend.database import Base

def generate_uuid():
    return str(uuid.uuid4())

class Meeting(Base):
    __tablename__ = "meetings"

    id = Column(String, primary_key=True, default=generate_uuid)
    title = Column(String, nullable=False)
    meeting_date = Column(String, default="")
    description = Column(Text, default="")
    duration_seconds = Column(Integer, default=0)
    status = Column(String, default="created")  # created, recording, transcribed, analyzed, completed
    created_at = Column(DateTime, default=datetime.utcnow)
    # Who recorded the meeting ("me" in the transcript) and who else took part.
    host_name = Column(String, default="")
    participants = Column(Text, default="")  # comma-separated names
    # Set when the meeting is moved to the trash; purged after TRASH_RETENTION_DAYS.
    deleted_at = Column(DateTime, nullable=True, index=True)

    recordings = relationship("Recording", back_populates="meeting", cascade="all, delete-orphan")
    transcript_segments = relationship("TranscriptSegment", back_populates="meeting", cascade="all, delete-orphan")
    moms = relationship("MOM", back_populates="meeting", cascade="all, delete-orphan")
    mom_versions = relationship("MOMVersion", cascade="all, delete-orphan")
    jobs = relationship("Job", cascade="all, delete-orphan")
    action_items = relationship("ActionItem", back_populates="meeting", cascade="all, delete-orphan",
                                order_by="ActionItem.position")
    insight = relationship("MeetingInsight", back_populates="meeting", uselist=False,
                           cascade="all, delete-orphan")
    chunks = relationship("TranscriptChunk", cascade="all, delete-orphan")
    slides = relationship("SlideFrame", cascade="all, delete-orphan", order_by="SlideFrame.time_seconds")
    notes = relationship("MeetingNote", cascade="all, delete-orphan", order_by="MeetingNote.time_seconds")
    voice_speakers = relationship("MeetingSpeaker", cascade="all, delete-orphan")

    @property
    def tags(self):
        if not self.insight or not self.insight.tags_json:
            return []
        try:
            return json.loads(self.insight.tags_json)
        except ValueError:
            return []


class Recording(Base):
    __tablename__ = "recordings"

    id = Column(String, primary_key=True, default=generate_uuid)
    meeting_id = Column(String, ForeignKey("meetings.id"), nullable=False)
    file_name = Column(String, nullable=False)
    file_type = Column(String, default="webm")
    file_size = Column(Integer, default=0)
    file_path = Column(String, nullable=False)
    audio_path = Column(String, default="")
    duration_seconds = Column(Integer, default=0)
    # "dual": the recorder put the microphone on the left channel and the call
    # audio on the right, which is what lets lines be labelled by speaker.
    channel_layout = Column(String, default="")
    created_at = Column(DateTime, default=datetime.utcnow)

    meeting = relationship("Meeting", back_populates="recordings")


class TranscriptSegment(Base):
    __tablename__ = "transcript_segments"

    id = Column(String, primary_key=True, default=generate_uuid)
    meeting_id = Column(String, ForeignKey("meetings.id"), nullable=False)
    segment_index = Column(Integer, nullable=False)
    start_time = Column(Float, nullable=False)
    end_time = Column(Float, nullable=False)
    text = Column(Text, nullable=False)
    confidence = Column(Float, default=1.0)
    words_json = Column(Text, default="[]")
    # Set by the AI transcript clean-up, so it can be reverted. NULL = never cleaned.
    original_text = Column(Text, nullable=True)
    original_words_json = Column(Text, nullable=True)
    speaker = Column(String, nullable=True)  # "me", "them" or NULL (unknown / both)
    voice_speaker_id = Column(String, nullable=True, index=True)  # MeetingSpeaker (voice recognition)

    meeting = relationship("Meeting", back_populates="transcript_segments")


class MOM(Base):
    __tablename__ = "moms"

    id = Column(String, primary_key=True, default=generate_uuid)
    meeting_id = Column(String, ForeignKey("meetings.id"), nullable=False)
    markdown_content = Column(Text, nullable=False, default="")
    model_used = Column(String, default="llama3.2")
    status = Column(String, default="draft")  # draft, approved
    edited = Column(Boolean, default=False)  # changed by hand since it was generated
    template = Column(String, default="general")
    created_at = Column(DateTime, default=datetime.utcnow)
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)

    meeting = relationship("Meeting", back_populates="moms")


class MOMVersion(Base):
    """An earlier state of a meeting's minutes, kept whenever they are
    regenerated, edited or restored so no version is ever lost."""
    __tablename__ = "mom_versions"

    id = Column(String, primary_key=True, default=generate_uuid)
    meeting_id = Column(String, ForeignKey("meetings.id"), nullable=False, index=True)
    markdown_content = Column(Text, nullable=False, default="")
    model_used = Column(String, default="")
    status = Column(String, default="draft")
    edited = Column(Boolean, default=False)
    template = Column(String, default="general")
    reason = Column(String, default="")  # regenerated, edited, restored: what replaced it
    created_at = Column(DateTime, default=datetime.utcnow)  # when this version was written
    replaced_at = Column(DateTime, default=datetime.utcnow)


class Job(Base):
    """Long-running work (transcription, minutes) that runs on the server
    independently of the browser tab that started it."""
    __tablename__ = "jobs"

    id = Column(String, primary_key=True, default=generate_uuid)
    meeting_id = Column(String, ForeignKey("meetings.id"), nullable=False, index=True)
    kind = Column(String, nullable=False)  # transcribe, mom
    status = Column(String, default="running")  # running, done, error
    stage = Column(String, default="")
    step = Column(Integer, nullable=True)
    total = Column(Integer, nullable=True)
    partial_text = Column(Text, default="")  # minutes written so far
    error = Column(Text, default="")
    params_json = Column(Text, default="{}")
    created_at = Column(DateTime, default=datetime.utcnow)
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)


class ActionItem(Base):
    """An action item from the minutes, tracked across meetings."""
    __tablename__ = "action_items"

    id = Column(String, primary_key=True, default=generate_uuid)
    meeting_id = Column(String, ForeignKey("meetings.id"), nullable=False, index=True)
    position = Column(Integer, default=0)
    description = Column(Text, nullable=False)
    owner = Column(String, default="")
    due_date = Column(String, default="")
    priority = Column(String, default="Medium")  # High, Medium, Low
    timestamp_seconds = Column(Float, nullable=True)  # where it came up in the recording
    due_on = Column(String, nullable=True, index=True)  # due_date resolved to YYYY-MM-DD, when possible
    status = Column(String, default="open")  # open, done
    # ai: from the minutes, replaced on refresh; edited: from the minutes, then
    # changed by hand, so kept; manual: added by hand.
    source = Column(String, default="ai")
    ai_key = Column(String, nullable=True)  # the minutes' wording of an edited item, so it isn't re-added
    created_at = Column(DateTime, default=datetime.utcnow)
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)

    meeting = relationship("Meeting", back_populates="action_items")


class MeetingInsight(Base):
    """AI-derived metadata: tags, a suggested title and timestamped chapters."""
    __tablename__ = "meeting_insights"

    meeting_id = Column(String, ForeignKey("meetings.id"), primary_key=True)
    suggested_title = Column(String, default="")
    tags_json = Column(Text, default="[]")
    chapters_json = Column(Text, default="[]")  # [{"start": seconds, "title": str}]
    model_used = Column(String, default="")
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)

    meeting = relationship("Meeting", back_populates="insight")


class TranscriptChunk(Base):
    """A ~1 minute window of transcript with its embedding, for semantic search."""
    __tablename__ = "transcript_chunks"

    id = Column(String, primary_key=True, default=generate_uuid)
    meeting_id = Column(String, ForeignKey("meetings.id"), nullable=False, index=True)
    start_time = Column(Float, nullable=False)
    end_time = Column(Float, nullable=False)
    text = Column(Text, nullable=False)
    embedding = Column(LargeBinary, nullable=True)  # float32 array; NULL = keyword search only
    embed_model = Column(String, default="")


class SlideFrame(Base):
    """A screen-share frame taken from a video recording, read by a vision model."""
    __tablename__ = "slide_frames"

    id = Column(String, primary_key=True, default=generate_uuid)
    meeting_id = Column(String, ForeignKey("meetings.id"), nullable=False, index=True)
    time_seconds = Column(Float, nullable=False)
    image_name = Column(String, nullable=False)  # file in archive_meetings/<id>/frames/
    description = Column(Text, default="")
    status = Column(String, default="pending")  # pending, done, empty, duplicate, error
    model_used = Column(String, default="")


class MeetingNote(Base):
    """A moment marked (optionally with a note) while recording."""
    __tablename__ = "meeting_notes"

    id = Column(String, primary_key=True, default=generate_uuid)
    meeting_id = Column(String, ForeignKey("meetings.id"), nullable=False, index=True)
    time_seconds = Column(Float, nullable=False)
    text = Column(Text, default="")
    created_at = Column(DateTime, default=datetime.utcnow)


class Person(Base):
    """Someone in the voice library, recognised by their voiceprint."""
    __tablename__ = "people"

    id = Column(String, primary_key=True, default=generate_uuid)
    name = Column(String, nullable=False, unique=True)
    created_at = Column(DateTime, default=datetime.utcnow)

    samples = relationship("VoiceSample", back_populates="person", cascade="all, delete-orphan")


class VoiceSample(Base):
    """One meeting's worth of someone's voice (the average voiceprint of their
    lines in that meeting). A person's voiceprint is the weighted mean of these."""
    __tablename__ = "voice_samples"

    id = Column(String, primary_key=True, default=generate_uuid)
    person_id = Column(String, ForeignKey("people.id"), nullable=False, index=True)
    meeting_id = Column(String, nullable=True, index=True)  # kept if the meeting is deleted
    embedding = Column(LargeBinary, nullable=False)  # float32, L2-normalised
    seconds = Column(Float, default=0.0)
    created_at = Column(DateTime, default=datetime.utcnow)

    person = relationship("Person", back_populates="samples")


class MeetingSpeaker(Base):
    """A distinct voice found in one meeting, named or not."""
    __tablename__ = "meeting_speakers"

    id = Column(String, primary_key=True, default=generate_uuid)
    meeting_id = Column(String, ForeignKey("meetings.id"), nullable=False, index=True)
    label_index = Column(Integer, nullable=False)  # "Speaker N"
    person_id = Column(String, ForeignKey("people.id"), nullable=True)
    match_score = Column(Float, nullable=True)  # similarity to the person when matched automatically
    confirmed = Column(Integer, default=0)  # 1 = named or confirmed by the user
    suggested_person_id = Column(String, ForeignKey("people.id"), nullable=True)  # a close-but-unsure match
    suggested_score = Column(Float, nullable=True)
    rejected_person_id = Column(String, nullable=True)  # user said "this isn't them"; don't auto-match again
    centroid = Column(LargeBinary, nullable=False)
    seconds = Column(Float, default=0.0)
    line_count = Column(Integer, default=0)
    sample_start = Column(Float, default=0.0)  # a clear clip of this voice, for the play button
    sample_end = Column(Float, default=0.0)
    channel = Column(String, default="mix")  # left (mic), right (call) or mix
    created_at = Column(DateTime, default=datetime.utcnow)

    person = relationship("Person", foreign_keys=[person_id])
    suggested_person = relationship("Person", foreign_keys=[suggested_person_id])


class RioConversation(Base):
    """One conversation with Rio, the voice assistant."""
    __tablename__ = "rio_conversations"

    id = Column(String, primary_key=True, default=generate_uuid)
    title = Column(String, default="")
    created_at = Column(DateTime, default=datetime.utcnow)
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)

    messages = relationship("RioMessage", cascade="all, delete-orphan", order_by="RioMessage.created_at")


class RioMessage(Base):
    __tablename__ = "rio_messages"

    id = Column(String, primary_key=True, default=generate_uuid)
    conversation_id = Column(String, ForeignKey("rio_conversations.id"), nullable=False, index=True)
    role = Column(String, nullable=False)  # user, assistant
    content = Column(Text, default="")
    tools = Column(String, default="")  # comma-separated tools used for this answer
    created_at = Column(DateTime, default=datetime.utcnow)


class RioMemory(Base):
    """A long-term fact Rio was asked to remember ("my name is ...")."""
    __tablename__ = "rio_memories"

    id = Column(String, primary_key=True, default=generate_uuid)
    fact = Column(Text, nullable=False)
    created_at = Column(DateTime, default=datetime.utcnow)
