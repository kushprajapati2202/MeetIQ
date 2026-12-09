// Rio's voice engine: microphone, wake word, speech recognition, speaking,
// barge-in (talking over Rio stops it) and timers. No UI here; components
// subscribe to snapshots with engine.subscribe().
//
// States:
//   off       mic closed
//   wake      hands-free, waiting for "Hey Rio"
//   listening capturing a question
//   thinking  waiting for the answer
//   speaking  reading the answer aloud (still listening for interruptions)
import { streamEvents, jsonFetch } from './ai';
import {
  API, BARGE_IN_FLOOR, BARGE_IN_FRAMES, BARGE_IN_LOUDNESS, BARGE_IN_WORDS, FOLLOW_UP_MS, LISTEN_TIMEOUT_MS,
  LOOSE_WAKE_RE, STOP_RE, WAKE_RE, browserSttAvailable, loadSettings, saveSettings, ttsAvailable, words
} from './rio/common';
import { WebSpeechListener, WhisperListener, chime, toPcm16 } from './rio/mic';
import { ServerVoice, Speaker } from './rio/speakers';

// Public API, unchanged for the components that import it from here.
export {
  DEFAULT_SETTINGS, loadSettings, browserSttAvailable, ttsAvailable, speakable, formatDuration
} from './rio/common';

// ----------------------------------------------------------------- engine --
export class RioEngine {
  constructor() {
    this.settings = loadSettings();
    this.listeners = new Set();
    this.onAction = null;
    this.snapshot = {
      state: 'off',
      handsFree: false,
      interim: '',
      level: 0,
      messages: [],
      conversationId: null,
      tool: null,
      timers: [],
      error: '',
      paused: false,
      memoryVersion: 0,
      conversationsVersion: 0,
      settings: this.settings,
      recognizer: this.recognizerKind()
    };
    this.browserSpeaker = new Speaker(() => this.settings, () => this._afterSpeaking());
    this.serverVoice = new ServerVoice(() => this.settings, () => this._afterSpeaking());
    this.voiceAvailable = false;
    // Read by the waveform every animation frame, so they skip React.
    this.levelNow = 0;
    this.lastWordAt = 0;
    this.browserSpeaker.onWord = () => { this.lastWordAt = performance.now(); };
    this.listener = null;
    this.wakeSocket = null;
    this.wakeAvailable = false;
    this.wokeBySoundAt = 0;
    this.echoLevel = 0; // mic level while Rio talks: its own voice through the speakers
    this.loudFrames = 0;
    this.holdTimer = null;
    jsonFetch(`${API}/config`).then((c) => {
      this.wakeAvailable = Boolean(c.wake_word);
      this.voiceAvailable = Boolean(c.voice);
      this._emit({ voiceAvailable: this.voiceAvailable });
      this._startWakeStream();
    }).catch(() => {});
    if (this.settings.alwaysOn) setTimeout(() => this.startHandsFree(), 300);
    this.abort = null;
    this.timeout = null;
    this.timerHandles = new Map();
    if (ttsAvailable) {
      // Chrome loads the voice list asynchronously.
      window.speechSynthesis.onvoiceschanged = () => this._emit({});
    }
  }

  // Rio's voice streamed from the server, unless the system voice is chosen.
  usesServerVoice() {
    return this.voiceAvailable && this.settings.voiceEngine !== 'system' && this.settings.speak;
  }

  get speaker() {
    return this.usesServerVoice() ? this.serverVoice : this.browserSpeaker;
  }

  // How loud Rio's voice is right now (0..1), or -1 when it can't be measured.
  outputLevel() {
    return this.usesServerVoice() ? this.serverVoice.level() : -1;
  }

  // --- subscription -------------------------------------------------------
  subscribe(fn) {
    this.listeners.add(fn);
    return () => this.listeners.delete(fn);
  }

  getSnapshot = () => this.snapshot;

  _emit(patch) {
    this.snapshot = { ...this.snapshot, ...patch };
    this.listeners.forEach((fn) => fn(this.snapshot));
  }

  _set(state, extra = {}) {
    clearTimeout(this.timeout);
    this._emit({ state, ...extra });
  }

  // --- settings -----------------------------------------------------------
  recognizerKind() {
    const { engine } = this.settings;
    if (engine === 'whisper' || !browserSttAvailable) return 'whisper';
    return 'browser';
  }

