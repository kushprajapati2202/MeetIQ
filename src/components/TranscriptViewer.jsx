import React, { useState, useEffect, useRef, useMemo } from 'react';
import { Quote, Copy, Check, Refresh, Mic, Search, X, ChevronDown, Wand, Undo, Book, Bell } from './Icons';

const stamp = (t) => {
  const m = Math.floor(t / 60);
  const s = Math.floor(t % 60);
  return `${m}:${s.toString().padStart(2, '0')}`;
};

// Tokens for a line, with timings when Whisper gave them. Joining the token
// text with single spaces yields the string that search offsets refer to.
const lineTokens = (item) =>
  item.words && item.words.length > 0
    ? item.words.map((w) => ({ text: w.word.trim(), start: w.start, end: w.end }))
    : item.text.split(' ').map((text) => ({ text }));

// Splits `text` (which begins at `offset` in the line) into plain and highlighted pieces.
const highlight = (text, offset, ranges, currentMatch) => {
  const out = [];
  let pos = 0;
  ranges.forEach((r) => {
    const from = Math.max(r.start - offset, 0);
    const to = Math.min(r.end - offset, text.length);
    if (to <= from || from < pos) return;
    if (from > pos) out.push(text.slice(pos, from));
    out.push(
      <mark key={from} className={`hl ${r.index === currentMatch ? 'is-current' : ''}`}>
        {text.slice(from, to)}
      </mark>
    );
    pos = to;
  });
  if (pos === 0) return text;
  if (pos < text.length) out.push(text.slice(pos));
  return out;
};

