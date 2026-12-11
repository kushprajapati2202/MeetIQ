import os
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent


def _load_dotenv(path: Path) -> None:
    """Load KEY=VALUE lines. Existing environment variables win."""
    if not path.is_file():
        return
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip()
        if not key or key in os.environ:
            continue
        os.environ[key] = value.strip().strip('"').strip("'")


_load_dotenv(BASE_DIR / ".env")

# The app was called SmartMOM: settings under the old SMARTMOM_* names still
# apply when the MEETIQ_* one isn't set.
for _key in [k for k in os.environ if k.startswith("SMARTMOM_")]:
    os.environ.setdefault("MEETIQ_" + _key[len("SMARTMOM_"):], os.environ[_key])

STORAGE_DIR = BASE_DIR / "storage"
STORAGE_DIR.mkdir(exist_ok=True, parents=True)

MEETINGS_STORAGE_DIR = BASE_DIR / "archive_meetings"
MEETINGS_STORAGE_DIR.mkdir(exist_ok=True, parents=True)

# Folder where OBS (or any recorder) saves files. Its media files are listed on
# the Import page and can be converted + transcribed in place, without uploading.
RECORDINGS_WATCH_DIR = Path(os.path.expanduser(os.getenv("RECORDINGS_WATCH_DIR", "~/Downloads")))

DATABASE_URL = os.getenv("DATABASE_URL", f"sqlite:///{BASE_DIR}/ai_mom.db")

def _env_int(name: str, default: int) -> int:
    try:
        return int(os.getenv(name, default))
    except (TypeError, ValueError):
        return default


# Ollama Settings
OLLAMA_HOST = os.getenv("OLLAMA_HOST", "http://localhost:11434")

# llama3.2:latest is the 3B model. The 1B one is noticeably weaker at structured
# minutes. The live running summary (LIVE_SUMMARY=1) uses the same model by
# default, so only one chat model is ever held in RAM; set OLLAMA_LIVE_MODEL to
# llama3.2:1b for a faster summary at the cost of a second loaded model.
DEFAULT_OLLAMA_MODEL = os.getenv("OLLAMA_MODEL", "llama3.2:latest")
OLLAMA_LIVE_MODEL = os.getenv("OLLAMA_LIVE_MODEL", DEFAULT_OLLAMA_MODEL)
OLLAMA_EMBED_MODEL = os.getenv("OLLAMA_EMBED_MODEL", "nomic-embed-text")
OLLAMA_VISION_MODEL = os.getenv("OLLAMA_VISION_MODEL", "gemma3:4b")

# Voice recognition (who is speaking). Runs locally with sherpa-onnx.
VOICE_MODEL_PATH = Path(os.getenv(
    "VOICE_MODEL_PATH", str(STORAGE_DIR / "models" / "wespeaker_en_voxceleb_resnet34_LM.onnx")
))
VOICE_MODEL_URL = ("https://github.com/k2-fsa/sherpa-onnx/releases/download/"
                   "speaker-recongition-models/wespeaker_en_voxceleb_resnet34_LM.onnx")
# Finds where each voice speaks (pyannote segmentation 3.0, int8).
VOICE_SEGMENTATION_PATH = Path(os.getenv(
    "VOICE_SEGMENTATION_PATH",
    str(STORAGE_DIR / "models" / "sherpa-onnx-pyannote-segmentation-3-0" / "model.int8.onnx"),
))
VOICE_SEGMENTATION_URL = ("https://github.com/k2-fsa/sherpa-onnx/releases/download/"
                          "speaker-segmentation-models/sherpa-onnx-pyannote-segmentation-3-0.tar.bz2")
VOICE_THREADS = _env_int("VOICE_THREADS", 8)

# Context window sent with every request. Ollama's own default (4k) silently
# drops the start of long transcripts. Kept constant across calls because a
# different num_ctx makes Ollama reload the model. Longer transcripts than fit
# are summarised in parts (map-reduce), see ollama_service.
OLLAMA_NUM_CTX = _env_int("OLLAMA_NUM_CTX", 8192)
# CPU-only generation of long minutes can take several minutes.
OLLAMA_TIMEOUT = _env_int("OLLAMA_TIMEOUT", 900)

# Edition, chosen by install.sh:
#   full        - everything: minutes, chat, search, voices, Rio (needs Ollama)
#   transcript  - record / import, Whisper transcript and exports only. No Ollama,
#                 no voice models, nothing running in the background after a transcript.
MEETIQ_MODE = "transcript" if os.getenv("MEETIQ_MODE", "full").strip().lower() == "transcript" else "full"
FULL_MODE = MEETIQ_MODE == "full"