  updateSettings(patch) {
    if ('voiceEngine' in patch || 'speak' in patch) {
      this.serverVoice.cancel();
      this.browserSpeaker.cancel();
    }
    const before = this.recognizerKind();
    const lang = this.settings.lang;
    this.settings = { ...this.settings, ...patch };
    saveSettings(this.settings);
    this._emit({ settings: this.settings, recognizer: this.recognizerKind() });
    if (this.listener && (before !== this.recognizerKind() || lang !== this.settings.lang)) {
      this._closeMic();
      this._openMic();
    }
    if ('wakeWord' in patch) {
      if (patch.wakeWord) this._startWakeStream();
      else this._stopWakeStream();
      if (this.snapshot.handsFree && ['wake', 'listening'].includes(this.snapshot.state)) this._idleState();
    }
  }

  voices() {
    return ttsAvailable ? window.speechSynthesis.getVoices() : [];
  }

  // --- microphone ---------------------------------------------------------
  async _openMic() {
    if (this.listener) return true;
    if (!this.warmedUp) {
      // Load Whisper and the model now rather than on the first question.
      this.warmedUp = true;
      fetch(`${API}/warmup`, { method: 'POST' }).catch(() => {});
    }
    const cb = {
      onInterim: (t) => this._onInterim(t),
      onFinal: (t, meta) => this._onFinal(t, meta),
      onNothing: () => this._releaseHold(),
      speechFloor: () => (this.speaker.active ? Math.max(BARGE_IN_FLOOR, this.echoLevel * BARGE_IN_LOUDNESS) : 0),
      onLevel: (level) => {
        this.levelNow = level;
        this._bargeCheck(level);
        // Throttled: React doesn't need 12 updates a second for tiny changes.
        if (Math.abs(level - this.snapshot.level) > 0.04) this._emit({ level });
      },
      // Waiting for "Hey Rio" is the wake-word model's job; only transcribe questions.
      shouldTranscribe: () => !(this.snapshot.state === 'wake' && this.wakeSocket?.readyState === WebSocket.OPEN),
      onError: (message, fatal, code) => this._onListenerError(message, fatal, code)
    };
    const kind = this.recognizerKind();
    this.listener = kind === 'whisper' ? new WhisperListener(cb) : new WebSpeechListener(cb, this.settings.lang);
    try {
      await this.listener.start();
      this.listener.mic.tap = (samples, rate) => {
        const ws = this.wakeSocket;
        if (ws?.readyState === WebSocket.OPEN) ws.send(toPcm16(samples, rate).buffer);
      };
      this._emit({ error: '', recognizer: kind });
      // Auto-started without a click: audio stays paused until the first one.
      setTimeout(() => this._emit({ audioBlocked: Boolean(this.listener?.mic.blocked) }), 800);
      this._startWakeStream();
      return true;
    } catch (e) {
      this.listener = null;
      const denied = e.name === 'NotAllowedError' || e.name === 'SecurityError';
      this._emit({
        error: denied
          ? 'Microphone access was blocked. Allow the microphone for this site and try again.'
          : `Could not open the microphone: ${e.message}`
      });
      return false;
    }
  }

  _closeMic() {
    this.listener?.stop();
    this.listener = null;
    this.levelNow = 0;
    this._stopWakeStream();
    this._emit({ level: 0, interim: '', audioBlocked: false });
  }

  // --- wake word ----------------------------------------------------------
  // The microphone is streamed to the server's keyword spotter while hands-free
  // with the wake word; it answers {"type": "wake"} when it hears "Hey Rio".
  _startWakeStream() {
    if (this.wakeSocket || !this.wakeAvailable || !this.listener || !this.snapshot.handsFree || !this.settings.wakeWord) return;
    const proto = window.location.protocol === 'https:' ? 'wss' : 'ws';
    const ws = new WebSocket(`${proto}://${window.location.host}${API}/wake`);
    ws.binaryType = 'arraybuffer';
    ws.onmessage = (e) => {
      try {
        if (JSON.parse(e.data).type === 'wake') this._onWakeSound();
      } catch (err) {
        /* not JSON */
      }
    };
    ws.onclose = () => {
      if (this.wakeSocket === ws) this.wakeSocket = null;
      this._emit({ wakeStream: false });
      // The backend restarted or the network blipped: reconnect.
      if (this.listener && this.snapshot.handsFree && this.settings.wakeWord) {
        clearTimeout(this.wakeRetry);
        this.wakeRetry = setTimeout(() => this._startWakeStream(), 3000);
      }
    };
    ws.onopen = () => this._emit({ wakeStream: true });
    this.wakeSocket = ws;
  }

