import React, { useState, useRef, useEffect } from 'react';
import AiMarkdown from './AiMarkdown';
import { streamText } from '../lib/ai';
import { MessageSquare, Send, Trash, Stop } from './Icons';

const SUGGESTIONS = [
  'What were the main decisions?',
  'Who owns which next steps?',
  'Were any risks or blockers raised?',
  'Summarise this meeting in 3 bullets.'
];

export default function MeetingChat({ meetingId, model, hasTranscript, onJumpToTime, showToast }) {
  const [messages, setMessages] = useState([]);
  const [input, setInput] = useState('');
  const [busy, setBusy] = useState(false);
  const abortRef = useRef(null);
  const scrollRef = useRef(null);

  // A new meeting starts a new conversation.
  useEffect(() => {
    abortRef.current?.abort();
    setMessages([]);
    setInput('');
  }, [meetingId]);

  useEffect(() => {
    if (scrollRef.current) scrollRef.current.scrollTop = scrollRef.current.scrollHeight;
  }, [messages]);

  const send = async (question) => {
    const text = (question ?? input).trim();
    if (!text || busy) return;
    const history = [...messages, { role: 'user', content: text }];
    setMessages([...history, { role: 'assistant', content: '', pending: true }]);
    setInput('');
    setBusy(true);
    const controller = new AbortController();
    abortRef.current = controller;

    const setReply = (content, extra = {}) =>
      setMessages((prev) => [...prev.slice(0, -1), { role: 'assistant', content, ...extra }]);

    try {
      const answer = await streamText(
        `/api/meetings/${meetingId}/chat`,
        { messages: history.map(({ role, content }) => ({ role, content })), model_name: model },
        (soFar) => setReply(soFar, { pending: true }),
        controller.signal
      );
      setReply(answer || '_No answer._');
    } catch (err) {
      if (err.name === 'AbortError') {
        setMessages((prev) => {
          const last = prev[prev.length - 1];
          return [...prev.slice(0, -1), { ...last, pending: false, content: last.content || '_Stopped._' }];
        });
      } else {
        setReply(`⚠️ ${err.message}`, { error: true });
        showToast && showToast(err.message, 'error');
      }
    } finally {
      setBusy(false);
      abortRef.current = null;
    }
  };

  return (
    <section className="card">
      <div className="card__head">
        <div>
          <div className="card__title">
            <MessageSquare size={17} />
            Ask this meeting
          </div>
          <div className="card__desc">Answers come from the transcript · click a time to play it</div>
        </div>
        {messages.length > 0 && (
          <div className="card__actions">
            <button className="btn btn--ghost btn--sm" onClick={() => setMessages([])} disabled={busy}>
              <Trash size={14} />
              Clear
            </button>
          </div>
        )}
      </div>

      {!hasTranscript ? (
        <div className="empty">
          <span className="empty__icon"><MessageSquare size={22} /></span>
          <h3>No transcript yet</h3>
          <p>Generate the transcript first, then ask anything about the meeting.</p>
        </div>
      ) : (
        <>
          <div className="chat" ref={scrollRef}>
            {messages.length === 0 ? (
              <div className="chat__intro">
                <p className="muted">Ask a question about what was said. For example:</p>
                <div className="row wrap gap-8">
                  {SUGGESTIONS.map((s) => (
                    <button key={s} className="chip chip--button" onClick={() => send(s)}>{s}</button>
                  ))}
                </div>
              </div>
            ) : (
              messages.map((m, i) => (
                <div key={i} className={`bubble bubble--${m.role} ${m.error ? 'is-error' : ''}`}>
                  {m.role === 'user' ? (
                    m.content
                  ) : m.content ? (
                    <AiMarkdown text={m.content} onTime={onJumpToTime} className="markdown-body markdown-body--compact" />
                  ) : (
                    <span className="row gap-8 subtle"><span className="spinner" /> Reading the transcript…</span>
                  )}
                </div>
              ))
            )}
          </div>

          <form
            className="chat__input"
            onSubmit={(e) => {
              e.preventDefault();
              send();
            }}
          >
            <input
              className="field"
              placeholder="Ask about this meeting…"
              value={input}
              onChange={(e) => setInput(e.target.value)}
              disabled={busy}
              aria-label="Question"
            />
            {busy ? (
              <button type="button" className="btn btn--ghost" onClick={() => abortRef.current?.abort()}>
                <Stop size={14} />
                Stop
              </button>
            ) : (
              <button type="submit" className="btn btn--primary" disabled={!input.trim()}>
                <Send size={14} />
                Ask
              </button>
            )}
          </form>
        </>
      )}
    </section>
  );
}
