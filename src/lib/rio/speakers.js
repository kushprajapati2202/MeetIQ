// Rio's voice: the browser's speech synthesis (Speaker) and the server's
// neural voice streamed phrase by phrase (ServerVoice).
import { API, speakable, ttsAvailable, words } from './common';
import { suspendedContexts } from './mic';

// ---------------------------------------------------------------- speaker --
export class Speaker {
  constructor(getSettings, onIdle) {
    this.getSettings = getSettings;
    this.onIdle = onIdle;
    this.spoken = [];
    this.reset();
  }

  reset() {
    // Cancelled utterances still fire onend; the generation tells them apart.
    this.generation = (this.generation || 0) + 1;
    this.buffer = '';
    this.pending = 0;
    this.finished = false;
    this.current = '';
    this.started = false; // said anything yet in this answer
    this.holding = false;
    this.held = [];
    // Texts queued and not yet finished, in order (first = being spoken).
    this.texts = [];
    // Chrome drops utterances that nothing references before they finish.
    this.queue = [];
  }

  voice() {
    const { voiceURI } = this.getSettings();
    const voices = window.speechSynthesis.getVoices();
    return voices.find((v) => v.voiceURI === voiceURI) || null;
  }

  get active() {
    return this.pending > 0 || this.holding;
  }