  _stopWakeStream() {
    clearTimeout(this.wakeRetry);
    const ws = this.wakeSocket;
    this.wakeSocket = null;
    if (ws) {
      ws.onclose = null;
      ws.close();
    }
    if (this.snapshot.wakeStream) this._emit({ wakeStream: false });
  }

  _onWakeSound() {
    const { state } = this.snapshot;
    this.wokeBySoundAt = Date.now();
    if (state === 'wake') {
      chime('wake');
      this._listen(LISTEN_TIMEOUT_MS);
    } else if (state === 'speaking' || state === 'thinking') {
      // "Hey Rio" while Rio is talking: stop and listen.
      this.abort?.abort();
      this.abort = null;
      this.speaker.cancel();
      chime('wake');
      this._listen(LISTEN_TIMEOUT_MS);
    }
  }

  // --- interrupting ---------------------------------------------------------
  // Talking over Rio stops it at once, before the words are even recognised;
  // then either the words become the next question, or (noise, a cough) Rio
  // carries on from the sentence it was saying.
  _bargeCheck(level) {
    if (this.snapshot.state !== 'speaking' || !this.speaker.active) {
      this.loudFrames = 0;
      this.echoLevel *= 0.9;
      return;
    }
    if (this.speaker.holding) return;
    const loud = level > Math.max(BARGE_IN_FLOOR, this.echoLevel * BARGE_IN_LOUDNESS);
    if (!loud) {
      this.echoLevel = this.echoLevel * 0.92 + level * 0.08;
      this.loudFrames = 0;
      return;
    }
    this.loudFrames += 1;
    if (this.loudFrames >= BARGE_IN_FRAMES) this._hold();
  }

  _hold() {
    const live = this.usesServerVoice();
    // System voices can only be paused, not turned down; with Whisper the words
    // take seconds to arrive, too long to leave Rio frozen. Those wait for the words.
    if (!live && this.recognizerKind() === 'whisper') return;
    this.speaker.hold();
    this._emit({ held: true, interim: '…' });
    clearTimeout(this.holdTimer);
    // No words by then: it wasn't the user. Rio's live voice keeps talking
    // (quietly) meanwhile, so waiting for Whisper costs nothing.
    this.holdTimer = setTimeout(() => this._releaseHold(), live ? 10000 : 2000);
  }

  _releaseHold() {
    clearTimeout(this.holdTimer);
    if (!this.speaker.holding) return;
    this._emit({ held: false, interim: '' });
    if (this.snapshot.state === 'speaking') this.speaker.release();
  }

  // It was the user: drop the rest of the answer and listen.
  _takeOver() {
    clearTimeout(this.holdTimer);
    this.abort?.abort();
    this.abort = null;
    this.speaker.cancel();
    this._emit({ held: false });
  }

  _stripWake(text) {
    let out = text.replace(WAKE_RE, '');
    if (Date.now() - this.wokeBySoundAt < 15000) out = out.replace(LOOSE_WAKE_RE, '');
    return out.trim();
  }

  _onListenerError(message, fatal, code) {
    if (!fatal) return;
    this._closeMic();
    // Chrome without network, Brave, etc.: fall back to local Whisper.
    if (this.settings.engine === 'auto' && ['network', 'service-not-allowed', 'language-not-supported'].includes(code)) {
      this.settings = { ...this.settings, engine: 'whisper' };
      saveSettings(this.settings);
      this._emit({ settings: this.settings, recognizer: 'whisper', error: 'Browser speech recognition is unavailable here; switched to local Whisper.' });
      if (this.snapshot.state !== 'off') this._openMic();
      return;
    }
    this._emit({ error: message, handsFree: false });
    this._set('off');
  }

  // --- public controls ----------------------------------------------------
  // Hands-free: the mic stays open; "Hey Rio" (or anything, without the wake word) asks.
  async startHandsFree() {
    if (this.snapshot.paused || this.snapshot.handsFree) return;
    this._remember({ alwaysOn: true });
    this._emit({ handsFree: true, error: '' });
    // Opening the mic takes a moment; a question asked meanwhile keeps its state.
    if (await this._openMic()) {
      if (this.snapshot.state === 'off') this._idleState();
    } else {
      this._emit({ handsFree: false });
    }
  }