export default function TranscriptViewer({
  transcript, onGenerateTranscript, isGenerating, playbackTime, onJumpToTime, showToast,
  onCleanup, onRevertCleanup, cleanup, onOpenGlossary, notes = [], hostName = ''
}) {
  const speakerName = (s) => (s === 'me' ? hostName || 'You' : s === 'them' ? 'Others' : '');
  const [copied, setCopied] = useState(false);
  const [query, setQuery] = useState('');
  const [currentMatch, setCurrentMatch] = useState(0);
  const activeLineRef = useRef(null);
  const readerRef = useRef(null);
  const hasTranscript = transcript && transcript.length > 0;
  const cleanedCount = hasTranscript ? transcript.filter((t) => t.cleaned).length : 0;
  const needle = query.trim().toLowerCase();

  // Per-line match ranges, each tagged with its position in the overall match list.
  const { matchesByLine, matchCount } = useMemo(() => {
    const byLine = {};
    let count = 0;
    if (!needle || !hasTranscript) return { matchesByLine: byLine, matchCount: 0 };
    transcript.forEach((item) => {
      const haystack = lineTokens(item).map((t) => t.text).join(' ').toLowerCase();
      let at = haystack.indexOf(needle);
      while (at !== -1) {
        (byLine[item.id] ||= []).push({ start: at, end: at + needle.length, index: count++ });
        at = haystack.indexOf(needle, at + needle.length);
      }
    });
    return { matchesByLine: byLine, matchCount: count };
  }, [transcript, needle, hasTranscript]);

  useEffect(() => {
    setCurrentMatch(0);
  }, [needle]);

  useEffect(() => {
    if (!matchCount || !readerRef.current) return;
    const el = readerRef.current.querySelector('mark.hl.is-current');
    if (el) el.scrollIntoView({ behavior: 'smooth', block: 'center' });
  }, [currentMatch, matchCount, needle]);

  useEffect(() => {
    // Don't yank the view away from search results while the user is browsing them.
    if (needle) return;
    if (activeLineRef.current) {
      activeLineRef.current.scrollIntoView({ behavior: 'smooth', block: 'nearest' });
    }
  }, [playbackTime, needle]);

  const stepMatch = (dir) => {
    if (!matchCount) return;
    setCurrentMatch((i) => (i + dir + matchCount) % matchCount);
  };

  const handleSearchKey = (e) => {
    if (e.key === 'Enter') {
      e.preventDefault();
      stepMatch(e.shiftKey ? -1 : 1);
    } else if (e.key === 'Escape') {
      setQuery('');
    }
  };

  const handleCopyTranscript = () => {
    if (!hasTranscript) return;
    navigator.clipboard.writeText(transcript.map((t) => t.text).join('\n'));
    setCopied(true);
    if (showToast) showToast('Transcript copied to clipboard.', 'success');
    setTimeout(() => setCopied(false), 2000);
  };

  const wordClass = (start, end) => {
    if (playbackTime === null || playbackTime === undefined) return 'word';
    if (playbackTime >= start && playbackTime <= end + 0.15) return 'word is-now';
    if (playbackTime > end + 0.15) return 'word is-spoken';
    return 'word';
  };

  const renderWords = (item, isLineActive) => {
    const tokens = lineTokens(item);
    const ranges = matchesByLine[item.id] || [];
    const timed = item.words && item.words.length > 0;

    if (!timed && !isLineActive && ranges.length === 0) return item.text;

    // Fallback: interpolate evenly across the segment when word timings are absent.
    let activeIndex = -1;
    if (!timed && isLineActive) {
      const duration = Math.max(0.5, item.end_time - item.start_time);
      const progress = Math.min(1, Math.max(0, playbackTime - item.start_time) / duration);
      activeIndex = Math.floor(progress * tokens.length);
    }

    let offset = 0;
    // A real space between spans keeps mouse-selected text copyable.
    return tokens.map((tok, i) => {
      const tokOffset = offset;
      offset += tok.text.length + 1;
      const content = highlight(tok.text, tokOffset, ranges, currentMatch);

      if (timed) {
        return (
          <React.Fragment key={i}>
            <span
              className={wordClass(tok.start, tok.end)}
              onClick={(e) => {
                e.stopPropagation();
                onJumpToTime && onJumpToTime(tok.start);
              }}
              title={`Jump to ${stamp(tok.start)}`}
            >
              {content}
            </span>{' '}
          </React.Fragment>
        );
      }

      if (!isLineActive) {
        return (
          <React.Fragment key={i}>
            {content}{' '}
          </React.Fragment>
        );
      }

      return (
        <React.Fragment key={i}>
          <span className={`word ${i === activeIndex ? 'is-now' : i < activeIndex ? 'is-spoken' : ''}`}>
            {content}
          </span>{' '}
        </React.Fragment>
      );
    });
  };

  return (
    <section className="card">
      <div className="card__head">
        <div>
          <div className="card__title">
            <Quote size={17} />
            Transcript
          </div>
          <div className="card__desc">Word-level sync — click any word to jump the audio</div>
        </div>

        <div className="card__actions">
          <button className="btn btn--ghost btn--sm btn--icon" onClick={onOpenGlossary}
            title="Glossary: names and terms to spell correctly" aria-label="Glossary">
            <Book size={14} />
          </button>
          {hasTranscript && (
            <>
              {cleanedCount > 0 && !cleanup && (
                <button className="btn btn--ghost btn--sm btn--icon" onClick={onRevertCleanup}
                  title={`Undo the AI corrections (${cleanedCount} lines)`} aria-label="Revert clean-up">
                  <Undo size={14} />
                </button>
              )}
              {onCleanup && (
                <button className="btn btn--ghost btn--sm" onClick={onCleanup} disabled={Boolean(cleanup) || isGenerating}
                  title="Fix misheard words, glossary spellings and punctuation with the local model">
                  {cleanup ? <span className="spinner" /> : <Wand size={14} />}
                  {cleanup ? 'Cleaning…' : 'Clean up'}
                </button>
              )}
              <button className="btn btn--ghost btn--sm" onClick={handleCopyTranscript}>
                {copied ? <Check size={14} /> : <Copy size={14} />}
                {copied ? 'Copied' : 'Copy'}
              </button>
              <button
                className="btn btn--ghost btn--sm"
                onClick={onGenerateTranscript}
                disabled={isGenerating}
              >
                {isGenerating ? <span className="spinner" /> : <Refresh size={14} />}
                {isGenerating ? 'Processing…' : 'Regenerate'}
              </button>
            </>
          )}
        </div>
      </div>

      {!hasTranscript ? (
        <div className="empty">
          <span className="empty__icon">
            <Mic size={22} />
          </span>
          <h3>No transcript yet</h3>
          <p>
            The audio is archived and ready. Run Whisper to produce a word-timestamped
            transcript, then generate the minutes from it.
          </p>
          <button className="btn btn--primary btn--lg" onClick={onGenerateTranscript} disabled={isGenerating}>
            {isGenerating ? <span className="spinner" /> : <Mic size={16} />}
            {isGenerating ? 'Transcribing…' : 'Generate transcript & MOM'}
          </button>
        </div>
      ) : (
        <>
        {cleanup && (
          <div className="progress-strip" style={{ margin: '14px 14px 0' }}>
            <span className="spinner" />
            {cleanup.stage || 'Starting clean-up…'}
            {cleanup.total > 0 && <span className="subtle">· batch {cleanup.step} of {cleanup.total}</span>}
          </div>
        )}
        <div className="transcript-search">
          <Search size={15} className="subtle" />
          <input
            className="field"
            type="search"
            placeholder="Search transcript…"
            value={query}
            onChange={(e) => setQuery(e.target.value)}
            onKeyDown={handleSearchKey}
            aria-label="Search transcript"
          />
          {needle && (
            <>
              <span className="transcript-search__count" aria-live="polite">
                {matchCount ? `${currentMatch + 1} / ${matchCount}` : 'No matches'}
              </span>
              <button
                className="btn btn--ghost btn--sm btn--icon"
                onClick={() => stepMatch(-1)}
                disabled={!matchCount}
                title="Previous match (Shift+Enter)"
                aria-label="Previous match"
              >
                <ChevronDown size={14} style={{ transform: 'rotate(180deg)' }} />
              </button>
              <button
                className="btn btn--ghost btn--sm btn--icon"
                onClick={() => stepMatch(1)}
                disabled={!matchCount}
                title="Next match (Enter)"
                aria-label="Next match"
              >
                <ChevronDown size={14} />
              </button>
              <button
                className="btn btn--ghost btn--sm btn--icon"
                onClick={() => setQuery('')}
                title="Clear search (Esc)"
                aria-label="Clear search"
              >
                <X size={14} />
              </button>
            </>
          )}
        </div>
        <div className="reader" ref={readerRef}>
          {transcript.map((item, idx) => {
            // Marked moments go before the first line that starts after them.
            const prevStart = idx === 0 ? -Infinity : transcript[idx - 1].start_time;
            const lastLine = idx === transcript.length - 1;
            const before = notes.filter((n) => n.time_seconds >= prevStart && n.time_seconds < item.start_time);
            const after = lastLine ? notes.filter((n) => n.time_seconds >= item.start_time) : [];
            const renderMark = (n) => (
              <button key={n.id} className="mark-line" onClick={() => onJumpToTime && onJumpToTime(n.time_seconds)}
                title="Marked while recording">
                <Bell size={12} />
                <span className="line__time">{stamp(n.time_seconds)}</span>
                {n.text || 'Marked moment'}
              </button>
            );
            const isLineActive =
              playbackTime !== null &&
              playbackTime !== undefined &&
              playbackTime >= item.start_time &&
              playbackTime <= item.end_time + 0.3;

            return (
              <React.Fragment key={item.id}>
              {before.map(renderMark)}
              <div
                ref={isLineActive ? activeLineRef : null}
                className={`line ${isLineActive ? 'is-active' : ''}`}
                onClick={() => onJumpToTime && onJumpToTime(item.start_time)}
                title="Jump to this point"
              >
                <span className="line__time">{stamp(item.start_time)}</span>
                {item.speaker_name ? (
                  <span className={`speaker ${item.speaker_name.startsWith('Speaker ') ? '' : 'speaker--named'}`}
                    title={item.speaker_name.startsWith('Speaker ') ? 'Name this voice on the Voices page' : 'Recognised by voice'}>
                    {item.speaker_name}
                  </span>
                ) : item.speaker && (
                  <span className={`speaker speaker--${item.speaker}`}>{speakerName(item.speaker)}</span>
                )}
                {renderWords(item, isLineActive)}
                {item.cleaned && <span className="line__fixed" title="Corrected by AI clean-up">✦</span>}
              </div>
              {after.map(renderMark)}
              </React.Fragment>
            );
          })}
        </div>
        </>
      )}
    </section>
  );
}
