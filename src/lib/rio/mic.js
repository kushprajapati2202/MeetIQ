// Rio's ears: chime, microphone capture and the two speech recognisers
// (the browser's, and local Whisper on the server).
import { API, SpeechRecognitionImpl } from './common';

// ------------------------------------------------------------------ chime --
let chimeCtx = null;
export function chime(kind = 'wake') {
  try {
    chimeCtx = chimeCtx || new (window.AudioContext || window.webkitAudioContext)();
    const notes = { wake: [660, 880], done: [880, 660], alarm: [880, 660, 880, 660, 880] }[kind];
    notes.forEach((freq, i) => {
      const t = chimeCtx.currentTime + i * 0.13;
      const osc = chimeCtx.createOscillator();
      const gain = chimeCtx.createGain();
      osc.frequency.value = freq;
      osc.type = 'sine';
      gain.gain.setValueAtTime(0.0001, t);
      gain.gain.exponentialRampToValueAtTime(0.18, t + 0.02);
      gain.gain.exponentialRampToValueAtTime(0.0001, t + 0.12);
      osc.connect(gain).connect(chimeCtx.destination);
      osc.start(t);
      osc.stop(t + 0.13);
    });
  } catch (e) {
    /* audio unavailable */
  }
}

// ------------------------------------------------------------- listeners --
// Both report onInterim(text), onFinal(text, {unclear}), onLevel(0..1), onError(message, fatal).
// unclear: the recogniser was guessing, so Rio asks again instead of answering it.

// Mic level for the orb, plus the raw samples the Whisper listener needs.
// Browsers keep an AudioContext suspended until the page gets a click or key
// press; resume every suspended one on the first interaction.
export const suspendedContexts = new Set();
if (typeof window !== 'undefined') {
  const resume = () => suspendedContexts.forEach((ctx) => ctx.resume().then(() => suspendedContexts.delete(ctx)).catch(() => {}));
  ['pointerdown', 'keydown', 'touchstart'].forEach((e) => window.addEventListener(e, resume, true));
}

// 16 kHz int16 for the wake-word model.
export function toPcm16(samples, rate) {
  const ratio = rate / 16000;
  const out = new Int16Array(Math.floor(samples.length / ratio));
  for (let i = 0; i < out.length; i++) {
    const start = Math.floor(i * ratio);
    const end = Math.max(start + 1, Math.floor((i + 1) * ratio));
    let sum = 0;
    for (let j = start; j < end; j++) sum += samples[j];
    const v = Math.max(-1, Math.min(1, sum / (end - start)));
    out[i] = v < 0 ? v * 0x8000 : v * 0x7fff;
  }
  return out;
}

class Mic {
  // Called with every frame (samples, sampleRate); the engine streams them to the wake-word model.
  tap = null;

  async open(onFrame) {
    this.stream = await navigator.mediaDevices.getUserMedia({
      audio: { echoCancellation: true, noiseSuppression: true, autoGainControl: true, channelCount: 1 }
    });
    this.ctx = new (window.AudioContext || window.webkitAudioContext)();
    const source = this.ctx.createMediaStreamSource(this.stream);
    // ScriptProcessor rather than rAF: it keeps running in background tabs.
    this.node = this.ctx.createScriptProcessor(4096, 1, 1);
    this.node.onaudioprocess = (e) => {
      const samples = e.inputBuffer.getChannelData(0);
      let sum = 0;
      for (let i = 0; i < samples.length; i++) sum += samples[i] * samples[i];
      onFrame(new Float32Array(samples), Math.sqrt(sum / samples.length));
      this.tap?.(samples, this.ctx.sampleRate);
    };
    const mute = this.ctx.createGain();
    mute.gain.value = 0;
    source.connect(this.node);
    this.node.connect(mute).connect(this.ctx.destination);
    if (this.ctx.state === 'suspended') {
      // Not awaited: without a click, resume() only settles after one.
      suspendedContexts.add(this.ctx);
      this.ctx.resume().then(() => suspendedContexts.delete(this.ctx)).catch(() => {});
    }
  }

  get blocked() {
    return this.ctx?.state === 'suspended';
  }

  close() {
    try { this.node && (this.node.onaudioprocess = null); } catch (e) { /* closed */ }
    this.stream?.getTracks().forEach((t) => t.stop());
    if (this.ctx) suspendedContexts.delete(this.ctx);
    this.ctx?.close().catch(() => {});
    this.stream = this.ctx = this.node = null;
  }
}

const levelOf = (rms) => Math.min(1, rms * 9);

export class WebSpeechListener {
  constructor(cb, lang) {
    this.cb = cb;
    this.lang = lang;
    this.running = false;
    this.mic = new Mic();
  }

  async start() {
    this.running = true;
    // The meter is cosmetic; recognition works without it.
    this.mic.open((_s, rms) => this.cb.onLevel(levelOf(rms))).catch(() => {});
    this._spawn();
  }