  _remember(patch) {
    this.settings = { ...this.settings, ...patch };
    saveSettings(this.settings);
    this._emit({ settings: this.settings });
  }

  stopHandsFree() {
    this._remember({ alwaysOn: false });
    this._emit({ handsFree: false });
    if (['wake', 'listening'].includes(this.snapshot.state)) {
      this._closeMic();
      this._set('off', { interim: '' });
    }
  }

  // Ask one question by voice (button, space bar, shortcut).
  async pushToTalk() {
    if (this.snapshot.paused) return;
    if (['thinking', 'speaking'].includes(this.snapshot.state)) this.interrupt();
    if (!(await this._openMic())) return;
    chime('wake');
    this._listen(LISTEN_TIMEOUT_MS);
  }

  // Stop talking / thinking; back to listening.
  interrupt() {
    this.retryListen = false;
    clearTimeout(this.holdTimer);
    if (this.snapshot.held) this._emit({ held: false });
    this.abort?.abort();
    this.abort = null;
    this.speaker.cancel();
    this._idleState();
  }

  stopAll() {
    this.abort?.abort();
    this.speaker.cancel();
    this._closeMic();
    this._emit({ handsFree: false });
    this._set('off', { interim: '', tool: null });
  }

  setPaused(paused) {
    if (paused === this.snapshot.paused) return;
    if (paused) {
      this.resumeHandsFree = this.snapshot.handsFree;
      this.stopAll();
      this._emit({ paused: true });
    } else {
      this._emit({ paused: false });
      if (this.resumeHandsFree) {
        this._emit({ handsFree: false });
        this.startHandsFree();
      }
    }
  }

  newConversation() {
    this.interrupt();
    this._emit({ messages: [], conversationId: null });
  }

  async openConversation(id) {
    this.interrupt();
    const data = await jsonFetch(`${API}/conversations/${id}`);
    this._emit({
      conversationId: data.id,
      messages: data.messages.map((m) => ({ role: m.role, content: m.content, tools: m.tools }))
    });
  }

  // --- state machine ------------------------------------------------------
  _idleState() {
    const { handsFree } = this.snapshot;
    if (!handsFree) {
      this._closeMic();
      this._set('off', { interim: '', tool: null });
    } else if (this.settings.wakeWord) {
      this._set('wake', { interim: '', tool: null });
    } else {
      this._set('listening', { interim: '', tool: null });
    }
  }

  _listen(timeoutMs) {
    this._set('listening', { interim: '' });
    if (timeoutMs) this.timeout = setTimeout(() => this._idleState(), timeoutMs);
  }

  _isEcho(text) {
    const heard = words(text).filter((w) => w.length > 2);
    if (!heard.length) return true;
    const said = this.speaker.recentWords();
    const overlap = heard.filter((w) => said.has(w)).length / heard.length;
    return overlap >= 0.6;
  }

  _onInterim(text) {
    const { state } = this.snapshot;
    if (state === 'off') return;
    if (state === 'speaking' || state === 'thinking') {
      // Barge-in: once Rio went quiet for a loud voice, one real word confirms it.
      const needed = this.speaker.holding ? 1 : BARGE_IN_WORDS;
      if (text && (WAKE_RE.test(text) || STOP_RE.test(text) ||
          (words(text).length >= needed && !this._isEcho(text)))) {
        this._takeOver();
        this._listen(LISTEN_TIMEOUT_MS);
        this._emit({ interim: text });
      }
      return;
    }
    if (state === 'wake') {
      if (WAKE_RE.test(text)) {
        chime('wake');
        this._listen(LISTEN_TIMEOUT_MS);
        this._emit({ interim: text.replace(WAKE_RE, '') });
      }
      return;
    }
    this._emit({ interim: text });
    if (text) clearTimeout(this.timeout);
  }

