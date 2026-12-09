import React, { useState, useRef } from 'react';
import AiMarkdown from './AiMarkdown';
import { jsonFetch, streamEvents, stamp } from '../lib/ai';
import { Search, Sparkles, Calendar, Clock, Stop } from './Icons';

const EXAMPLES = [
  'What did we decide about the API?',
  'Which deadlines were mentioned?',
  'Any security issues raised?'
];

export default function SearchView({ model, onOpenMeeting, showToast }) {
  const [query, setQuery] = useState('');
  const [mode, setMode] = useState('ask'); // ask, search
  const [hits, setHits] = useState(null);
  const [answer, setAnswer] = useState('');
  const [sources, setSources] = useState([]);
  const [busy, setBusy] = useState(false);
  const abortRef = useRef(null);

  const run = async (q = query) => {
    const text = q.trim();
    if (!text || busy) return;
    setQuery(text);
    setBusy(true);
    setHits(null);
    setAnswer('');
    setSources([]);
    try {
      if (mode === 'search') {
        const data = await jsonFetch(`/api/search?q=${encodeURIComponent(text)}&limit=20`);
        setHits(data.hits);
      } else {
        const controller = new AbortController();
        abortRef.current = controller;
        let soFar = '';
        await streamEvents('/api/search/ask', { question: text, model_name: model }, (e) => {
          if (e.type === 'sources') setSources(e.sources);
          if (e.type === 'token') {
            soFar += e.text;
            setAnswer(soFar);
          }
        }, controller.signal);
      }
    } catch (err) {
      if (err.name !== 'AbortError') showToast && showToast(err.message, 'error');
    } finally {
      setBusy(false);
    }
  };

  const openSource = (n) => {
    const s = sources[n - 1];
    if (s) onOpenMeeting(s.meeting_id, s.start_time);
  };

  const renderHit = (h, i, numbered) => (
    <button key={`${h.meeting_id}-${h.start_time}`} className="hit" onClick={() => onOpenMeeting(h.meeting_id, h.start_time)}>
      <div className="hit__head">
        {numbered && <span className="hit__num">{i + 1}</span>}
        <span className="hit__title">{h.meeting_title}</span>
        <span className="hit__meta"><Calendar size={12} /> {h.meeting_date}</span>
        <span className="hit__meta"><Clock size={12} /> {stamp(h.start_time)}</span>
      </div>
      <p className="hit__text">{h.text}</p>
    </button>
  );

  return (
    <div className="stack gap-14 rise">
      <div className="page-head">
        <div>
          <h1>Search meetings</h1>
          <p>Find what was said in any meeting, by meaning rather than exact words, or ask a question and get an answer with sources.</p>
        </div>
      </div>

      <form
        className="card card__body stack gap-10"
        onSubmit={(e) => {
          e.preventDefault();
          run();
        }}
      >
        <div className="row gap-10">
          <div className="segmented">
            <button type="button" className={mode === 'ask' ? 'is-active' : ''} onClick={() => setMode('ask')}>
              <Sparkles size={13} /> Ask
            </button>
            <button type="button" className={mode === 'search' ? 'is-active' : ''} onClick={() => setMode('search')}>
              <Search size={13} /> Search
            </button>
          </div>
          <input
            className="field grow"
            placeholder={mode === 'ask' ? 'Ask a question about your meetings…' : 'Search transcripts…'}
            value={query}
            onChange={(e) => setQuery(e.target.value)}
            autoFocus
          />
          {busy && mode === 'ask' ? (
            <button type="button" className="btn btn--ghost" onClick={() => abortRef.current?.abort()}>
              <Stop size={14} /> Stop
            </button>
          ) : (
            <button type="submit" className="btn btn--primary" disabled={!query.trim() || busy}>
              {busy ? <span className="spinner" /> : mode === 'ask' ? <Sparkles size={15} /> : <Search size={15} />}
              {mode === 'ask' ? 'Ask' : 'Search'}
            </button>
          )}
        </div>
        {!hits && !answer && !busy && (
          <div className="row wrap gap-8">
            {EXAMPLES.map((e) => (
              <button type="button" key={e} className="chip chip--button" onClick={() => run(e)}>{e}</button>
            ))}
          </div>
        )}
      </form>

      {mode === 'ask' && (answer || (busy && !answer)) && (
        <section className="card">
          <div className="card__head">
            <div className="card__title"><Sparkles size={17} /> Answer</div>
          </div>
          <div className="card__body">
            {answer ? (
              <AiMarkdown text={answer} onSource={openSource} className="markdown-body markdown-body--compact" />
            ) : (
              <p className="row gap-8 subtle"><span className="spinner" /> Searching your meetings…</p>
            )}
          </div>
        </section>
      )}

      {mode === 'ask' && sources.length > 0 && (
        <div className="stack gap-8">
          <div className="nav-label" style={{ padding: 0 }}>Sources</div>
          {sources.map((h, i) => renderHit(h, i, true))}
        </div>
      )}

      {mode === 'search' && hits && (
        hits.length === 0 ? (
          <div className="card">
            <div className="empty">
              <span className="empty__icon"><Search size={20} /></span>
              <h3>Nothing found</h3>
              <p>No transcript passages match “{query}”.</p>
            </div>
          </div>
        ) : (
          <div className="stack gap-8">
            <div className="subtle" style={{ fontSize: '0.8rem' }}>
              {hits.length} passage{hits.length === 1 ? '' : 's'}
              {hits[0]?.mode === 'keyword' ? ' · keyword match (embedding model unavailable)' : ' · ranked by meaning'}
            </div>
            {hits.map((h, i) => renderHit(h, i, false))}
          </div>
        )
      )}
    </div>
  );
}
