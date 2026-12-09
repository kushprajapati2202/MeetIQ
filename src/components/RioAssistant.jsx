import React, { useEffect, useRef, useState, useSyncExternalStore } from 'react';
import AiMarkdown from './AiMarkdown';
import { RioLive, RioWave } from './RioVisuals';
import { jsonFetch } from '../lib/ai';
import { getRio, browserSttAvailable, ttsAvailable, formatDuration } from '../lib/rioVoice';
import { Mic, Stop, Send, Trash, Plus, Clock, Book, Globe, X, Sparkles, Volume, Cpu } from './Icons';

const API = '/api/rio';

const SUGGESTIONS = [
  "What's the weather today?",
  'Set a timer for 5 minutes',
  'What are my open action items?',
  'Tell me a fun fact',
  'Remember that I prefer short answers',
  'Open YouTube'
];

const TOOL_NAMES = {
  get_weather: 'Weather', web_search: 'Web search', search_meetings: 'Meetings', list_action_items: 'Action items',
  calculate: 'Calculator', remember: 'Memory', forget: 'Memory', open_website: 'Opened', set_timer: 'Timer',
  navigate: 'Opened'
};

export function useRio() {
  const rio = getRio();
  return [useSyncExternalStore((fn) => rio.subscribe(fn), rio.getSnapshot), rio];
}

export function statusText(snap) {
  if (snap.paused) return 'Paused while a meeting is recording';
  switch (snap.state) {
    case 'wake': return 'Say “Hey Rio”…';
    case 'listening': return snap.interim && snap.interim !== '…' ? snap.interim : 'Listening…';
    case 'thinking': return snap.tool ? `${snap.tool}…` : 'Thinking…';
    case 'speaking': return snap.held ? 'Listening to you…' : 'Speaking — talk to interrupt';
    default: return 'Tap the mic and ask anything';
  }
}

export function Orb({ snap, size = 168, onClick }) {
  const scale = 1 + (['listening', 'wake', 'speaking'].includes(snap.state) ? snap.level * 0.18 : 0);
  const iconSize = Math.max(20, size / 5);
  return (
    <button
      type="button"
      className={`rio-orb rio-orb--${snap.state}`}
      style={{ '--orb-size': `${size}px`, '--orb-scale': scale }}
      onClick={onClick}
      aria-label={snap.state === 'off' ? 'Ask Rio' : 'Stop'}
    >
      <span className="rio-orb__halo" />
      <span className="rio-orb__core" />
      <span className="rio-orb__icon">
        {snap.state === 'thinking' ? <span className="spinner" /> : snap.state === 'speaking' ? <Volume size={iconSize} /> : <Mic size={iconSize} />}
      </span>
    </button>
  );
}

function Timers({ timers, onCancel }) {
  const [, tick] = useState(0);
  useEffect(() => {
    if (!timers.length) return undefined;
    const id = setInterval(() => tick((n) => n + 1), 1000);
    return () => clearInterval(id);
  }, [timers.length]);
  if (!timers.length) return null;
  return (
    <section className="card">
      <div className="card__head">
        <div className="card__title"><Clock size={16} /> Timers</div>
      </div>
      <div className="card__body stack gap-8">
        {timers.map((t) => (
          <div key={t.id} className="rio-timer">
            <span className="rio-timer__time mono">{formatDuration((t.endsAt - Date.now()) / 1000)}</span>
            <span className="grow muted">{t.label}</span>
            <button className="icon-btn" onClick={() => onCancel(t.id)} title="Cancel timer" aria-label="Cancel timer">
              <X size={15} />
            </button>
          </div>
        ))}
      </div>
    </section>
  );
}

