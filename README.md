# 🎙️ MeetIQ

An AI-powered Meeting Intelligence platform with real-time OBS dual audio level meters, word-timestamped Whisper transcription, and local Ollama point-to-point Minutes of Meeting (MOM) generation.

> MeetIQ was called SmartMOM. Settings with the old `SMARTMOM_*` names still work, and saved browser preferences carry over.

---

## 📦 Install: Transcript only or Full

```bash
cd /var/www/ai_mom
./install.sh            # asks which edition
```

| Edition | What you get | Needs |
|---|---|---|
| **1) Transcript only** | Record or import meetings, live + full Whisper transcript with word timing, recording health checks, export to TXT / Word / PDF / SRT / VTT. Nothing runs in the background after a transcript. | ~1 GB disk. No Ollama. |
| **2) Full** | Everything above, plus AI minutes, action items, chat and search across meetings, insights, transcript clean-up, slide reading, speaker voices and the Rio assistant. | Ollama + ~4–8 GB of models, 8 GB+ RAM. |

The choice is saved as `MEETIQ_MODE=transcript|full` in `.env`. Switch at any time with
`./install.sh --full` or `./install.sh --transcript` (restart the backend afterwards). In the
transcript edition the AI menus, Rio and Voices are hidden and their endpoints are not loaded.

---

## 🚀 How to Run the Application

```bash
cd /var/www/ai_mom
./start.sh
```
Open **http://localhost:3200**. One command, one address: the backend serves the page and
rebuilds it first if the source changed. Ctrl+C stops it.

- **Swagger docs**: `http://localhost:3200/docs`
- The backend only listens on localhost.

### While developing, or to open it from another machine

