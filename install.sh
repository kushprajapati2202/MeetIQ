#!/usr/bin/env bash
# SmartMOM installer.
#
#   ./install.sh               asks which edition to install
#   ./install.sh --transcript  record / import + Whisper transcript + exports (light)
#   ./install.sh --full        everything: minutes, chat, search, voices, Rio (needs Ollama)
#
# Run it again at any time to switch edition; nothing already downloaded is lost.
set -euo pipefail
cd "$(dirname "$0")"

MODELS_DIR="storage/models"
SHERPA="https://github.com/k2-fsa/sherpa-onnx/releases/download"
WHISPER_MODEL="${STT_MODEL_SIZE:-small.en}"

say()  { printf '\n\033[1m%s\033[0m\n' "$*"; }
warn() { printf '\033[33m⚠ %s\033[0m\n' "$*"; }
die()  { printf '\033[31m✖ %s\033[0m\n' "$*"; exit 1; }

# ------------------------------------------------------------------ edition --
MODE=""
case "${1:-}" in
  --transcript) MODE=transcript ;;
  --full) MODE=full ;;
  "") ;;
  *) die "Unknown option $1 (use --transcript or --full)" ;;
esac

if [ -z "$MODE" ]; then
  cat <<'EOF'

  Which SmartMOM do you want?

    1) Transcript only  - record or import meetings, Whisper transcript with
                          word timing, export to TXT / Word / PDF / subtitles.
                          No Ollama. About 1 GB on disk, light on RAM.

    2) Full             - everything above, plus AI minutes, action items,
                          chat and search across meetings, speaker voices and
                          the Rio voice assistant. Needs Ollama.
                          About 4-8 GB on disk (AI models), 8 GB+ RAM.

EOF
  read -rp "  Choose 1 or 2 [1]: " choice
  case "${choice:-1}" in
    1) MODE=transcript ;;
    2) MODE=full ;;
    *) die "Please answer 1 or 2" ;;
  esac
fi
say "Installing the ${MODE} edition"

# ------------------------------------------------------------ prerequisites --
# Whisper's engine has wheels for Python 3.10-3.13; prefer 3.12, and only a
# Python that can create virtual environments.
PYTHON=""
for p in python3.12 python3.11 python3.13 python3.10 python3; do
  if command -v "$p" >/dev/null \
     && "$p" -c 'import sys, ensurepip; sys.exit(not (3, 10) <= sys.version_info[:2] <= (3, 13))' 2>/dev/null; then
    PYTHON="$p"; break
  fi
done
[ -n "$PYTHON" ] || die "Python 3.10-3.13 with venv is required (e.g. sudo apt install python3.12 python3.12-venv)"
command -v npm >/dev/null || die "Node.js (npm) is required for the web app"

# ----------------------------------------------------------------- python --
say "Python packages ($($PYTHON --version))"
[ -x venv/bin/python ] || "$PYTHON" -m venv venv
venv/bin/pip install --upgrade pip >/dev/null
venv/bin/pip install -r "requirements-${MODE}.txt"

# --------------------------------------------------------------- frontend --
say "Web app packages"
npm install --no-audit --no-fund

# ------------------------------------------------------------------- .env --
# Keep every other setting; only SMARTMOM_MODE is replaced.
touch .env
grep -v '^SMARTMOM_MODE=' .env > .env.tmp || true
echo "SMARTMOM_MODE=${MODE}" >> .env.tmp
mv .env.tmp .env

# ----------------------------------------------------------------- models --
say "Whisper speech model (${WHISPER_MODEL})"
# Downloaded now so the first transcript doesn't wait for it.
venv/bin/python -c "from faster_whisper import WhisperModel; WhisperModel('${WHISPER_MODEL}', device='cpu', compute_type='int8')"

fetch() {  # fetch <url> <target>: download once; .tar.bz2 archives are unpacked
  local url="$1" target="$2"
  if [ -e "$target" ]; then echo "  ✓ $(basename "$target") already there"; return; fi
  echo "  ↓ $(basename "$url")"
  if [[ "$url" == *.tar.bz2 ]]; then
    curl -fL --retry 3 "$url" | tar xj -C "$MODELS_DIR"
  else
    curl -fL --retry 3 -o "$target" "$url"
  fi
}

if [ "$MODE" = full ]; then
  command -v curl >/dev/null || die "curl is required to download the voice models"
  mkdir -p "$MODELS_DIR"

  say "Voice models (speaker recognition, Rio wake word and voice)"
  fetch "$SHERPA/speaker-recongition-models/wespeaker_en_voxceleb_resnet34_LM.onnx" \
        "$MODELS_DIR/wespeaker_en_voxceleb_resnet34_LM.onnx"
  fetch "$SHERPA/speaker-segmentation-models/sherpa-onnx-pyannote-segmentation-3-0.tar.bz2" \
        "$MODELS_DIR/sherpa-onnx-pyannote-segmentation-3-0"
  fetch "$SHERPA/kws-models/sherpa-onnx-kws-zipformer-gigaspeech-3.3M-2024-01-01.tar.bz2" \
        "$MODELS_DIR/sherpa-onnx-kws-zipformer-gigaspeech-3.3M-2024-01-01"
  fetch "$SHERPA/tts-models/vits-piper-en_US-lessac-medium.tar.bz2" \
        "$MODELS_DIR/vits-piper-en_US-lessac-medium"

  say "Ollama models"
  if command -v ollama >/dev/null; then
    ollama pull llama3.2           # minutes, chat, Rio (~2 GB)
    ollama pull nomic-embed-text   # search (~270 MB)
    read -rp "  Also get gemma3:4b for reading screen-share slides and translation (~3.3 GB)? [y/N]: " vision
    [[ "${vision:-n}" =~ ^[Yy] ]] && ollama pull gemma3:4b
  else
    warn "Ollama is not installed. Install it from https://ollama.com, then run:"
    echo "     ollama pull llama3.2 && ollama pull nomic-embed-text"
  fi
fi

# ------------------------------------------------------------------- done --
say "Done: SmartMOM ${MODE} edition"
cat <<EOF
  Start the backend:   PYTHONPATH=. venv/bin/uvicorn backend.main:app --host 127.0.0.1 --port 3200
  Start the web app:   npm run dev        then open http://localhost:5173

  Switch edition later: ./install.sh --$( [ "$MODE" = full ] && echo transcript || echo full )
EOF