# Running summary while a meeting is being recorded live. Off by default so the
# recording machine stays light; LIVE_SUMMARY=1 turns it on.
LIVE_SUMMARY_ENABLED = FULL_MODE and _env_int("LIVE_SUMMARY", 0) == 1
LIVE_SUMMARY_MIN_SECONDS = _env_int("LIVE_SUMMARY_MIN_SECONDS", 60)
# CPU threads for the live transcript while recording. Kept low so the browser
# doing the recording (and the call itself) never competes for CPU.
LIVE_STT_THREADS = max(1, _env_int("LIVE_STT_THREADS", 2))

# Model policy: strictly non-Chinese models. A model is allowed when its family
# (the name before ":") is listed here and it contains no forbidden keyword.
ALLOWED_MODEL_FAMILIES = [
    f.strip() for f in os.getenv(
        "OLLAMA_ALLOWED_FAMILIES",
        "llama3.2,llama3.1,llama3.3,llama3.2-vision,mistral,mistral-nemo,gemma2,gemma3,"
        "phi4,phi4-mini,phi3.5,nomic-embed-text,mxbai-embed-large,all-minilm"
    ).split(",") if f.strip()
]

# Shown in the model picker when Ollama can't be reached.
ALLOWED_MODELS = [
    "llama3.2:latest",
    "llama3.2:1b",
    "llama3.1:8b",
    "gemma3:4b",
    "mistral",
    "phi4",
]

FORBIDDEN_MODEL_KEYWORDS = [
    "qwen", "deepseek", "yi", "glm", "baichuan", "internlm", "hunyuan", "chatglm"
]

def model_family(model_name: str) -> str:
    return model_name.lower().split("/")[-1].split(":")[0]

def is_model_allowed(model_name: str) -> bool:
    name_lower = (model_name or "").lower()
    if not name_lower:
        return False
    for forbidden in FORBIDDEN_MODEL_KEYWORDS:
        if forbidden in name_lower:
            return False
    return model_family(name_lower) in ALLOWED_MODEL_FAMILIES


# ---------------------------------------------------------------------------
# Noise cancellation (applied to the 16kHz WAV that Whisper transcribes)
# ---------------------------------------------------------------------------
# rnnoise: neural speech denoiser (ffmpeg arnndn), best for fans, hum, typing.
# fft:     classic spectral denoiser (ffmpeg afftdn), needs no model file.
# off:     no denoising.
AUDIO_DENOISE = os.getenv("AUDIO_DENOISE", "rnnoise").strip().lower()
AUDIO_DENOISE_MODEL = Path(os.getenv(
    "AUDIO_DENOISE_MODEL", str(BASE_DIR / "backend" / "assets" / "rnnoise" / "sh.rnnn")
))
# 0..1 share of denoised signal. Below 1 keeps a little of the original, which
# avoids the "underwater" artifacts that can cost Whisper words.
try:
    AUDIO_DENOISE_MIX = min(1.0, max(0.0, float(os.getenv("AUDIO_DENOISE_MIX", "0.85"))))
except ValueError:
    AUDIO_DENOISE_MIX = 0.85


# ---------------------------------------------------------------------------
# Whisper STT (speed tuning)
# ---------------------------------------------------------------------------
_CPU_COUNT = os.cpu_count() or 4

STT_MODEL_SIZE = os.getenv("STT_MODEL_SIZE", "small.en")
STT_FALLBACK_MODEL_SIZE = os.getenv("STT_FALLBACK_MODEL_SIZE", "base.en")
STT_COMPUTE_TYPE = os.getenv("STT_COMPUTE_TYPE", "int8")

# Greedy decoding. beam_size=5 costs roughly 2x the time for a marginal accuracy
# gain on clean meeting audio; raise it if you need the extra quality.
STT_BEAM_SIZE = _env_int("STT_BEAM_SIZE", 1)

# Word timestamps drive the click-to-seek transcript in the UI. Set to 0 to skip
# the forced-alignment pass (another ~25-30% faster) if you don't need them.
STT_WORD_TIMESTAMPS = _env_int("STT_WORD_TIMESTAMPS", 1) == 1

# Recordings longer than this are split into chunks and transcribed in parallel.
STT_PARALLEL_MIN_SECONDS = _env_int("STT_PARALLEL_MIN_SECONDS", 240)
STT_CHUNK_SECONDS = _env_int("STT_CHUNK_SECONDS", 420)