  _onFinal(raw, meta = {}) {
    const { state } = this.snapshot;
    const text = raw.trim();
    if (!text || state === 'off') return;
    const unclear = Boolean(meta.unclear);

    if (state === 'speaking' || state === 'thinking') {
      if (STOP_RE.test(text)) {
        this._takeOver();
        return this.interrupt();
      }
      const needed = this.speaker.holding ? 1 : BARGE_IN_WORDS;
      if (WAKE_RE.test(text) || (words(text).length >= needed && !this._isEcho(text))) {
        this._takeOver();
        const question = this._stripWake(text);
        if (question && unclear) return this._didntCatch(text);
        return question ? this.ask(question) : this._listen(LISTEN_TIMEOUT_MS);
      }
      this._releaseHold(); // Rio hearing itself
      return;
    }

    if (state === 'wake') {
      const match = text.match(WAKE_RE);
      if (!match) return;
      const question = text.slice(match.index + match[0].length).trim();
      if (words(question).length) return unclear ? this._didntCatch(question) : this.ask(question);
      chime('wake');
      return this._listen(LISTEN_TIMEOUT_MS);
    }

    // listening
    if (STOP_RE.test(text) && words(text).length <= 3) return this._idleState();
    const question = this._stripWake(text);
    if (!words(question).length) return;
    if (unclear) this._didntCatch(question);
    else this.ask(question);
  }

  // Asking again beats confidently answering words the user never said.
  _didntCatch(heard) {
    this.abort?.abort();
    this.speaker.cancel();
    const say = "Sorry, I didn't catch that. Could you say it again?";
    this.retryListen = true;
    this._set('speaking', {
      interim: '',
      messages: [...this.snapshot.messages, { role: 'user', content: heard, unclear: true },
        { role: 'assistant', content: say }]
    });
    this.speaker.push(say);
    this.speaker.end();
  }

  _afterSpeaking() {
    if (this.showFinalReply) {
      this.showFinalReply();
      this.showFinalReply = null;
    }
    if (this.snapshot.state !== 'speaking') return;
    if (this.retryListen) {
      this.retryListen = false;
      return this._listen(LISTEN_TIMEOUT_MS);
    }
    // Continued conversation: a follow-up doesn't need the wake word.
    if (this.snapshot.handsFree && this.settings.wakeWord) this._listen(FOLLOW_UP_MS);
    else this._idleState();
  }

  // --- asking -------------------------------------------------------------
  async ask(question) {
    const text = question.trim();
    if (!text) return;
    this.abort?.abort();
    this.serverVoice.cancel();
    this.browserSpeaker.cancel();
    const controller = new AbortController();
    this.abort = controller;
    const live = this.usesServerVoice();
    const replyId = `${Date.now()}-${Math.random().toString(36).slice(2, 7)}`;
    const messages = [...this.snapshot.messages, { role: 'user', content: text },
      { id: replyId, role: 'assistant', content: '', pending: true, tools: [] }];
    this._set('thinking', { messages, interim: '', tool: null, error: '', held: false });

    let reply = '';
    // By id: an interrupted answer finishes after the next question was added,
    // and must not write into that one's bubble.
    const updateReply = (patch) => {
      const msgs = [...this.snapshot.messages];
      const i = msgs.findIndex((m) => m.id === replyId);
      if (i < 0) return;
      msgs[i] = { ...msgs[i], ...patch };
      this._emit({ messages: msgs });
    };
    // Live voice: the text shows as Rio says it, not ahead of the voice.
    let caption = '';
    if (live) {
      this.serverVoice.onStart = () => {
        if (this.snapshot.state === 'thinking') this._set('speaking', { tool: null });
      };
      this.serverVoice.onCaption = (phrase) => {
        caption = caption ? `${caption} ${phrase}` : phrase;
        updateReply({ content: caption });
      };
      // Once everything is said, show the full, formatted answer.
      this.showFinalReply = () => updateReply({ content: reply || caption, pending: false });
    }
    const now = new Date().toLocaleString(undefined, {
      weekday: 'long', year: 'numeric', month: 'long', day: 'numeric', hour: 'numeric', minute: '2-digit', timeZoneName: 'short'
    });

    try {
      await streamEvents(`${API}/chat`, {
        text,
        conversation_id: this.snapshot.conversationId,
        model_name: this.settings.model || null,
        now,
        voice: live,
        rate: this.settings.rate
      }, (e) => {
        if (controller.signal.aborted) return;
        if (e.type === 'conversation') {
          const isNew = e.conversation_id !== this.snapshot.conversationId;
          this._emit({ conversationId: e.conversation_id,
            conversationsVersion: this.snapshot.conversationsVersion + (isNew ? 1 : 0) });
        } else if (e.type === 'tool') {
          this._emit({ tool: e.label });
          updateReply({ tools: [...(this.snapshot.messages.find((m) => m.id === replyId)?.tools || []), e.name] });
          // A web search takes a while on CPU; say so instead of going quiet.
          // (The live voice gets this phrase from the server.)
          if (e.name === 'web_search' && !live) this.speaker.push('Let me look that up. ');
        } else if (e.type === 'action') {
          this._runAction(e);
        } else if (e.type === 'memory') {
          this._emit({ memoryVersion: this.snapshot.memoryVersion + 1 });
        } else if (e.type === 'token') {
          reply += e.text;
          if (live) return;
          if (this.snapshot.state === 'thinking') this._set('speaking', { tool: null });
          updateReply({ content: reply });
          this.speaker.push(e.text);
        } else if (e.type === 'audio') {
          this.serverVoice.enqueue(e);
        } else if (e.type === 'audio_error') {
          this.serverVoice.onCaption?.(e.text);
        }
      }, controller.signal);
      if (controller.signal.aborted) return;
      this.abort = null;
      if (live) {
        // Nothing to say (an empty answer): show it now.
        if (!this.serverVoice.active) this.showFinalReply?.();
        else updateReply({ pending: false, content: caption || '' });
        if (this.snapshot.state === 'thinking') this._set('speaking');
        this.serverVoice.end();
        return;
      }
      updateReply({ content: reply, pending: false });
      if (this.snapshot.state === 'thinking') this._set('speaking');
      this.speaker.end();
    } catch (err) {
      if (err.name === 'AbortError' || controller.signal.aborted) {
        this.showFinalReply = null;
        const said = live ? caption : reply;
        updateReply({ content: said ? `${said} …` : '_Stopped._', pending: false, stopped: true });
        return;
      }
      this.showFinalReply = null;
      updateReply({ content: `⚠️ ${err.message}`, pending: false, error: true });
      this.abort = null;
      this._emit({ error: err.message });
      this._idleState();
    }
  }

