// Rio's shared constants, settings and text helpers.

export const API = '/api/rio';

// Recognisers often mishear the name, especially with an Indian accent
// ("he Rio", "hai Riyo", "heyrio"), so accept its usual misspellings. A bare
// "Rio, ..." at the start of a sentence counts too.
export const WAKE_RE = /\b(?:(?:hey|hi|hay|he|hai|ok|okay|hello|yo)[\s,]*(?:rio|rios|rio's|reo|rheo|rhea|ria|riyo|reyo|riu|rioh)|heyrio|hairio|heario|^\s*(?:rio|riyo)(?=[\s,]))(?=\b|[\s,.!?]|$)[\s,.!?]*/i;
// After the wake-word model heard "Hey Rio", the recogniser's spelling of it is
// stripped even when it is way off ("Hero, what's the weather").
export const LOOSE_WAKE_RE = /^\s*(?:(?:hey|hi|he|hay|hai|ok|okay|hello|a)\b[\s,]*)?(?:rio|riyo|reo|rheo|rhea|ria|leo|hero|hiro|ryo|radio|video|adio|dean|rio's|real|reyo)\b[\s,.!?]*/i;
export const STOP_RE = /^(?:(?:hey|ok|okay)\s+rio[\s,]*)?(?:stop|wait|cancel|never ?mind|shut up|quiet|be quiet|enough|that's enough|pause)\b/i;
export const FOLLOW_UP_MS = 7000; // after an answer, listen this long without the wake word
export const LISTEN_TIMEOUT_MS = 8000; // "Hey Rio" and then silence
export const BARGE_IN_WORDS = 2;
// A voice this much louder than Rio's own (echo from the speakers) makes Rio go quiet at once.
export const BARGE_IN_LOUDNESS = 3;
export const BARGE_IN_FLOOR = 0.45; // mic level 0..1
export const BARGE_IN_FRAMES = 3; // ~250 ms of loud voice, not a click or a cough

const SETTINGS_KEY = 'rio-settings';
export const DEFAULT_SETTINGS = {
  engine: 'auto', // auto | browser | whisper
  wakeWord: true,
  voiceURI: '',
  rate: 1.05,
  lang: 'en-IN',
  model: '',
  speak: true,
  voiceEngine: 'rio', // rio: streamed neural voice from the server; system: the browser's voices
  alwaysOn: false // hands-free was on last time: start it again on load
};

export function loadSettings() {
  try {
    const settings = { ...DEFAULT_SETTINGS, ...JSON.parse(localStorage.getItem(SETTINGS_KEY) || '{}') };
    // '' was "browser default", which picked US English for most Indian users.
    if (!settings.lang) settings.lang = DEFAULT_SETTINGS.lang;
    return settings;
  } catch (e) {
    return { ...DEFAULT_SETTINGS };
  }
}

export function saveSettings(settings) {
  try {
    localStorage.setItem(SETTINGS_KEY, JSON.stringify(settings));
  } catch (e) {
    /* storage unavailable: settings last for this session */
  }
}

export const SpeechRecognitionImpl = typeof window !== 'undefined'
  && (window.SpeechRecognition || window.webkitSpeechRecognition);
// Chrome's recogniser needs Google's servers; Electron ships the API without access to them.
export const browserSttAvailable = Boolean(SpeechRecognitionImpl) && !window.smartmom?.isDesktop;
export const ttsAvailable = typeof window !== 'undefined' && 'speechSynthesis' in window;

export const words = (text) => (text.toLowerCase().match(/[a-z0-9']+/g) || []);

// Text meant for the screen, made speakable.
export function speakable(text) {
  return text
    .replace(/```[\s\S]*?```/g, ' ')
    .replace(/\[([^\]]+)\]\([^)]+\)/g, '$1')
    .replace(/https?:\/\/\S+/g, 'the link')
    .replace(/[*_#`>|~]+/g, '')
    .replace(/\s+/g, ' ')
    .trim();
}

export function formatDuration(seconds) {
  const s = Math.max(0, Math.round(seconds));
  const h = Math.floor(s / 3600);
  const m = Math.floor((s % 3600) / 60);
  const sec = s % 60;
  return h ? `${h}:${String(m).padStart(2, '0')}:${String(sec).padStart(2, '0')}` : `${m}:${String(sec).padStart(2, '0')}`;
}