function Conversations({ snap, rio, showToast }) {
  const [items, setItems] = useState([]);
  useEffect(() => {
    jsonFetch(`${API}/conversations`).then(setItems).catch(() => {});
  }, [snap.conversationsVersion]);

  const remove = async (id) => {
    try {
      await jsonFetch(`${API}/conversations/${id}`, { method: 'DELETE' });
      setItems((prev) => prev.filter((c) => c.id !== id));
      if (id === snap.conversationId) rio.newConversation();
    } catch (e) {
      showToast?.(e.message, 'error');
    }
  };

  return (
    <section className="card">
      <div className="card__head">
        <div className="card__title">Conversations</div>
        <div className="card__actions">
          <button className="btn btn--ghost btn--sm" onClick={() => rio.newConversation()}>
            <Plus size={14} /> New
          </button>
        </div>
      </div>
      <div className="rio-list">
        {items.length === 0 && <p className="subtle rio-list__empty">No conversations yet.</p>}
        {items.map((c) => (
          <div key={c.id} className={`rio-list__item ${c.id === snap.conversationId ? 'is-active' : ''}`}>
            <button className="grow rio-list__title" onClick={() => rio.openConversation(c.id).catch((e) => showToast?.(e.message, 'error'))}>
              {c.title || 'Untitled'}
            </button>
            <button className="icon-btn" onClick={() => remove(c.id)} title="Delete conversation" aria-label="Delete conversation">
              <Trash size={14} />
            </button>
          </div>
        ))}
      </div>
    </section>
  );
}

function Memory({ snap, showToast }) {
  const [items, setItems] = useState([]);
  const [draft, setDraft] = useState('');
  const load = () => jsonFetch(`${API}/memory`).then(setItems).catch(() => {});
  useEffect(() => { load(); }, [snap.memoryVersion]);

  const add = async (e) => {
    e.preventDefault();
    if (!draft.trim()) return;
    try {
      await jsonFetch(`${API}/memory`, { method: 'POST', body: JSON.stringify({ fact: draft.trim() }) });
      setDraft('');
      load();
    } catch (err) {
      showToast?.(err.message, 'error');
    }
  };

  const remove = async (id) => {
    await jsonFetch(`${API}/memory/${id}`, { method: 'DELETE' }).catch(() => {});
    setItems((prev) => prev.filter((m) => m.id !== id));
  };

  return (
    <section className="card">
      <div className="card__head">
        <div>
          <div className="card__title"><Book size={16} /> Memory</div>
          <div className="card__desc">Rio uses these in every conversation</div>
        </div>
      </div>
      <div className="rio-list">
        {items.length === 0 && <p className="subtle rio-list__empty">Say “remember that …” to add one.</p>}
        {items.map((m) => (
          <div key={m.id} className="rio-list__item">
            <span className="grow rio-list__fact">{m.fact}</span>
            <button className="icon-btn" onClick={() => remove(m.id)} title="Forget" aria-label="Forget">
              <Trash size={14} />
            </button>
          </div>
        ))}
      </div>
      <form className="chat__input" onSubmit={add}>
        <input className="field" placeholder="Add a fact…" value={draft} onChange={(e) => setDraft(e.target.value)} aria-label="New fact" />
        <button className="btn btn--ghost" type="submit" disabled={!draft.trim()}><Plus size={14} /></button>
      </form>
    </section>
  );
}