  _spawn() {
    if (!this.running) return;
    const rec = new SpeechRecognitionImpl();
    rec.continuous = true;
    rec.interimResults = true;
    rec.lang = this.lang || 'en-IN';
    rec.onresult = (e) => {
      let interim = '';
      for (let i = e.resultIndex; i < e.results.length; i++) {
        const text = e.results[i][0].transcript;
        if (e.results[i].isFinal) {
          // Chrome reports 0 when it has no score; only a real low score counts.
          const { confidence } = e.results[i][0];
          this.cb.onFinal(text.trim(), { unclear: confidence > 0 && confidence < 0.3 });
        }
        else interim += text;
      }
      this.cb.onInterim(interim.trim());
    };
    rec.onerror = (e) => {
      if (e.error === 'no-speech' || e.error === 'aborted') return;
      const fatal = ['not-allowed', 'service-not-allowed', 'network', 'audio-capture', 'language-not-supported'].includes(e.error);
      if (fatal) this.running = false;
      this.cb.onError(`Speech recognition: ${e.error}`, fatal, e.error);
    };
    // Chrome ends continuous recognition every minute or so; keep it going.
    rec.onend = () => {
      if (this.running) setTimeout(() => this._spawn(), 250);
    };
    this.rec = rec;
    try {
      rec.start();
    } catch (e) {
      setTimeout(() => this._spawn(), 500);
    }
  }

  stop() {
    this.running = false;
    try { this.rec?.abort(); } catch (e) { /* already stopped */ }
    this.rec = null;
    this.mic.close();
  }
}

// Local recognition: voice activity detection in the browser, Whisper on the server.
export class WhisperListener {
  constructor(cb) {
    this.cb = cb;
    this.mic = new Mic();
    this.reset();
  }

  reset() {
    this.preroll = [];
    this.frames = [];
    this.speechFrames = 0;
    this.silentFrames = 0;
    this.loudRun = 0;
    this.inSpeech = false;
  }

  async start() {
    this.noise = 0.01;
    await this.mic.open((samples, rms) => this._frame(samples, rms));
    this.rate = this.mic.ctx.sampleRate;
  }

  _frame(samples, rms) {
    this.cb.onLevel(levelOf(rms));
    // While Rio is talking, only a voice clearly louder than its echo counts.
    const floor = this.cb.speechFloor?.() || 0;
    const frameMs = (samples.length / this.rate) * 1000;
    // Track the background noise so the threshold follows the room.
    if (!this.inSpeech) this.noise = this.noise * 0.95 + Math.min(rms, 0.05) * 0.05;
    const loud = rms > Math.max(0.012, this.noise * 2.8, floor / 9);

    if (!this.inSpeech) {
      this.preroll.push(samples);
      if (this.preroll.length > 4) this.preroll.shift();
      this.loudRun = loud ? this.loudRun + 1 : 0;
      if (this.loudRun >= 2) {
        this.inSpeech = true;
        this.frames = [...this.preroll];
        this.speechFrames = this.loudRun;
        this.silentFrames = 0;
        this.cb.onInterim('…');
      }
      return;
    }
    this.frames.push(samples);
    if (loud) {
      this.speechFrames += 1;
      this.silentFrames = 0;
    } else {
      this.silentFrames += 1;
    }
    const total = this.frames.length * frameMs;
    // 1.2 s of quiet ends the sentence: shorter cut people off when they pause
    // to think mid-question ("what is the... weather in Pune").
    if (this.silentFrames * frameMs >= 1200 || total >= 20000) {
      const frames = this.frames;
      const enough = this.speechFrames * frameMs >= 350;
      this.reset();
      this.cb.onInterim('');
      if (enough && (this.cb.shouldTranscribe?.() ?? true)) this._transcribe(frames);
      else this.cb.onNothing?.();
    }
  }

  async _transcribe(frames) {
    const wav = encodeWav(frames, this.rate);
    const form = new FormData();
    form.append('file', wav, 'speech.wav');
    try {
      const res = await fetch(`${API}/transcribe`, { method: 'POST', body: form });
      if (!res.ok) throw new Error(`Transcription failed (${res.status})`);
      const { text, unclear } = await res.json();
      if (text) this.cb.onFinal(text, { unclear });
      else this.cb.onNothing?.();
    } catch (e) {
      this.cb.onNothing?.();
      this.cb.onError(e.message, false);
    }
  }

  stop() {
    this.mic.close();
    this.reset();
  }
}

// 16 kHz mono 16-bit WAV from Float32 frames.
function encodeWav(frames, rate) {
  const length = frames.reduce((n, f) => n + f.length, 0);
  const input = new Float32Array(length);
  let offset = 0;
  frames.forEach((f) => { input.set(f, offset); offset += f.length; });
  const ratio = rate / 16000;
  const outLength = Math.floor(length / ratio);
  const buffer = new ArrayBuffer(44 + outLength * 2);
  const view = new DataView(buffer);
  const str = (o, s) => [...s].forEach((c, i) => view.setUint8(o + i, c.charCodeAt(0)));
  str(0, 'RIFF'); view.setUint32(4, 36 + outLength * 2, true); str(8, 'WAVE');
  str(12, 'fmt '); view.setUint32(16, 16, true); view.setUint16(20, 1, true); view.setUint16(22, 1, true);
  view.setUint32(24, 16000, true); view.setUint32(28, 32000, true); view.setUint16(32, 2, true); view.setUint16(34, 16, true);
  str(36, 'data'); view.setUint32(40, outLength * 2, true);
  for (let i = 0; i < outLength; i++) {
    // Average the samples that fold into this one (a cheap low-pass).
    const start = Math.floor(i * ratio);
    const end = Math.min(length, Math.floor((i + 1) * ratio));
    let sum = 0;
    for (let j = start; j < end; j++) sum += input[j];
    const v = Math.max(-1, Math.min(1, sum / Math.max(1, end - start)));
    view.setInt16(44 + i * 2, v < 0 ? v * 0x8000 : v * 0x7fff, true);
  }
  return new Blob([buffer], { type: 'audio/wav' });
}
