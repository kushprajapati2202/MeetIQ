import React, { useState } from 'react';
import { Tag, Layers, Edit, Refresh } from './Icons';

export default function InsightsBar({
  insights, meetingTitle, playbackTime, onJumpToTime, onRename, onRegenerate, isRegenerating
}) {
  const [dismissed, setDismissed] = useState(false);
  const { tags = [], chapters = [], suggested_title: suggested = '' } = insights || {};
  if (!tags.length && !chapters.length && !suggested) return null;

  // The chapter being played: the last one that starts at or before the playhead.
  let current = -1;
  if (playbackTime != null) {
    chapters.forEach((c, i) => {
      if (c.start <= playbackTime + 0.5) current = i;
    });
  }
  const showSuggestion = suggested && !dismissed && suggested.toLowerCase() !== (meetingTitle || '').toLowerCase();

  return (
    <div className="insights">
      {(tags.length > 0 || showSuggestion) && (
        <div className="row wrap gap-8">
          {tags.length > 0 && <Tag size={14} className="subtle" />}
          {tags.map((t) => <span key={t} className="chip">{t}</span>)}
          {showSuggestion && (
            <span className="insights__suggest">
              Suggested title: <strong>{suggested}</strong>
              <button className="btn btn--ghost btn--sm" onClick={() => onRename(suggested)}>
                <Edit size={13} />
                Use it
              </button>
              <button className="btn btn--quiet btn--sm" onClick={() => setDismissed(true)}>Dismiss</button>
            </span>
          )}
          <button className="btn btn--quiet btn--sm" style={{ marginLeft: 'auto' }} onClick={onRegenerate} disabled={isRegenerating}
            title="Regenerate chapters and tags">
            {isRegenerating ? <span className="spinner" /> : <Refresh size={13} />}
          </button>
        </div>
      )}

      {chapters.length > 0 && (
        <div className="chapters" role="list" aria-label="Chapters">
          <Layers size={14} className="subtle" />
          {chapters.map((c, i) => (
            <button
              key={`${c.start}-${i}`}
              role="listitem"
              className={`chapter ${i === current ? 'is-current' : ''}`}
              onClick={() => onJumpToTime(c.start)}
              title={`Play from ${c.label}`}
            >
              <span className="chapter__time">{c.label}</span>
              {c.title}
            </button>
          ))}
        </div>
      )}
    </div>
  );
}