function Settings({ snap, rio, availableModels }) {
  const voices = rio.voices();
  const s = snap.settings;
  const set = (patch) => rio.updateSettings(patch);
  const english = voices.filter((v) => v.lang?.toLowerCase().startsWith((s.lang || navigator.language || 'en').slice(0, 2).toLowerCase()));
  const voiceList = english.length ? english : voices;

  return (
    <section className="card">
      <div className="card__head">
        <div className="card__title"><Cpu size={16} /> Settings</div>
      </div>
      <div className="card__body stack gap-14">
        <label className="stack gap-6">
          <span className="field-label">Speech recognition</span>
          <select className="field" value={s.engine} onChange={(e) => set({ engine: e.target.value })}>
            <option value="auto">Automatic</option>
            <option value="browser" disabled={!browserSttAvailable}>Browser (fast, sends audio to Google)</option>
            <option value="whisper">Local Whisper (private, offline)</option>
          </select>
          <span className="subtle rio-hint">
            Using {snap.recognizer === 'whisper' ? 'local Whisper' : 'the browser recogniser'}
            {!browserSttAvailable && ' (browser recognition is not available here)'}
          </span>
        </label>

        <label className="row gap-8 rio-check">
          <input type="checkbox" checked={s.wakeWord} onChange={(e) => set({ wakeWord: e.target.checked })} />
          Wake word “Hey Rio” in hands-free mode
        </label>
        <label className="row gap-8 rio-check">
          <input type="checkbox" checked={s.speak} onChange={(e) => set({ speak: e.target.checked })} disabled={!ttsAvailable} />
          Speak answers aloud
        </label>

        <label className="stack gap-6">
          <span className="field-label">Voice</span>
          {snap.voiceAvailable && s.voiceEngine === 'system' && (
            <span className="subtle rio-hint">System voices start after the text; Rio's live voice talks as it thinks.</span>
          )}
          <select
            className="field"
            value={snap.voiceAvailable && s.voiceEngine !== 'system' ? '__rio' : s.voiceURI}
            onChange={(e) => set(e.target.value === '__rio' ? { voiceEngine: 'rio' } : { voiceEngine: 'system', voiceURI: e.target.value })}
            disabled={!ttsAvailable && !snap.voiceAvailable}
          >
            {snap.voiceAvailable && <option value="__rio">Rio live voice (starts instantly)</option>}
            <option value="">System default</option>
            {voiceList.map((v) => <option key={v.voiceURI} value={v.voiceURI}>{v.name} ({v.lang})</option>)}
          </select>
        </label>

        <label className="stack gap-6">
          <span className="field-label">Speed · {s.rate.toFixed(2)}×</span>
          <input type="range" min="0.7" max="1.6" step="0.05" value={s.rate} onChange={(e) => set({ rate: Number(e.target.value) })} />
        </label>

        <label className="stack gap-6">
          <span className="field-label">Language</span>
          <select className="field" value={s.lang} onChange={(e) => set({ lang: e.target.value })}>
            <option value="en-IN">English (India)</option>
            <option value="en-US">English (US)</option>
            <option value="en-GB">English (UK)</option>
          </select>
        </label>

        <label className="stack gap-6">
          <span className="field-label">Model</span>
          <select className="field" value={s.model} onChange={(e) => set({ model: e.target.value })}>
            <option value="">Default (server setting)</option>
            {availableModels.map((m) => <option key={m} value={m}>{m}</option>)}
          </select>
        </label>
      </div>
    </section>
  );
}

