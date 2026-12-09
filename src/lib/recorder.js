// Helpers for the recorder: screen-change frame capture and saved preferences.

const THUMB_W = 128;
const THUMB_H = 72;
// Mean per-pixel change (0..1) between thumbnails that counts as a new slide.
// A text-only slide change on a white background is ~0.02-0.04.
const CHANGE_THRESHOLD = 0.015;
const MIN_GAP_MS = 10000;      // ignore changes closer together (scrolling, animations)
const PERIODIC_MS = 120000;    // still take a frame this often on a static screen
const CHECK_EVERY_MS = 5000;
const MAX_WIDTH = 1280;

// Watches a screen-share video track and calls onFrame(jpegBlob) whenever the
// picture changes enough to be a new slide.
export class ScreenFrameCapture {
  constructor(onFrame) {
    this.onFrame = onFrame;
    this.video = null;
    this.timer = null;
    this.lastThumb = null;
    this.lastCaptureAt = 0;
    this.paused = false;
    this.thumbCanvas = document.createElement('canvas');
    this.thumbCanvas.width = THUMB_W;
    this.thumbCanvas.height = THUMB_H;
  }

  start(videoTrack) {
    this.stop();
    const video = document.createElement('video');
    video.muted = true;
    video.playsInline = true;
    video.srcObject = new MediaStream([videoTrack]);
    video.play().catch(() => {});
    this.video = video;
    this.lastThumb = null;
    this.lastCaptureAt = 0;
    this.timer = setInterval(() => this.check(), CHECK_EVERY_MS);
  }

  stop() {
    clearInterval(this.timer);
    this.timer = null;
    if (this.video) {
      this.video.srcObject = null;
      this.video = null;
    }
  }

  setPaused(paused) {
    this.paused = paused;
  }

  thumbnail() {
    const ctx = this.thumbCanvas.getContext('2d', { willReadFrequently: true });
    ctx.drawImage(this.video, 0, 0, THUMB_W, THUMB_H);
    const { data } = ctx.getImageData(0, 0, THUMB_W, THUMB_H);
    const gray = new Uint8Array(THUMB_W * THUMB_H);
    for (let i = 0, p = 0; i < data.length; i += 4, p++) {
      gray[p] = (data[i] * 77 + data[i + 1] * 150 + data[i + 2] * 29) >> 8;
    }
    return gray;
  }

  check() {
    const v = this.video;
    if (this.paused || !v || v.readyState < 2 || !v.videoWidth) return;
    const thumb = this.thumbnail();
    const now = Date.now();
    let change = 1;
    if (this.lastThumb) {
      let sum = 0;
      for (let i = 0; i < thumb.length; i++) sum += Math.abs(thumb[i] - this.lastThumb[i]);
      change = sum / thumb.length / 255;
    }
    const since = now - this.lastCaptureAt;
    const isNew = !this.lastThumb || (change > CHANGE_THRESHOLD && since >= MIN_GAP_MS) || since >= PERIODIC_MS;
    if (!isNew) return;

    this.lastThumb = thumb;
    this.lastCaptureAt = now;
    const scale = Math.min(1, MAX_WIDTH / v.videoWidth);
    const canvas = document.createElement('canvas');
    canvas.width = Math.round(v.videoWidth * scale);
    canvas.height = Math.round(v.videoHeight * scale);
    canvas.getContext('2d').drawImage(v, 0, 0, canvas.width, canvas.height);
    canvas.toBlob((blob) => blob && this.onFrame(blob), 'image/jpeg', 0.82);
  }
}

// Recorder preferences that are remembered between sessions.
const PREFS_KEY = 'smartmom-recorder';

export function loadPrefs() {
  try {
    return JSON.parse(localStorage.getItem(PREFS_KEY)) || {};
  } catch (e) {
    return {};
  }
}

export function savePrefs(prefs) {
  try {
    localStorage.setItem(PREFS_KEY, JSON.stringify({ ...loadPrefs(), ...prefs }));
  } catch (e) {
    /* storage unavailable — preferences just aren't remembered */
  }
}

// Default title without a clock time: a time like "20:08" in the title was
// read by the model as a timestamp.
export function defaultTitle(date = new Date()) {
  return `Meeting · ${date.toLocaleDateString([], { weekday: 'short', day: 'numeric', month: 'short' })}`;
}
