"""Rio, the voice assistant: chat with tools, local speech-to-text, history and memory."""
import os
import re
import shutil
import tempfile
import threading
from typing import Optional

from fastapi import APIRouter, Depends, File, HTTPException, Response, UploadFile, WebSocket, WebSocketDisconnect
from pydantic import BaseModel
from starlette.concurrency import run_in_threadpool
from sqlalchemy.orm import Session

from backend import models
from backend.config import RIO_MODEL, RIO_STT_BEAM_SIZE, RIO_STT_MODEL, RIO_STT_THREADS
from backend.database import get_db, SessionLocal
from backend.routers.streaming import ndjson_response
from backend.services import audio_service, llm, rio_service, stt_service, tts_service, wake_service

router = APIRouter(prefix="/api/rio", tags=["rio"])

# Whisper invents these on silence or noise; never treat them as a question.
WHISPER_PHANTOMS = {
    "", "you", "thank you", "thanks for watching", "bye", "thank you for watching", "okay",
    "we will be back in a minute", "we will be back in a few minutes", "see you in the next video",
    "ill see you in the next video", "so ill see you in the next video", "please subscribe",
    "thank you so much for watching",
}
_stt_lock = threading.Lock()


class RioChatRequest(BaseModel):
    text: str
    conversation_id: Optional[str] = None
    model_name: Optional[str] = None
    now: Optional[str] = None  # the user's local date and time, as they would say it
    voice: bool = False  # stream Rio's spoken answer as audio events
    rate: float = 1.0  # speaking speed


class RioSpeakRequest(BaseModel):
    text: str
    rate: float = 1.0


class RioMemoryCreate(BaseModel):
    fact: str


@router.get("/config")
def config():
    return {"model": RIO_MODEL, "stt_model": RIO_STT_MODEL, "wake_word": wake_service.available(),
            "voice": tts_service.available()}


@router.websocket("/wake")
async def wake(ws: WebSocket):
    """Stream the microphone here (16 kHz mono int16, binary frames) while Rio
    waits for its name; replies {"type": "wake"} each time "Hey Rio" is heard."""
    await ws.accept()
    if not wake_service.available():
        await ws.send_json({"type": "error", "detail": "Wake word model is not installed."})
        await ws.close()
        return
    listener = await run_in_threadpool(wake_service.WakeListener)
    try:
        while True:
            chunk = await ws.receive_bytes()
            heard = await run_in_threadpool(listener.feed, chunk)
            if heard:
                await ws.send_json({"type": "wake", "keyword": heard})
    except WebSocketDisconnect:
        pass


@router.post("/warmup", status_code=202)
def warmup():
    """Load the Whisper and Ollama models before the first question, which would
    otherwise wait several seconds for them."""
    def load():
        try:
            if tts_service.available():
                tts_service.synth("Hi.")
            stt_service._get_model(RIO_STT_MODEL, RIO_STT_THREADS)
            llm.chat([{"role": "user", "content": "hi"}], RIO_MODEL, num_predict=1)
        except Exception as e:
            print(f"Rio warm-up note: {e}")
    threading.Thread(target=load, daemon=True).start()
    return {"ok": True}


@router.post("/chat")
def chat(req: RioChatRequest):
    text = req.text.strip()
    if not text:
        raise HTTPException(status_code=400, detail="Say something first.")
    try:
        model = llm.check_model(req.model_name or RIO_MODEL)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))

    def events():
        session = SessionLocal()
        try:
            yield from rio_service.answer(session, req.conversation_id, text, model, req.now)
        finally:
            session.close()

    if req.voice and tts_service.available():
        return ndjson_response(tts_service.with_speech(events(), req.rate))
    return ndjson_response(events())


@router.post("/speak")
def speak(req: RioSpeakRequest):
    """One phrase in Rio's voice, as WAV (timer alerts, "didn't catch that")."""
    if not tts_service.available():
        raise HTTPException(status_code=404, detail="Rio's voice is not installed.")
    if not req.text.strip():
        raise HTTPException(status_code=400, detail="Nothing to say.")
    return Response(tts_service.wav_bytes(req.text, req.rate), media_type="audio/wav")


@router.post("/transcribe")
def transcribe(file: UploadFile = File(...), db: Session = Depends(get_db)):
    """Transcribe one short spoken question with the local Whisper model."""
    tmp_dir = tempfile.mkdtemp(prefix="rio_stt_")
    try:
        src = os.path.join(tmp_dir, "clip")
        wav = os.path.join(tmp_dir, "clip.wav")
        with open(src, "wb") as f:
            shutil.copyfileobj(file.file, f)
        if not audio_service.to_wav16k(src, wav):
            raise HTTPException(status_code=400, detail="Could not read the audio clip.")
        prompt = rio_service.speech_prompt(db)
        # One Whisper instance is shared; parallel decodes would only slow each other down.
        with _stt_lock:
            result = stt_service.transcribe_utterance(wav, RIO_STT_MODEL, RIO_STT_THREADS, RIO_STT_BEAM_SIZE, prompt)
        if re.sub(r"[^\w ]", "", result["text"].lower()).strip() in WHISPER_PHANTOMS:
            result = {"text": "", "confidence": 0.0, "unclear": False}
        return result
    finally:
        shutil.rmtree(tmp_dir, ignore_errors=True)


@router.get("/conversations")
def list_conversations(limit: int = 30, db: Session = Depends(get_db)):
    rows = db.query(models.RioConversation).order_by(models.RioConversation.updated_at.desc()).limit(limit)
    return [{"id": c.id, "title": c.title, "updated_at": c.updated_at} for c in rows]


@router.get("/conversations/{conversation_id}")
def get_conversation(conversation_id: str, db: Session = Depends(get_db)):
    conversation = db.get(models.RioConversation, conversation_id)
    if not conversation:
        raise HTTPException(status_code=404, detail="Conversation not found")
    return {
        "id": conversation.id,
        "title": conversation.title,
        "messages": [{"id": m.id, "role": m.role, "content": m.content,
                      "tools": [t for t in (m.tools or "").split(",") if t], "created_at": m.created_at}
                     for m in conversation.messages],
    }


@router.delete("/conversations/{conversation_id}", status_code=204)
def delete_conversation(conversation_id: str, db: Session = Depends(get_db)):
    conversation = db.get(models.RioConversation, conversation_id)
    if conversation:
        db.delete(conversation)
        db.commit()


@router.get("/memory")
def list_memory(db: Session = Depends(get_db)):
    return [{"id": m.id, "fact": m.fact, "created_at": m.created_at}
            for m in db.query(models.RioMemory).order_by(models.RioMemory.created_at)]


@router.post("/memory")
def add_memory(req: RioMemoryCreate, db: Session = Depends(get_db)):
    if not req.fact.strip():
        raise HTTPException(status_code=400, detail="The fact is empty.")
    memory = models.RioMemory(fact=req.fact.strip())
    db.add(memory)
    db.commit()
    return {"id": memory.id, "fact": memory.fact, "created_at": memory.created_at}


@router.delete("/memory/{memory_id}", status_code=204)
def delete_memory(memory_id: str, db: Session = Depends(get_db)):
    memory = db.get(models.RioMemory, memory_id)
    if memory:
        db.delete(memory)
        db.commit()