export default function RioAssistant({ availableModels = [], showToast, focusMode, onToggleFocus }) {
  const [snap, rio] = useRio();
  const [input, setInput] = useState('');
  const scrollRef = useRef(null);

  useEffect(() => {
    if (scrollRef.current) scrollRef.current.scrollTop = scrollRef.current.scrollHeight;
  }, [snap.messages]);

  // Space bar talks, Escape stops.
  useEffect(() => {
    const onKey = (e) => {
      const typing = ['INPUT', 'TEXTAREA', 'SELECT'].includes(document.activeElement?.tagName);
      if (e.code === 'Space' && !typing && !e.repeat) {
        e.preventDefault();
        rio.pushToTalk();
      } else if (e.key === 'Escape') {
        rio.interrupt();
      }
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [rio]);

  const busy = ['thinking', 'speaking'].includes(snap.state);
  const onOrb = () => {
    if (busy) rio.interrupt();
    else if (snap.state === 'listening' && !snap.handsFree) rio.stopAll();
    else rio.pushToTalk();
  };

  const submit = (e) => {
    e.preventDefault();
    if (!input.trim()) return;
    rio.ask(input);
    setInput('');
  };

  return (
    <div className={`rio rise ${focusMode ? 'rio--focus' : ''}`}>
      <div className="rio__main stack gap-18">
        <section className="card rio-stage">
          <div className="rio-stage__top">
            <RioLive snap={snap} />
            <span className={`chip ${snap.handsFree ? 'chip--success' : ''}`}>
              {snap.handsFree ? (snap.settings.wakeWord ? 'Hands-free · “Hey Rio”' : 'Hands-free · conversation') : 'Push to talk'}
            </span>
            <span className="chip">{snap.recognizer === 'whisper' ? 'Local Whisper' : 'Browser speech'}</span>
            <div className="card__actions">
              {onToggleFocus && (
                <button className="btn btn--quiet btn--sm" onClick={onToggleFocus}>
                  {focusMode ? 'Exit focus' : 'Focus mode'}
                </button>
              )}
            </div>
          </div>

          <Orb snap={snap} onClick={onOrb} size={focusMode ? 220 : 168} />
          <RioWave snap={snap} height={focusMode ? 110 : 84} />
          <p className={`rio-status ${snap.state === 'listening' && snap.interim ? 'is-live' : ''}`} aria-live="polite">
            {statusText(snap)}
          </p>
          {snap.error && <p className="rio-error">{snap.error}</p>}
          {snap.audioBlocked && <p className="rio-hint-live">Click anywhere on the page to start listening.</p>}

          <div className="row gap-8 wrap rio-stage__controls">
            <button className={`btn ${snap.handsFree ? 'btn--ghost' : 'btn--primary'}`}
              onClick={() => (snap.handsFree ? rio.stopHandsFree() : rio.startHandsFree())} disabled={snap.paused}>
              <Sparkles size={15} />
              {snap.handsFree ? 'Stop hands-free' : 'Start hands-free'}
            </button>
            <button className="btn btn--ghost" onClick={() => rio.pushToTalk()} disabled={snap.paused}>
              <Mic size={15} /> Talk <kbd className="rio-kbd">Space</kbd>
            </button>
            {busy && (
              <button className="btn btn--ghost" onClick={() => rio.interrupt()}>
                <Stop size={14} /> Stop <kbd className="rio-kbd">Esc</kbd>
              </button>
            )}
          </div>
        </section>

        <section className="card">
          <div className="chat rio-chat" ref={scrollRef}>
            {snap.messages.length === 0 ? (
              <div className="chat__intro">
                <p className="muted">Talk or type. Try:</p>
                <div className="row wrap gap-8">
                  {SUGGESTIONS.map((q) => (
                    <button key={q} className="chip chip--button" onClick={() => rio.ask(q)}>{q}</button>
                  ))}
                </div>
              </div>
            ) : (
              snap.messages.map((m, i) => (
                <div key={i} className={`bubble bubble--${m.role} ${m.error ? 'is-error' : ''}`}>
                  {m.role === 'user' ? (m.unclear ? <span title="Rio wasn't sure it heard this right">{m.content} ?</span> : m.content) : (
                    <>
                      {m.tools?.length > 0 && (
                        <div className="row wrap gap-6 rio-tools">
                          {[...new Set(m.tools)].map((t) => <span key={t} className="chip chip--accent">{TOOL_NAMES[t] || t}</span>)}
                        </div>
                      )}
                      {m.content ? (
                        <AiMarkdown text={m.content} className="markdown-body markdown-body--compact" />
                      ) : (
                        <span className="row gap-8 subtle"><span className="spinner" /> {snap.tool || 'Thinking'}…</span>
                      )}
                      {m.link && (
                        <a className="btn btn--ghost btn--sm rio-link" href={m.link} target="_blank" rel="noreferrer">
                          <Globe size={14} /> Open {new URL(m.link).hostname.replace(/^www\./, '')}
                        </a>
                      )}
                    </>
                  )}
                </div>
              ))
            )}
          </div>
          <form className="chat__input" onSubmit={submit}>
            <input className="field" placeholder="Type to Rio…" value={input} onChange={(e) => setInput(e.target.value)} aria-label="Message to Rio" />
            <button className="btn btn--primary" type="submit" disabled={!input.trim()}>
              <Send size={14} />
            </button>
          </form>
        </section>
      </div>

      {!focusMode && (
        <aside className="rio__side stack gap-18">
          <Timers timers={snap.timers} onCancel={(id) => rio.cancelTimer(id)} />
          <Conversations snap={snap} rio={rio} showToast={showToast} />
          <Memory snap={snap} showToast={showToast} />
          <Settings snap={snap} rio={rio} availableModels={availableModels} />
        </aside>
      )}
    </div>
  );
}