  push(text) {
    this.buffer += text;
    if (this.holding) return;
    // Start talking as early as possible: the first chunk goes out at the
    // first phrase break (, ; : . ! ?) or after 8 words, instead of waiting for
    // the whole sentence. Later chunks are sentences, which sound more natural.
    if (!this.started) {
      const cut = this._firstChunkEnd();
      if (cut < 0) return;
      this._say(this.buffer.slice(0, cut));
      this.buffer = this.buffer.slice(cut);
    }
    // A sentence ends at . ! ? or a newline followed by space.
    const re = /^([\s\S]*?[.!?](?:["')\]]*)(?=\s)|[\s\S]*?\n)/;
    let match;
    while ((match = this.buffer.match(re)) && match[1].trim().length > 1) {
      this._say(match[1]);
      this.buffer = this.buffer.slice(match[1].length);
    }
    // Very long sentences: break at a comma rather than go quiet.
    if (words(this.buffer).length > 24) {
      const comma = this.buffer.lastIndexOf(', ');
      if (comma > 0) {
        this._say(this.buffer.slice(0, comma + 1));
        this.buffer = this.buffer.slice(comma + 1);
      }
    }
  }

  // Where the first spoken chunk ends: the first phrase break ("Sure," is
  // said at once), else after 8 complete words; -1 to keep waiting.
  _firstChunkEnd() {
    const buf = this.buffer;
    const breaks = /[,;:.!?]["')\]]*(?=\s)/g;
    let m;
    while ((m = breaks.exec(buf))) {
      const end = m.index + m[0].length;
      if (words(buf.slice(0, end)).length >= 1) return end;
    }
    // The last word may still be arriving, unless the text ends in a space.
    const complete = /\s$/.test(buf) ? buf.length : buf.lastIndexOf(' ');
    return complete > 0 && words(buf.slice(0, complete)).length >= 8 ? complete : -1;
  }

  end() {
    this.finished = true;
    if (this.holding) return;
    if (this.buffer.trim()) this._say(this.buffer);
    this.buffer = '';
    if (this.pending === 0) this._idle();
  }

  _say(text) {
    const clean = speakable(text);
    if (!clean || !ttsAvailable || !this.getSettings().speak) return;
    this.started = true;
    const u = new SpeechSynthesisUtterance(clean);
    const settings = this.getSettings();
    u.rate = settings.rate;
    const voice = this.voice();
    if (voice) u.voice = voice;
    const generation = this.generation;
    u.onstart = () => {
      if (generation === this.generation) this.current = clean;
      this.onWord?.();
    };
    u.onboundary = () => this.onWord?.();
    u.onend = u.onerror = () => {
      if (generation !== this.generation) return;
      this.spoken.push(clean);
      if (this.spoken.length > 6) this.spoken.shift();
      this.queue = this.queue.filter((q) => q !== u);
      this.texts.shift();
      this.pending -= 1;
      if (this.pending <= 0 && this.finished) this._idle();
    };
    this.pending += 1;
    this.texts.push(clean);
    this.queue.push(u);
    window.speechSynthesis.speak(u);
  }

  _idle() {
    this.current = '';
    const cb = this.onIdle;
    if (cb) cb();
  }

  // Words Rio is saying or just said, to tell its own voice from the user's.
  recentWords() {
    return new Set(words([this.current, ...this.texts, ...this.spoken.slice(-2)].join(' ')));
  }

  // Go quiet at once (the user may be interrupting) but keep what was left to say.
  hold() {
    if (this.holding || this.pending === 0) return;
    const keepSpoken = this.spoken;
    const { buffer, finished, started } = this;
    const held = [...this.texts];
    this.reset();
    Object.assign(this, { buffer, finished, started, holding: true, held, spoken: keepSpoken });
    if (ttsAvailable) window.speechSynthesis.cancel();
  }

  // It was only noise: carry on from the sentence that was cut off.
  release() {
    if (!this.holding) return;
    this.holding = false;
    const held = this.held;
    this.held = [];
    held.forEach((t) => this._say(t));
    const rest = this.buffer;
    this.buffer = '';
    this.push(rest);
    if (this.finished) this.end();
  }

  cancel() {
    const wasActive = this.pending > 0;
    const keepSpoken = this.spoken;
    this.reset();
    this.spoken = keepSpoken;
    if (ttsAvailable && wasActive) window.speechSynthesis.cancel();
  }
}


// ------------------------------------------------------------ server voice --
// Rio's own voice: the server streams each phrase as audio while the answer is
// still being written; phrases are scheduled back to back on a Web Audio clock
// and each one's text is shown as it starts playing (live captions). Playing
// through the page also lets the browser's echo cancellation remove Rio's
// voice from the microphone, which makes interrupting reliable.
function b64ToInt16(b64) {
  const bin = atob(b64);
  const bytes = new Uint8Array(bin.length);
  for (let i = 0; i < bin.length; i++) bytes[i] = bin.charCodeAt(i);
  return new Int16Array(bytes.buffer);
}

export class ServerVoice {
  constructor(getSettings, onIdle) {
    this.getSettings = getSettings;
    this.onIdle = onIdle;
    this.onStart = null; // first phrase starts playing
    this.onCaption = null; // a phrase starts playing: its text
    this.ctx = null;
    this.spoken = [];
    this.generation = 0;
    this.reset();
  }

  reset() {
    this.generation += 1;
    (this.chunks || []).forEach((c) => clearTimeout(c.timer));
    this.chunks = []; // {text, filler, src, start, captioned, timer}
    this.nextTime = 0;
    this.finished = false;
    this.holding = false;
    this.started = false;
    this.current = '';
    this.standalone = '';
  }

  _context() {
    if (!this.ctx) {
      this.ctx = new (window.AudioContext || window.webkitAudioContext)();
      // sources -> gain (ducking) -> analyser (waveform) -> speakers
      this.gain = this.ctx.createGain();
      this.analyser = this.ctx.createAnalyser();
      this.analyser.fftSize = 512;
      this.levelData = new Float32Array(this.analyser.fftSize);
      this.gain.connect(this.analyser);
      this.analyser.connect(this.ctx.destination);
    }
    if (this.ctx.state === 'suspended' && !this.holding) {
      suspendedContexts.add(this.ctx);
      this.ctx.resume().then(() => suspendedContexts.delete(this.ctx)).catch(() => {});
    }
    return this.ctx;
  }

  get pending() {
    return this.chunks.length;
  }

  get active() {
    return this.chunks.length > 0 || this.holding;
  }

  // One phrase from the chat stream.
  enqueue({ pcm, rate, text, filler }) {
    const ctx = this._context();
    const ints = b64ToInt16(pcm);
    const buffer = ctx.createBuffer(1, ints.length, rate);
    const channel = buffer.getChannelData(0);
    for (let i = 0; i < ints.length; i++) channel[i] = ints[i] / 32768;
    this._play(buffer, text, filler);
  }

  _play(buffer, text, filler = false) {
    const ctx = this._context();
    const src = ctx.createBufferSource();
    src.buffer = buffer;
    src.connect(this.gain);
    const start = Math.max(ctx.currentTime + 0.02, this.nextTime);
    src.start(start);
    this.nextTime = start + buffer.duration;
    const chunk = { text, filler, src, start, captioned: false, timer: null };
    this.chunks.push(chunk);
    this._scheduleCaption(chunk);
    const generation = this.generation;
    src.onended = () => {
      if (generation !== this.generation) return;
      this.chunks = this.chunks.filter((c) => c !== chunk);
      this.spoken.push(text);
      if (this.spoken.length > 6) this.spoken.shift();
      if (!this.chunks.length && this.finished && !this.holding) this._idle();
    };
  }

  _scheduleCaption(chunk) {
    const generation = this.generation;
    const delay = Math.max(0, (chunk.start - this.ctx.currentTime) * 1000);
    chunk.timer = setTimeout(() => {
      if (generation !== this.generation || chunk.captioned) return;
      chunk.captioned = true;
      this.current = chunk.text;
      if (!this.started) {
        this.started = true;
        this.onStart?.();
      }
      if (!chunk.filler) this.onCaption?.(chunk.text);
    }, delay);
  }

  // Standalone phrases ("Your timer is done", "didn't catch that").
  push(text) {
    this.standalone += text;
  }

  end() {
    this.finished = true;
    if (this.standalone.trim()) {
      const text = this.standalone;
      this.standalone = '';
      this._fetchAndPlay(text);
      return;
    }
    if (!this.chunks.length && !this.holding) this._idle();
  }

  async _fetchAndPlay(text) {
    const generation = this.generation;
    try {
      const res = await fetch(`${API}/speak`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ text, rate: this.getSettings().rate })
      });
      if (!res.ok) throw new Error(`speak ${res.status}`);
      const buffer = await this._context().decodeAudioData(await res.arrayBuffer());
      if (generation !== this.generation) return;
      // Not part of an answer, so no caption.
      this._play(buffer, text, true);
    } catch (e) {
      if (generation === this.generation) this._idle();
    }
  }

  // The user may be interrupting: turn Rio down (not off) while that is
  // checked, so a false alarm never leaves the answer frozen half way.
  hold() {
    if (this.holding || !this.chunks.length) return;
    this.holding = true;
    this.gain?.gain.setTargetAtTime(0.18, this.ctx.currentTime, 0.03);
  }

  release() {
    if (!this.holding) return;
    this.holding = false;
    this.gain?.gain.setTargetAtTime(1, this.ctx.currentTime, 0.08);
    if (!this.chunks.length && this.finished) this._idle();
  }

  cancel() {
    this.chunks.forEach((c) => {
      try { c.src.stop(); } catch (e) { /* not started */ }
    });
    this.reset();
    if (this.gain) this.gain.gain.setValueAtTime(1, this.ctx.currentTime);
  }

  recentWords() {
    return new Set(words([this.current, ...this.chunks.map((c) => c.text), ...this.spoken.slice(-2)].join(' ')));
  }

  // Loudness of Rio's voice right now, 0..1, for the waveform.
  level() {
    if (!this.analyser || !this.chunks.length) return 0;
    this.analyser.getFloatTimeDomainData(this.levelData);
    let sum = 0;
    for (let i = 0; i < this.levelData.length; i++) sum += this.levelData[i] ** 2;
    return Math.min(1, Math.sqrt(sum / this.levelData.length) * 5);
  }

  _idle() {
    this.current = '';
    this.onIdle?.();
  }
}
