// Panels shown while recording: marked moments, the live transcript and the
// running summary. Presentational only; the recorder owns the state.
import React from 'react';
import AiMarkdown from './AiMarkdown';
import { Bell, Sparkles, Trash } from './Icons';

export const stamp = (secs) => {
  const m = Math.floor(secs / 60);
  const s = Math.floor(secs % 60);
  return `${m.toString().padStart(2, '0')}:${s.toString().padStart(2, '0')}`;
};

export function MarksPanel({ marks, markText, setMarkText, onAdd, onUpdate, onRemove }) {
  return (
    <section className="card">
      <div className="card__head">
        <div>
          <div className="card__title"><Bell size={17} /> Marked moments</div>
          <div className="card__desc">Press M or “Mark” to flag a moment; notes are included in the minutes</div>
        </div>
      </div>
      <div className="card__body stack gap-10">
        <form
          className="row gap-8"
          onSubmit={(e) => {
            e.preventDefault();
            if (!markText.trim()) return;
            onAdd(markText.trim());
            setMarkText('');
          }}
        >
          <input className="field" placeholder="Type a note and press Enter — e.g. “Decision: ship Friday”"
            value={markText} onChange={(e) => setMarkText(e.target.value)} />
          <button className="btn btn--ghost" type="submit" disabled={!markText.trim()}>Add</button>
        </form>
        {marks.map((m) => (
          <div key={m.id} className="row gap-8 mark">
            <span className="line__time">{stamp(m.time_seconds)}</span>
            <input className="field field--inline grow" placeholder="Add a note (optional)"
              defaultValue={m.text} onBlur={(e) => e.target.value !== m.text && onUpdate(m, e.target.value)} />
            <button className="btn btn--quiet btn--sm btn--icon" onClick={() => onRemove(m)} aria-label="Remove mark">
              <Trash size={13} />
            </button>
          </div>
        ))}
      </div>
    </section>
  );
}

export function LiveTranscriptPanel({ segments, busy, warning, readerRef }) {
  return (
    <section className="card">
      <div className="card__head">
        <div>
          <div className="card__title">Live transcript</div>
          <div className="card__desc">
            {warning || 'New lines appear about a minute after they are spoken.'}
          </div>
        </div>
        {busy && (
          <div className="card__actions">
            <span className="chip chip--info">
              <span className="spinner" />
              Transcribing
            </span>
          </div>
        )}
      </div>
      {segments.length === 0 ? (
        <div className="card__body subtle">Waiting for the first minute of speech…</div>
      ) : (
        <div className="reader" ref={readerRef}>
          {segments.map((seg) => (
            <div key={seg.id} className="line">
              <span className="line__time">{stamp(seg.start_time)}</span>
              {seg.text}
            </div>
          ))}
        </div>
      )}
    </section>
  );
}

export function LiveSummaryPanel({ summary, busy }) {
  return (
    <section className="card">
      <div className="card__head">
        <div>
          <div className="card__title"><Sparkles size={17} /> Running summary</div>
          <div className="card__desc">Updated about every minute by the local model while you record</div>
        </div>
        {busy && (
          <div className="card__actions">
            <span className="chip chip--info"><span className="spinner" /> Updating</span>
          </div>
        )}
      </div>
      <div className="card__body">
        {summary
          ? <AiMarkdown text={summary} className="markdown-body markdown-body--compact" />
          : <span className="subtle">Writing the first summary…</span>}
      </div>
    </section>
  );
}
