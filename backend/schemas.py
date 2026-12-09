from pydantic import BaseModel
from typing import List, Optional
from datetime import datetime

class MeetingCreate(BaseModel):
    title: str
    meeting_date: Optional[str] = ""
    description: Optional[str] = ""
    host_name: Optional[str] = ""
    participants: Optional[str] = ""

class MeetingResponse(BaseModel):
    id: str
    title: str
    meeting_date: str
    description: str
    duration_seconds: int
    status: str
    created_at: datetime
    tags: List[str] = []
    host_name: Optional[str] = ""
    participants: Optional[str] = ""
    people: List[str] = []  # host, participants and people recognised by voice
    class Config:
        from_attributes = True

class MeetingUpdate(BaseModel):
    title: Optional[str] = None
    meeting_date: Optional[str] = None
    description: Optional[str] = None
    host_name: Optional[str] = None
    participants: Optional[str] = None

class TranscriptSegmentResponse(BaseModel):
    id: str
    segment_index: int
    start_time: float
    end_time: float
    text: str
    confidence: float
    words: Optional[List[dict]] = []
    cleaned: bool = False
    speaker: Optional[str] = None
    voice_speaker_id: Optional[str] = None
    speaker_name: Optional[str] = None
    class Config:
        from_attributes = True

class MOMUpdate(BaseModel):
    markdown_content: str

class MOMResponse(BaseModel):
    id: str
    meeting_id: str
    markdown_content: str
    model_used: str
    status: str
    edited: Optional[bool] = False
    template: Optional[str] = "general"
    created_at: datetime
    updated_at: Optional[datetime] = None
    class Config:
        from_attributes = True

class MOMVersionSummary(BaseModel):
    id: str
    model_used: Optional[str] = ""
    status: Optional[str] = "draft"
    edited: Optional[bool] = False
    template: Optional[str] = "general"
    reason: Optional[str] = ""
    created_at: Optional[datetime] = None
    replaced_at: Optional[datetime] = None
    length: int = 0
    class Config:
        from_attributes = True

class MOMVersionResponse(MOMVersionSummary):
    markdown_content: str

class AnalyzeRequest(BaseModel):
    model_name: Optional[str] = None
    template: Optional[str] = None

class TranscribeRequest(BaseModel):
    minutes: bool = False  # write the minutes right after
    model_name: Optional[str] = None
    template: Optional[str] = None

class BulkDeleteRequest(BaseModel):
    meeting_ids: List[str]

class FolderImportRequest(BaseModel):
    file_name: str
    title: Optional[str] = ""
    meeting_date: Optional[str] = ""


class ActionItemResponse(BaseModel):
    id: str
    meeting_id: str
    position: int
    description: str
    owner: str
    due_date: str
    priority: str
    timestamp_seconds: Optional[float] = None
    due_on: Optional[str] = None
    status: str
    source: str = "ai"
    created_at: datetime
    class Config:
        from_attributes = True

class ActionItemWithMeeting(ActionItemResponse):
    meeting_title: str = ""
    meeting_date: str = ""

class ActionItemCreate(BaseModel):
    description: str
    owner: Optional[str] = ""
    due_date: Optional[str] = ""
    priority: Optional[str] = "Medium"

class ActionItemUpdate(BaseModel):
    description: Optional[str] = None
    owner: Optional[str] = None
    due_date: Optional[str] = None
    priority: Optional[str] = None
    status: Optional[str] = None
    due_on: Optional[str] = None  # YYYY-MM-DD picked in the UI; "" clears the due date

class ChatMessage(BaseModel):
    role: str
    content: str

class ChatRequest(BaseModel):
    messages: List[ChatMessage]
    model_name: Optional[str] = None

class AskRequest(BaseModel):
    question: str
    model_name: Optional[str] = None

class ComposeRequest(BaseModel):
    kind: str  # email, translate
    language: Optional[str] = ""
    recipients: Optional[str] = ""
    model_name: Optional[str] = None

class GlossaryUpdate(BaseModel):
    terms: List[str]

class SlidesAnalyzeRequest(BaseModel):
    model_name: Optional[str] = None


class NoteCreate(BaseModel):
    time_seconds: float
    text: Optional[str] = ""

class NoteResponse(BaseModel):
    id: str
    meeting_id: str
    time_seconds: float
    text: str
    class Config:
        from_attributes = True