```bash
./start.sh --dev
```
Starts the backend with auto-reload and the Vite dev server with hot reload together.
Open `http://localhost:5173`, or this machine's LAN IP on port 5173: Vite proxies `/api`,
`/archive_meetings` and `/storage` to the backend. To require a password for that, see
[Access and trash](#-access-and-trash).

<details><summary>Starting the two servers by hand</summary>

```bash
source venv/bin/activate
PYTHONPATH=. uvicorn backend.main:app --host 127.0.0.1 --port 3200   # terminal 1
npm run dev                                                          # terminal 2
```
</details>

---

## 🎛️ Features Summary

- **Sidebar app shell**: Persistent navigation, live meeting count, and an inline Ollama model picker.
- **Light & dark themes**: Toggle in the top bar; the choice persists and is applied before first paint, so there is no flash on reload.
- **Audio capture**: Pick microphone, system/call audio, or both. Live signal meters while recording, and navigation locks so a session can't be lost mid-call.
- **Word-synced transcript**: Whisper word timestamps highlight each word as the audio plays; click any word to seek.
- **Markdown minutes**: Preview or edit in place, regenerate with a different local model, approve when final.
- **Exports**: PDF, Word (`.docx`), Markdown, and JSON.
- **Background jobs**: transcription and minutes run on the server. Closing the tab, reloading or a
  sleeping laptop no longer loses the work; opening the meeting again re-attaches to the progress.
- **Minutes history**: regenerating, editing or restoring keeps the previous minutes as a version.
  The clock button on the minutes lists them, shows what changed and restores any of them.
  Regenerating approved or hand-edited minutes asks first.
- **Minutes templates**: General, Stand-up, Client call or Review / decision, picked next to
  *Regenerate*. All keep the numbered key points, ⏱️ times and the action-items table.
- **Meeting list filters**: status, tag, person, date range and sort, searched on the server.
- **People**: participants suggest names from the Voices library and earlier meetings; people
  recognised by voice are added to the meeting's participants.
- **Trash**: deleted meetings can be restored for 30 days (*Undo* right after deleting, or
  *Meetings → Trash*).

---

## 📂 Importing OBS / Existing Recordings

The **Import file** page lists every audio/video file (MP4, MKV, MOV, WEBM, MP3, …)
in a watched folder — by default `~/Downloads` of the user running the backend,
where OBS saves recordings. Click **Import** on a file to convert it to MP3 and,
optionally, generate the transcript and minutes straight away. The original file
is left untouched. The list refreshes every 15 seconds; files still being written
by OBS are marked *Still recording*.

Point it at another folder with:

```bash
RECORDINGS_WATCH_DIR=/path/to/obs/recordings ./start.sh
```

Files from anywhere else can still be uploaded from the same page.

---

## 🎙️ Recording

- **Before you start:** title, your name (remembered), other participants and the microphone.
  Names steer Whisper's spelling and let the minutes name owners. Leave the title empty and the
  meeting is named from its minutes.
- **Two channels:** with *Both sides*, your microphone is saved on the left channel and the call
  on the right. Each transcript line is then labelled **you** or **others** by comparing the
  channels. Lines where both are equally loud (cross-talk, or call audio leaking into the mic
  without headphones) stay unlabelled rather than guessed. Downloads are folded back to mono.
- **Mark moments:** press **M** or *Mark*, optionally with a note. Marks appear in the transcript
  and every one is reflected in the minutes.
- **Slides from the shared screen (off by default):** when turned on, a frame is uploaded whenever
  the screen changes and appears on the meeting's *Screens* tab. When off, the recorder lets go of
  the screen as soon as it has the call audio, so your own screen share in Teams / Meet / Zoom
  works normally. If others can't see your shared screen, check that this is off.
- **Safety:**
  - The browser asks before closing the tab mid-recording.
  - If the call audio stops being shared, a banner offers to share it again.
  - A source that stays silent for 30 s gets a warning.
- **Crash recovery:** the recorder sends a heartbeat every 30 s, even while paused. If a live
  recording gets no uploads or heartbeats for 10 minutes (browser crashed, laptop closed), the
  backend finishes it from the audio it already has and marks it
  "Recovered after the recording was interrupted".
- **Recording health:** under the meters, three lines show that audio is really being kept:
  *Recorder* (data is arriving, size so far), *Server* (saved up to mm:ss) and *Transcript*
  (transcribed up to mm:ss). A red line means audio is not being saved. The meters measure the
  signal going into the recording, not the raw device.
- **Checked on stop:** the saved audio length is compared with the timer. If the live transcript
  has stretches of 45 s or more with no lines, the whole recording is transcribed again in one pass.
- **Minutes on stop:** optionally written automatically as soon as you stop.

**Lightweight by default:** while recording, the live transcript uses only 2 CPU threads
(`LIVE_STT_THREADS`), the running summary is off (`LIVE_SUMMARY=1` turns it on), the shared
screen is captured at 1–2 fps (enough for slide frames) and the level meters update ~8× a second.
The full transcript, minutes, voices and search all run after you stop.

Chrome slows timers in background tabs, so slide capture and live uploads may run less often
while the MeetIQ tab is hidden. Nothing is lost; the audio itself is unaffected.

---

## 🗣️ Voices (who is speaking)

After a meeting is transcribed, its voices are separated in the background into
*Speaker 1*, *Speaker 2*, … On the **Voices** page, play a speaker's clip and type their
name once. From then on that voice is named automatically in every meeting, past and
future, and the transcript and minutes use the name.

- **How:** a local pyannote segmentation model finds where each voice speaks, WeSpeaker
  voiceprints group those turns into speakers, and speakers that sound alike are merged.
  Each transcript line goes to the speaker with the most speech inside it.
- **Two-channel recordings:** your microphone side is you; only the call side is separated.
  If you entered your name before recording, your voice is learned from the first meeting.
- **Matching:** a close match (≥ 0.80 similarity) is named automatically; a weaker one
  (≥ 0.68) is shown as "Is it X?" to confirm or reject. Each name you give adds a
  voiceprint, so recognition improves with every meeting.
- **Privacy:** voiceprints are stored only in `ai_mom.db`. Deleting a person deletes them.
- **Limits:** one Whisper line can span two people; it goes to whoever spoke most of it.
  People with very similar voices, or who say only a few words, may be merged or missed.

Models (in `storage/models/`):

```bash
cd storage/models
wget https://github.com/k2-fsa/sherpa-onnx/releases/download/speaker-recongition-models/wespeaker_en_voxceleb_resnet34_LM.onnx
wget https://github.com/k2-fsa/sherpa-onnx/releases/download/speaker-segmentation-models/sherpa-onnx-pyannote-segmentation-3-0.tar.bz2
tar xjf sherpa-onnx-pyannote-segmentation-3-0.tar.bz2
```

`VOICE_THREADS` (default 8) sets the CPU threads used.

---

## 🧠 Local AI Features (Ollama)

Everything runs on the local Ollama server; nothing leaves the machine.

| Feature | Where | Model |
|---|---|---|
| **Minutes (MOM)** streamed as they are written. Long meetings are read in parts (map-reduce), so nothing past the context window is dropped. | Meeting → *Minutes* | picker (default `llama3.2:latest`, 3B) |
| **Clickable timestamps** in the minutes, chat answers and search results seek the audio | everywhere | — |
| **Action-item tracker** built from the minutes' table (model fallback), editable, kept in sync when the minutes are edited | Meeting → *Actions*, sidebar → *Action items* | picker |
| **Chapters, tags and a suggested title** (structured JSON output) | bar above the transcript | picker |
| **Ask this meeting**: chat grounded in the transcript, answers cite `[MM:SS]` | Meeting → *Ask* | picker |
| **Search & ask across all meetings**: semantic search plus answers with numbered sources | sidebar → *Search & ask* | `nomic-embed-text` + picker |
| **Transcript clean-up** of misheard words/punctuation, guided by a **glossary**; rewrites are rejected, word timings kept, revertible | Transcript → *Clean up*, 📖 | picker |
| **Glossary** also biases Whisper towards the right spellings | Transcript → 📖 | — |
| **Follow-up email** and **translation** of the minutes | Minutes → ✉ / 🌐 | picker (translation prefers `gemma3:4b`) |
| **Screen-share capture**: imported videos yield a frame per slide change; a vision model reads them and the text feeds the minutes and chat | Meeting → *Screens* | `gemma3:4b` |
| **Running summary** while recording live (off by default, `LIVE_SUMMARY=1`) | Record page | `llama3.2` (same as minutes) |

Models used beyond the chat model:

```bash
ollama pull nomic-embed-text   # search (~270 MB)
ollama pull gemma3:4b          # screen-share reading, translation (~3.3 GB)
```

Without them, search falls back to keyword matching and the Screens tab asks for the model.

### Speed on CPU

Measured on this 14-thread CPU without a GPU (llama3.2 3B reads ~40–65 tokens/s and writes ~13 tokens/s):

| Task | Time |
|---|---|
| Minutes for a 68-min meeting (3 parts + final) | ~15–20 min |
| Chat answer / cross-meeting answer | ~1 min |
| Follow-up email | ~1 min |
| Translation (gemma3:4b) | ~1.5 min |
| Transcript clean-up | ~45 s per 20 lines |
| Reading one screen frame (gemma3:4b) | ~60 s |
| Search query | < 0.5 s |

A GPU makes all of this 10–50× faster.

### Settings

| Variable | Default | Effect |
|---|---|---|
| `OLLAMA_MODEL` | `llama3.2:latest` | Default model in the picker. |
| `OLLAMA_NUM_CTX` | `8192` | Context window for every call. Larger = fewer parts for long meetings, more RAM, slower reads. |
| `OLLAMA_TIMEOUT` | `900` | Seconds before a single Ollama call is abandoned. |
| `OLLAMA_EMBED_MODEL` | `nomic-embed-text` | Model for semantic search. |
| `OLLAMA_VISION_MODEL` | `gemma3:4b` | Model that reads screen-share frames. |
| `OLLAMA_LIVE_MODEL` | same as `OLLAMA_MODEL` | Model for the running summary while recording. Set `llama3.2:1b` for a faster summary (loads a second model). |
| `LIVE_SUMMARY` / `LIVE_SUMMARY_MIN_SECONDS` | `0` / `60` | Turn the running summary on, or change how much new speech triggers an update. |
| `LIVE_STT_THREADS` | `2` | CPU threads for the live transcript while recording. |
| `OLLAMA_ALLOWED_FAMILIES` | llama, mistral, gemma, phi, embedders | Model policy allow-list (the part of the name before `:`). Chinese-origin models stay blocked. |

If Ollama is down, minutes generation now fails with a clear error instead of
saving template text that looked like real minutes.

---

## ✅ Action items

- **Due dates**: "Friday", "next week", "end of month" or "5 Oct" in the minutes are resolved
  against the meeting's date, so items can be sorted and shown as overdue. Pick a date directly
  with the date field on any item.
- **Your edits stay**: changing an item that came from the minutes marks it *edited*; regenerating
  or re-saving the minutes keeps your version in its place instead of re-adding the model's.
- **Tracker views**: Open, Overdue, Due this week, Done; grouped by meeting or by owner.
- **Carried forward**: a meeting's *Actions* tab lists items still open from earlier meetings
  with the same people.

---

## 🗺️ Feature journey (Jira or any tracker)

Sidebar → *Feature journey* shows how each feature was built, ticket by ticket.

- **Sources:** Jira (any site, any JQL query, read-only), or a CSV / JSON export from any tracker
  (Jira, GitHub, Linear, Azure DevOps, a spreadsheet) via *Import export file*. Columns are recognised
  by their usual names: key/ID, summary/title, status/state, created, resolved/closed, assignee,
  epic/parent/milestone, labels/tags, description, comments.
- **Grouping:** by feature (follows sub-task → story → epic), label, component, project, type or person.
- **What you see:** tickets added vs done per week; one lane per feature from its first ticket to its
  last finished one, with a dot for each ticket done; open a lane for its steps in build order (with a
  bar per ticket, description, status moves and comments), one timeline of everything that happened,
  and, in the full edition, *How was it built?*: the local model's step-by-step story of the feature.
- **Search** covers titles, descriptions and comments (e.g. "AI assistant", "guardrails").
- **Left behind** (the second tab) scans every ticket, comment and status move for work that was started
  and then dropped: open tickets with no move or comment for 30+ days (14–180, adjustable) that were moved
  back to the backlog, have an on-hold status, sit "built, not shipped" in review / QA, were in progress
  and stopped, or whose comments say why ("higher priority", "on hold", "descope", "code freeze",
  "next release"…). Each one shows the evidence quoted from the ticket, where it stopped, and who
  touched it last. Untouched backlog and work already deployed or verified are left out. In the full
  edition, *Hand-over brief* has the local model write what was done, where it stopped and why, and
  the next step.

| Variable | Default | Effect |
|---|---|---|
| `WORKTRACK_JIRA_QUERY` | `created >= -365d ORDER BY created DESC` | Default JQL for the page; it can be changed there. |

Jira also needs `JIRA_BASE_URL`, `JIRA_EMAIL` and `JIRA_API_TOKEN`. Up to 2,000 tickets are read per
query; the first read of a large query takes about a minute (status history and comments included),
then it is cached for 3 minutes.

---

## 🔒 Access and trash

| Variable | Default | Effect |
|---|---|---|
| `MEETIQ_TOKEN` | *(empty)* | When set, every API, file and WebSocket request needs this token. The app shows a sign-in page and keeps a 30-day cookie; scripts can send `Authorization: Bearer <token>`. |
| `MEETIQ_ORIGINS` | `http://localhost:5173,http://127.0.0.1:5173` | Other web pages allowed to call the API from a browser (CORS). The app itself doesn't need this. |
| `TRASH_RETENTION_DAYS` | `30` | Days a deleted meeting stays restorable before it and its files are removed. |

```bash
MEETIQ_TOKEN=choose-a-long-secret ./start.sh
```

---

## 🧪 Tests

```bash
cd /var/www/ai_mom
venv/bin/pip install pytest   # once
venv/bin/python -m pytest
```

They use a throwaway database with Ollama and Whisper stubbed, so no server or models are needed.

---

## 🗨️ Rio, the Voice Assistant

Talk to MeetIQ like Siri or Gemini. Open **Rio assistant** in the sidebar, use the floating orb on any page, or open `http://localhost:5173/#rio` for a full-screen focus mode.

- **Talk**: press the orb, the **Talk** button or **Space**. **Ctrl+Shift+Space** works from any page (system-wide in the desktop app).
- **Wake word**: a small keyword model (sherpa-onnx, in `storage/models/`) listens for the *sound* of “Hey Rio” (also “Hi/OK/Hello Rio”, “Hey Riyo”), so accents don't break it the way matching transcribed text did. The browser streams the mic to `/api/rio/wake` over a WebSocket; nothing is transcribed until Rio wakes. Tested: 0 false wakes in 4.5 hours of recorded meetings. Tune with `RIO_WAKE_SCORE` / `RIO_WAKE_THRESHOLD`.
- **Always on**: once you start hands-free, Rio starts listening again by itself on every page load. In a browser, if nothing was clicked yet, the first click activates it.
- **Everywhere on your PC**: use the desktop app. Closing the window hides it to the tray (right-click the tray icon to quit or turn on *Start with Windows*), and Rio keeps listening whatever app you're in; the window pops up, without taking focus, when it hears “Hey Rio”.
- **Live indicators**: a badge (green *Ready*, red *Listening*, *Thinking*, *Speaking*), a Siri-style waveform that follows your voice and Rio's words, and a glowing window edge while Rio is live.
- **Hands-free**: **Start hands-free**, then say *“Hey Rio, what's the weather?”*. After an answer you have a few seconds to ask a follow-up without the wake word. Turn the wake word off in Settings for an open conversation.
- **Didn't catch that**: when the recogniser isn't confident, Rio asks you to repeat instead of answering words you never said. Pause up to about a second mid-sentence without being cut off.
- **Interrupt**: talk over Rio and it goes quiet at once, as soon as it hears a voice louder than its own echo. Ask something new and it answers that; if it was only noise, it carries on from the sentence it was saying. *“Stop”* or **Esc** ends the answer.
- **Live voice**: Rio's own neural voice (Piper, in `storage/models/`) is generated on the server phrase by phrase while the answer is still being written and streamed to the page, so Rio starts talking about as soon as it has its first words. The text appears as it is spoken, like live captions. Choose *System default* under **Voice** to use the browser's voices instead (they only start after the text).
- **Memory**: *“Remember that I live in Ahmedabad”*, *“My name is …”*, *“Forget …”*. Facts are listed and editable in the Memory panel. Conversations are saved and can be reopened.
- **Skills**: weather (Open-Meteo), web search (DuckDuckGo, Wikipedia fallback), your meetings and action items, math, timers and reminders, opening websites (*“open YouTube”*) and MeetIQ pages (*“open action items”*, *“start a recording”*).
- **Indian English**: recognition defaults to *English (India)* (this only affects listening; the speaking voice is the system default unless you pick one in Settings). Local Whisper is steered with names from the Voices library, Rio's memory and the glossary, so add people there to have their names recognised.
- **Speech**: *Automatic* uses the browser's recogniser (Chrome/Edge; it sends audio to Google) and falls back to **Local Whisper** (private, runs on this machine), which is always used in the desktop app. Answers are spoken with the browser's voices; pick one in Settings.
- Rio pauses while a meeting is being recorded, so it never answers the meeting.
- Pop-up blockers can stop *“open …”* from a voice command; Rio then shows a link. Allow pop-ups for the site to open them directly.

| Variable | Default | Effect |
|---|---|---|
| `RIO_MODEL` | `OLLAMA_MODEL` | Model that answers |
| `RIO_STT_MODEL` | `small.en` | Whisper model for spoken questions (`base.en` is faster but weaker on Indian English) |
| `RIO_STT_BEAM_SIZE` | `5` | Whisper beam size for spoken questions |
| `RIO_STT_THREADS` | half the cores, 4–8 | CPU threads for spoken questions (more is slower for short clips) |
| `RIO_HISTORY_TURNS` | `12` | Earlier messages sent with each question |
| `RIO_HOME_CITY` | | Weather city when none is said or remembered |
| `RIO_CA_BUNDLE` | system CA store | CA bundle for web lookups (corporate proxies) |

---

## ⚡ Transcription Speed Tuning

Long recordings are split at silence boundaries and transcribed by a pool of
worker processes in parallel. A 2h13m meeting completes in ~10 minutes
(≈13× realtime) on a 14-thread CPU.

Override any of these as environment variables before starting the backend:

| Variable | Default | Effect |
|---|---|---|
| `STT_WORKERS` | `2` | Parallel chunk workers. Each holds its own copy of the model in RAM. |
| `AUDIO_CACHE_DAYS` | `3` | Days the cleaned `audio_extracted.wav` is kept after a meeting is transcribed. It is made again from the original recording when needed. `0` keeps it. |
| `STT_THREADS_PER_WORKER` | `cores / workers` | CTranslate2 threads per worker. `workers × threads` should stay ≤ logical cores. |
| `STT_CHUNK_SECONDS` | `420` | Target chunk length. Cuts snap to the nearest silence. |
| `STT_PARALLEL_MIN_SECONDS` | `240` | Recordings shorter than this run single-pass. |
| `STT_BEAM_SIZE` | `1` | Greedy decoding. Set to `5` for slightly better accuracy at ~2× the time. |
| `STT_WORD_TIMESTAMPS` | `1` | Set `0` to skip forced alignment (~25% faster, disables click-to-seek). |
| `STT_MODEL_SIZE` | `small.en` | `base.en` is ~3× faster with lower accuracy. |

Example — maximum accuracy over speed:

```bash
STT_BEAM_SIZE=5 STT_MODEL_SIZE=small.en \
  ./start.sh
```

---

## 🖥️ Desktop App (no share dialog, no recording indicator)

In a browser, `getDisplayMedia()` **always** shows the "Choose what to share"
dialog and **always** shows a sharing indicator. Both are enforced by the browser
and cannot be turned off by page code — no combination of constraints removes
them. The `desktop/` Electron shell exists to get around that: its main process
answers the capture request itself, so the entire screen plus system audio is
captured with no prompt and no indicator.

### Important: it must run on Windows

The backend and Vite run in WSL2, but the meeting audio lives on Windows. Run the
Electron shell from **Windows**, pointed at the Vite dev server:

1. **In WSL2**, start the backend and the Vite dev server:

   ```bash
   cd /var/www/ai_mom && ./start.sh --dev
   ```

2. **In Windows PowerShell**, install and launch the shell (first run downloads
   the Electron binary):

   ```powershell
   cd \\wsl$\Ubuntu\var\www\ai_mom\desktop
   npm install
   npm start
   ```

   If `\\wsl$\...` is slow, copy the three files in `desktop/` to a local Windows
   folder and run them from there — the shell only needs the URL.

`desktop/` keeps its own `package.json` on purpose: installing it from Windows
must not overwrite the Linux `node_modules` in the repo root.

### Configuration

| Variable | Default | Purpose |
|---|---|---|
| `MEETIQ_URL` | `http://localhost:5173` | Where the frontend is served. Set this if Vite runs on another host/port. |
| `MEETIQ_SHOW_IN_SHARE` | *(empty)* | The MeetIQ window is hidden from screen shares and screenshots, so people in the call never see the recorder. Set to `1` to show it. |

```powershell
$env:MEETIQ_URL="http://172.20.1.5:5173"; npm start
```

### Platform support

System audio is captured with Electron's `loopback` device, which is
**Windows-only**. On macOS/Linux the shell still runs and still skips the picker,
but records the microphone only — the recorder screen says so when it detects
this.

The frontend detects the shell through `window.meetiq` (set by
`desktop/preload.cjs`) and hides the browser-only "Share system audio" guidance.
Opened in a normal browser the app is unchanged, dialog and all.