# CTranslate2 defaults to only 4 CPU threads regardless of machine size, so both
# of these are set explicitly. workers x threads should stay at or below the
# logical core count; each worker holds its own copy of the model in RAM.
# Two workers by default: each extra one adds a full model copy (~0.5 GB) for a
# small gain on long recordings. Raise STT_WORKERS on a machine with RAM to spare.
_DEFAULT_WORKERS = max(1, min(2, _CPU_COUNT // 2))
STT_WORKERS = _env_int("STT_WORKERS", _DEFAULT_WORKERS)
STT_THREADS_PER_WORKER = _env_int(
    "STT_THREADS_PER_WORKER", max(1, _CPU_COUNT // _DEFAULT_WORKERS)
)


# ---------------------------------------------------------------------------
# Rio, the voice assistant
# ---------------------------------------------------------------------------
# Needs a model with tool calling (llama3.2, llama3.1, mistral-nemo...).
RIO_MODEL = os.getenv("RIO_MODEL", DEFAULT_OLLAMA_MODEL)
# small.en with beam search: on Indian English it makes about half the errors of
# base.en and gets names right, for ~2s per spoken question on CPU.
RIO_STT_MODEL = os.getenv("RIO_STT_MODEL", "small.en")
RIO_STT_BEAM_SIZE = _env_int("RIO_STT_BEAM_SIZE", 5)
# More threads is not faster for one short clip: 14 threads took 3x longer than 7.
RIO_STT_THREADS = _env_int("RIO_STT_THREADS", max(4, min(8, _CPU_COUNT // 2)))
# Messages of the current conversation sent with every question.
RIO_HISTORY_TURNS = _env_int("RIO_HISTORY_TURNS", 12)
# Wake word: sherpa-onnx keyword spotter. Higher score / lower threshold wakes
# more easily (and more often by mistake).
RIO_WAKE_MODEL_DIR = Path(os.getenv(
    "RIO_WAKE_MODEL_DIR", str(STORAGE_DIR / "models" / "sherpa-onnx-kws-zipformer-gigaspeech-3.3M-2024-01-01")
))
RIO_WAKE_MODEL_URL = ("https://github.com/k2-fsa/sherpa-onnx/releases/download/kws-models/"
                      "sherpa-onnx-kws-zipformer-gigaspeech-3.3M-2024-01-01.tar.bz2")
try:
    RIO_WAKE_SCORE = float(os.getenv("RIO_WAKE_SCORE", "2.0"))
    RIO_WAKE_THRESHOLD = float(os.getenv("RIO_WAKE_THRESHOLD", "0.1"))
except ValueError:
    RIO_WAKE_SCORE, RIO_WAKE_THRESHOLD = 2.0, 0.1
# Rio's own voice: a Piper neural voice run by sherpa-onnx, streamed to the
# browser phrase by phrase so it starts talking while the answer is written.
RIO_TTS_MODEL_DIR = Path(os.getenv(
    "RIO_TTS_MODEL_DIR", str(STORAGE_DIR / "models" / "vits-piper-en_US-lessac-medium")
))
RIO_TTS_THREADS = _env_int("RIO_TTS_THREADS", 4)


# ---------------------------------------------------------------------------
# Trash and access
# ---------------------------------------------------------------------------
# Deleted meetings stay restorable this many days before they are removed for good.
TRASH_RETENTION_DAYS = _env_int("TRASH_RETENTION_DAYS", 30)
# audio_extracted.wav (the cleaned 16 kHz copy Whisper reads) is a cache: it is
# made again from the original recording whenever a meeting is re-transcribed.
# Once a meeting has a transcript it is deleted after this many days. 0 keeps it.
AUDIO_CACHE_DAYS = _env_int("AUDIO_CACHE_DAYS", 3)
# When set, every API, recording and file request needs this token (sign-in
# page, then a cookie). Leave empty on a machine only you can reach.
MEETIQ_TOKEN = os.getenv("MEETIQ_TOKEN", "").strip()
# Pages on other origins allowed to call the API from a browser. The app itself
# is served through the Vite proxy on the same origin and doesn't need this.
CORS_ORIGINS = [o.strip() for o in os.getenv(
    "MEETIQ_ORIGINS", "http://localhost:5173,http://127.0.0.1:5173"
).split(",") if o.strip()]


# ---------------------------------------------------------------------------
# Jira (read-only). The feature tracker never sends a write to this site.
# ---------------------------------------------------------------------------
JIRA_BASE_URL = os.getenv("JIRA_BASE_URL", "").strip().rstrip("/")
JIRA_EMAIL = os.getenv("JIRA_EMAIL", "").strip()
JIRA_API_TOKEN = os.getenv("JIRA_API_TOKEN", "").strip()
# Optional. Empty means "use the custom field named Modules".
JIRA_MODULE_FIELD = os.getenv("JIRA_MODULE_FIELD", "").strip()
