import React from 'react';
import ReactMarkdown from 'react-markdown';
import remarkGfm from 'remark-gfm';
import { parseStamp } from '../lib/ai';
import { Clock } from './Icons';

// [12:34], [1:02:03] and [12:34 - 13:10] become links that seek the audio;
// [3] becomes a link to source 3 (answers across meetings).
const TIME_RE = /\[(\d{1,2}:\d{2}(?::\d{2})?)(?:\s*[-–]\s*\d{1,2}:\d{2}(?::\d{2})?)?\](?!\()/g;
const SOURCE_RE = /\[(\d{1,2})\](?!\()/g;
// The minutes' "⏱️ 12:34" badges (the first time of a range).
const BADGE_RE = /⏱️?\s*(\d{1,2}:\d{2}(?::\d{2})?)/g;

const linkify = (text, withSources, badges) => {
  let out = badges
    ? text.replace(BADGE_RE, (_, t) => `[${t}](#t=${parseStamp(t)})`)
    : text.replace(TIME_RE, (_, t) => `[${t}](#t=${parseStamp(t)})`);
  if (withSources) out = out.replace(SOURCE_RE, (_, n) => `[${n}](#src=${n})`);
  return out;
};

export default function AiMarkdown({ text, onTime, onSource, badges = false, className = 'markdown-body' }) {
  return (
    <div className={className}>
      <ReactMarkdown
        remarkPlugins={[remarkGfm]}
        components={{
          a: ({ node, href = '', children, ...props }) => {
            if (href.startsWith('#t=')) {
              const t = Number(href.slice(3));
              return (
                <button type="button" className="cite" onClick={() => onTime && onTime(t)} title="Play from here">
                  <Clock size={11} />
                  {children}
                </button>
              );
            }
            if (href.startsWith('#src=')) {
              const n = Number(href.slice(5));
              return (
                <button type="button" className="cite cite--source" onClick={() => onSource && onSource(n)}>
                  {children}
                </button>
              );
            }
            return <a href={href} target="_blank" rel="noreferrer" {...props}>{children}</a>;
          },
          table: ({ node, ...props }) => (
            <div style={{ overflowX: 'auto' }}>
              <table {...props} />
            </div>
          )
        }}
      >
        {linkify(text || '', Boolean(onSource), badges)}
      </ReactMarkdown>
    </div>
  );
}