  // --- actions ------------------------------------------------------------
  _runAction(action) {
    if (action.kind === 'timer') {
      this._startTimer(action.seconds, action.label);
      return;
    }
    if (action.kind === 'cancel_timers') {
      this.snapshot.timers.forEach((t) => this.cancelTimer(t.id));
      return;
    }
    if (action.kind === 'open_url') {
      const win = window.open(action.url, '_blank', 'noopener');
      // Voice isn't a click, so browsers may block the pop-up: offer a link instead.
      if (!win && !window.smartmom?.isDesktop) {
        const msgs = [...this.snapshot.messages];
        msgs[msgs.length - 1] = { ...msgs[msgs.length - 1], link: action.url };
        this._emit({ messages: msgs });
      }
    }
    this.onAction?.(action);
  }

  _startTimer(seconds, label) {
    const id = `${Date.now()}-${Math.random().toString(36).slice(2, 6)}`;
    const endsAt = Date.now() + seconds * 1000;
    this._emit({ timers: [...this.snapshot.timers, { id, label, endsAt, seconds }] });
    if ('Notification' in window && Notification.permission === 'default') Notification.requestPermission().catch(() => {});
    this.timerHandles.set(id, setTimeout(() => this._timerDone(id), seconds * 1000));
  }

  cancelTimer(id) {
    clearTimeout(this.timerHandles.get(id));
    this.timerHandles.delete(id);
    this._emit({ timers: this.snapshot.timers.filter((t) => t.id !== id) });
  }

  _timerDone(id) {
    const timer = this.snapshot.timers.find((t) => t.id === id);
    this.cancelTimer(id);
    if (!timer) return;
    chime('alarm');
    const name = timer.label && timer.label !== 'Timer' ? `${timer.label} timer` : 'timer';
    try {
      if ('Notification' in window && Notification.permission === 'granted') {
        new Notification('Rio', { body: `Your ${name} is done.` });
      }
    } catch (e) {
      /* notifications unavailable */
    }
    if (this.settings.speak && !['thinking', 'speaking'].includes(this.snapshot.state)) {
      setTimeout(() => {
        this.speaker.push(`Your ${name} is done.`);
        this.speaker.end();
      }, 700);
    }
  }
}

// One engine for the whole app, so Rio keeps listening while you switch pages.
let engine = null;
export function getRio() {
  if (!engine) engine = new RioEngine();
  return engine;
}
