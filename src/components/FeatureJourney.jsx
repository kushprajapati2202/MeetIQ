import React, { useEffect, useMemo, useRef, useState } from 'react';
import { jsonFetch, streamEvents } from '../lib/ai';
import AiMarkdown from './AiMarkdown';
import { Calendar, ChevronDown, ChevronRight, Refresh, Search, Sparkles, Trash, Upload } from './Icons';

// Feature journey: how each feature was built, ticket by ticket, from Jira or
// any tracker's CSV / JSON export. Every number in a chart is also in a table
// (the steps of a feature) or a tooltip; nothing is colour-only.

const DAY = 86400000;
const toT = (iso) => (iso ? Date.parse(`${iso.slice(0, 10)}T00:00:00Z`) : NaN);
const fmtDay = (iso) => (iso ? new Date(toT(iso)).toLocaleDateString(undefined, { day: 'numeric', month: 'short', year: 'numeric', timeZone: 'UTC' }) : '—');
const fmtMonth = (t) => {
  const d = new Date(t);
  return `${d.toLocaleDateString(undefined, { month: 'short', timeZone: 'UTC' })} ’${String(d.getUTCFullYear()).slice(2)}`;
};
// Axis ticks: months for spans up to ~2.5 years, otherwise years.
function axisTicks(t0, t1, max) {
  if (t1 - t0 > 900 * DAY) {
    const out = [];
    for (let y = new Date(t0).getUTCFullYear() + 1; Date.UTC(y, 0, 1) <= t1; y++) out.push([Date.UTC(y, 0, 1), String(y)]);
    const step = Math.max(1, Math.ceil(out.length / max));
    return out.filter((_, i) => i % step === 0);
  }
  return monthTicks(t0, t1, max).map((t) => [t, fmtMonth(t)]);
}
const plural = (n, word) => `${n.toLocaleString()} ${word}${n === 1 ? '' : 's'}`;
const STATE_LABEL = { todo: 'To do', doing: 'In progress', done: 'Done' };
const STATE_CHIP = { todo: '', doing: 'chip--info', done: 'chip--success' };
const GROUP_LABEL = { feature: 'Feature (epic)', label: 'Label', component: 'Component', project: 'Project', type: 'Ticket type', assignee: 'Person' };
const RANGES = [['all', 'All time'], ['365', '12 months'], ['180', '6 months'], ['90', '90 days']];
const SORTS = [['recent', 'Recent activity'], ['start', 'Start date'], ['size', 'Most tickets'], ['progress', 'Least done']];
const PAGE = 40;

function useWidth() {
  const ref = useRef(null);
  const [width, setWidth] = useState(0);
  useEffect(() => {
    if (!ref.current) return undefined;
    const ro = new ResizeObserver(([entry]) => setWidth(entry.contentRect.width));
    ro.observe(ref.current);
    return () => ro.disconnect();
  }, []);
  return [ref, width];
}

function useDebounced(value, ms) {
  const [v, setV] = useState(value);
  useEffect(() => {
    const t = setTimeout(() => setV(value), ms);
    return () => clearTimeout(t);
  }, [value, ms]);
  return v;
}

// Month ticks across a window, thinned to fit.
function monthTicks(t0, t1, max) {
  const out = [];
  const d = new Date(t0);
  let t = Date.UTC(d.getUTCFullYear(), d.getUTCMonth() + 1, 1);
  while (t <= t1) {
    out.push(t);
    const n = new Date(t);
    t = Date.UTC(n.getUTCFullYear(), n.getUTCMonth() + 1, 1);
  }
  const step = Math.max(1, Math.ceil(out.length / max));
  return out.filter((_, i) => i % step === 0);
}

function niceMax(v) {
  if (v <= 5) return 5;
  const p = 10 ** Math.floor(Math.log10(v));
  return [1, 2, 2.5, 5, 10].map((m) => m * p).find((m) => m >= v);
}

// ------------------------------------------------------------------ tooltip --
function Tooltip({ tip }) {
  if (!tip) return null;
  return (
    <div className="jr-tip" role="status"
      style={{ left: Math.max(8, Math.min(tip.x, window.innerWidth - 340)), top: Math.max(8, Math.min(tip.y, window.innerHeight - 160)) }}>
      {tip.rows.map(([value, label, key], i) => (
        <div key={i} className="jr-tip__row">
          {key && <span className={`jr-key jr-key--${key}`} />}
          <strong>{value}</strong>
          {label && <span>{label}</span>}
        </div>
      ))}
    </div>
  );
}

// ------------------------------------------------------------------ burn-up --
function BurnUp({ data, t0, t1, setTip }) {
  const [ref, width] = useWidth();
  const H = 190;
  const pad = { l: 40, r: 86, t: 12, b: 24 };
  const pts = data.filter((d) => toT(d.week) >= t0 - 7 * DAY && toT(d.week) <= t1);
  const [hover, setHover] = useState(null);
  if (!pts.length) return <div ref={ref} className="jr-chart jr-chart--empty subtle">No dated tickets in this range.</div>;
  const W = Math.max(width, 320);
  const max = niceMax(Math.max(...pts.map((d) => d.added)));
  const x = (t) => pad.l + ((t - t0) / Math.max(DAY, t1 - t0)) * (W - pad.l - pad.r);
  const y = (v) => pad.t + (1 - v / max) * (H - pad.t - pad.b);
  const line = (k) => pts.map((d, i) => `${i ? 'L' : 'M'}${x(Math.max(t0, toT(d.week))).toFixed(1)},${y(d[k]).toFixed(1)}`).join('');
  const last = pts[pts.length - 1];
  const ends = { added: y(last.added), done: y(last.done) };
  const apart = Math.abs(ends.added - ends.done) >= 16;

  const onMove = (e) => {
    const box = e.currentTarget.getBoundingClientRect();
    const px = e.clientX - box.left;
    let best = 0;
    pts.forEach((d, i) => { if (Math.abs(x(Math.max(t0, toT(d.week))) - px) < Math.abs(x(Math.max(t0, toT(pts[best].week))) - px)) best = i; });
    const d = pts[best];
    setHover(best);
    setTip({
      x: e.clientX + 14, y: e.clientY + 14,
      rows: [[`Week of ${fmtDay(d.week)}`], [d.added.toLocaleString(), 'tickets added so far', 'line-added'],
        [d.done.toLocaleString(), 'done so far', 'line-done'], [(d.added - d.done).toLocaleString(), 'still open']],
    });
  };

  return (
    <div ref={ref} className="jr-chart">
      <svg width={W} height={H} role="img"
        aria-label={`Burn-up: ${last.added} tickets added, ${last.done} done by ${fmtDay(last.week)}`}
        onPointerMove={onMove} onPointerLeave={() => { setHover(null); setTip(null); }}>
        {[0, max / 2, max].map((v) => (
          <g key={v}>
            <line className="jr-grid" x1={pad.l} x2={W - pad.r} y1={y(v)} y2={y(v)} />
            <text className="jr-axis" x={pad.l - 8} y={y(v) + 4} textAnchor="end">{Math.round(v).toLocaleString()}</text>
          </g>
        ))}
        {axisTicks(t0, t1, Math.floor((W - pad.l - pad.r) / 70)).map(([t, label]) => (
          <text key={t} className="jr-axis" x={x(t)} y={H - 6} textAnchor="middle">{label}</text>
        ))}
        <path className="jr-area" d={`${line('done')}L${x(toT(last.week))},${y(0)}L${x(Math.max(t0, toT(pts[0].week)))},${y(0)}Z`} />
        <path className="jr-line jr-line--added" d={line('added')} />
        <path className="jr-line jr-line--done" d={line('done')} />
        {hover !== null && (
          <line className="jr-cross" x1={x(Math.max(t0, toT(pts[hover].week)))} x2={x(Math.max(t0, toT(pts[hover].week)))} y1={pad.t} y2={H - pad.b} />
        )}
        {['added', 'done'].map((k) => (
          <g key={k}>
            <circle className={`jr-end jr-end--${k}`} cx={x(toT(last.week))} cy={ends[k]} r="4" />
            {apart && (
              <text className="jr-label" x={x(toT(last.week)) + 10} y={ends[k] + 4}>
                {k === 'added' ? 'Added' : 'Done'} {last[k].toLocaleString()}
              </text>
            )}
          </g>
        ))}
      </svg>
    </div>
  );
}

// ---------------------------------------------------------- feature detail --
function StepRow({ step, n, span, today }) {
  const [open, setOpen] = useState(false);
  const s0 = toT(span[0]);
  const s1 = Math.max(toT(span[1]), s0 + DAY);
  const pos = (iso) => `${Math.min(100, Math.max(0, ((toT(iso) - s0) / (s1 - s0)) * 100))}%`;
  const end = step.resolved || today;
  const more = step.description || step.comments.length || step.history.length;
  return (
    <>
      <tr className={more ? 'is-clickable' : ''} onClick={() => more && setOpen((o) => !o)}>
        <td className="num">{n}</td>
        <td className="jr-nowrap">
          {more ? (open ? <ChevronDown size={13} /> : <ChevronRight size={13} />) : null}{' '}
          {step.url ? <a href={step.url} target="_blank" rel="noreferrer" onClick={(e) => e.stopPropagation()}>{step.id}</a> : step.id}
        </td>
        <td className="jr-steps__title">{step.title}<span className="subtle"> · {step.type}</span></td>
        <td><span className={`chip ${STATE_CHIP[step.state]}`}>{step.status || STATE_LABEL[step.state]}</span></td>
        <td className="jr-steps__gantt" aria-label={`${fmtDay(step.created)} to ${step.resolved ? fmtDay(step.resolved) : 'now'}`}>
          {step.created && (
            <span className={`jr-gantt is-${step.state}`} style={{ left: pos(step.created), width: `calc(${pos(end)} - ${pos(step.created)} + 4px)` }} />
          )}
        </td>
        <td className="num">{fmtDay(step.created)}</td>
        <td className="num">{step.resolved ? fmtDay(step.resolved) : '—'}</td>
        <td className="num">{step.days ?? '—'}</td>
        <td className="jr-nowrap">{step.assignee || <span className="subtle">—</span>}</td>
        <td className="num">{step.comments.length || ''}</td>
      </tr>
      {open && (
        <tr className="jr-steps__more">
          <td />
          <td colSpan={9}>
            {step.description && <p className="jr-text">{step.description}</p>}
            {step.history.length > 0 && (
              <div className="jr-moves">
                {step.history.map((h, i) => (
                  <span key={i} className="chip">{fmtDay(h.date)} · {h.to}{h.by ? ` · ${h.by}` : ''}</span>
                ))}
              </div>
            )}
            {step.comments.map((c, i) => (
              <div key={i} className="jr-comment">
                <div className="subtle">{c.author || 'Comment'} · {fmtDay(c.date)}</div>
                <p className="jr-text">{c.body}</p>
              </div>
            ))}
          </td>
        </tr>
      )}
    </>
  );
}

const EVENT_LABEL = { opened: 'Opened', moved: 'Moved', comment: 'Comment', done: 'Done' };

function FeatureDetail({ params, group, storyEnabled, model, today, showToast }) {
  const [detail, setDetail] = useState(null);
  const [error, setError] = useState('');
  const [tab, setTab] = useState('steps');
  const [story, setStory] = useState({ text: '', busy: false, stage: '' });
  const [eventLimit, setEventLimit] = useState(150);
  const [fullDesc, setFullDesc] = useState(false);

  useEffect(() => {
    const qs = new URLSearchParams({ ...params, id: group.id });
    jsonFetch(`/api/worktrack/feature?${qs}`).then(setDetail).catch((e) => setError(e.message));
  }, [params.source, params.query, params.group_by, group.id]);

  const writeStory = async () => {
    setTab('story');
    setStory({ text: '', busy: true, stage: 'Starting…' });
    try {
      await streamEvents('/api/worktrack/story', { ...params, id: group.id, model_name: model }, (e) => {
        if (e.type === 'token') setStory((s) => ({ ...s, text: s.text + e.text, stage: '' }));
        if (e.type === 'progress') setStory((s) => ({ ...s, stage: e.stage }));
        if (e.type === 'error') throw new Error(e.detail);
      });
    } catch (err) {
      showToast && showToast(`Story failed: ${err.message}`, 'error');
    } finally {
      setStory((s) => ({ ...s, busy: false, stage: '' }));
    }
  };

  if (error) return <div className="jr-detail"><p className="note note--danger">{error}</p></div>;
  if (!detail) return <div className="jr-detail subtle"><span className="spinner" /> Reading the tickets…</div>;
  const span = [detail.start || today, detail.end || today];

  return (
    <div className="jr-detail">
      {detail.description && (
        <div className="jr-detail__desc">
          <p className={`jr-text ${fullDesc ? '' : 'jr-clamp'}`}>{detail.description}</p>
          {detail.description.length > 300 && (
            <button className="btn btn--quiet btn--sm" onClick={() => setFullDesc((v) => !v)}>{fullDesc ? 'Show less' : 'Show the full description'}</button>
          )}
        </div>
      )}
      <div className="row gap-8" style={{ marginBottom: 12, flexWrap: 'wrap' }}>
        <div className="segmented" role="tablist">
          {[['steps', `Steps · ${detail.total}`], ['events', `Timeline · ${detail.events.length}`], ...(storyEnabled ? [['story', 'Story']] : [])].map(([k, label]) => (
            <button key={k} role="tab" aria-selected={tab === k} className={tab === k ? 'is-active' : ''} onClick={() => setTab(k)}>{label}</button>
          ))}
        </div>
        <span className="subtle">
          {fmtDay(detail.start)} → {detail.end ? fmtDay(detail.end) : 'now'} · {plural(detail.days ?? 0, 'day')}
          {detail.median_days_to_done != null && ` · a ticket takes ${detail.median_days_to_done} days (median)`}
          {detail.people.length > 0 && ` · ${detail.people.join(', ')}`}
        </span>
        <span className="grow" />
        {storyEnabled && (
          <button className="btn btn--ghost btn--sm" onClick={writeStory} disabled={story.busy}>
            {story.busy ? <span className="spinner" /> : <Sparkles size={14} />} {story.text ? 'Write again' : 'How was it built?'}
          </button>
        )}
      </div>

      {tab === 'steps' && (
        <div className="jr-steps-wrap">
          <table className="jr-steps">
            <thead>
              <tr>
                <th className="num">#</th><th>Ticket</th><th>Title</th><th>Status</th>
                <th>When <span className="subtle">({fmtDay(span[0])} – {detail.end ? fmtDay(span[1]) : 'now'})</span></th>
                <th className="num">Opened</th><th className="num">Done</th><th className="num">Days</th><th>Who</th><th className="num" title="Comments">💬</th>
              </tr>
            </thead>
            <tbody>
              {detail.steps.map((s, i) => <StepRow key={s.id} step={s} n={i + 1} span={span} today={today} />)}
            </tbody>
          </table>
        </div>
      )}

      {tab === 'events' && (
        <ol className="jr-events">
          {detail.events.slice(0, eventLimit).map((e, i) => (
            <li key={i} className={`jr-event jr-event--${e.kind}`}>
              <span className="num subtle">{fmtDay(e.date)}</span>
              <span className={`chip ${e.kind === 'done' ? 'chip--success' : e.kind === 'moved' ? 'chip--info' : ''}`}>{EVENT_LABEL[e.kind]}</span>
              <span className="jr-event__body">
                <strong>{e.id}</strong> {e.kind === 'comment' ? <span className="subtle">{e.title}</span> : e.title}
                {e.text && <span className={e.kind === 'comment' ? 'jr-event__quote' : 'subtle'}> {e.kind === 'comment' ? `“${e.text.length > 280 ? `${e.text.slice(0, 280)}…` : e.text}”` : `· ${e.text}`}</span>}
                {e.by && <span className="subtle"> — {e.by}</span>}
              </span>
            </li>
          ))}
          {detail.events.length > eventLimit && (
            <li><button className="btn btn--ghost btn--sm" onClick={() => setEventLimit((n) => n + 300)}>Show more ({detail.events.length - eventLimit} left)</button></li>
          )}
        </ol>
      )}

      {tab === 'story' && (
        <div className="jr-story">
          {!story.text && !story.busy && (
            <p className="subtle">The local model reads every ticket's description, comments and status moves, and explains how this feature was built, step by step.</p>
          )}
          {story.stage && <p className="subtle"><span className="spinner" /> {story.stage}… (a minute or two on CPU)</p>}
          {story.text && <AiMarkdown text={story.text} className="markdown-body markdown-body--compact" />}
        </div>
      )}
    </div>
  );
}

// ------------------------------------------------------------------- lanes --
function Lane({ g, t0, t1, today, open, onToggle, setTip }) {
  const x = (iso) => ((toT(iso) - t0) / Math.max(DAY, t1 - t0)) * 100;
  const start = Math.max(0, x(g.start));
  const end = Math.min(100, x(g.end || today));
  const pct = Math.round(g.progress * 100);
  const tip = (e, rows) => setTip({ x: e.clientX + 14, y: e.clientY + 14, rows });
  return (
    <div className={`jr-lane ${open ? 'is-open' : ''}`}>
      <div className="jr-lane__label" role="button" tabIndex={0} aria-expanded={open}
        onClick={onToggle} onKeyDown={(e) => (e.key === 'Enter' || e.key === ' ') && (e.preventDefault(), onToggle())}>
        {open ? <ChevronDown size={14} /> : <ChevronRight size={14} />}
        <span className="jr-lane__name">
          <span className="jr-lane__title" title={g.title}>{g.title}</span>
          <span className="jr-lane__meta">{g.id && !g.ungrouped ? `${g.id} · ` : ''}{g.done}/{g.total} done{g.comments ? ` · ${g.comments} comments` : ''}</span>
        </span>
      </div>
      <div className="jr-lane__track" onPointerLeave={() => setTip(null)}>
        {g.start && end >= 0 && start <= 100 && (
          <span className={`jr-span is-${g.state}`} style={{ left: `${start}%`, width: `max(4px, ${end - start}%)` }}
            onPointerMove={(e) => tip(e, [[g.title], [`${g.done}/${g.total}`, 'tickets done', 'done'],
              [STATE_LABEL[g.state], `${fmtDay(g.start)} → ${g.end ? fmtDay(g.end) : 'now'}`], [plural(g.days ?? 0, 'day'), 'so far' + (g.end ? '' : ' (open)')]])} />
        )}
        {g.steps.filter((s) => s.resolved && x(s.resolved) >= 0 && x(s.resolved) <= 100).map((s) => (
          <span key={s.id} className="jr-dot" style={{ left: `${x(s.resolved)}%` }}
            onPointerMove={(e) => { e.stopPropagation(); tip(e, [[fmtDay(s.resolved), 'done'], [s.id, s.title]]); }} />
        ))}
      </div>
      <div className="jr-lane__progress" aria-label={`${pct}% done`}>
        <span className="jr-seg">
          {['done', 'doing', 'todo'].map((k) => g[k] > 0 && <span key={k} className={`is-${k}`} style={{ flexGrow: g[k] }} />)}
        </span>
        <span className="num">{pct}%</span>
      </div>
    </div>
  );
}


// ------------------------------------------------------------ left behind --
const IDLE_CHOICES = [14, 30, 60, 90, 180];
const REASON_CHIP = { moved_back: 'chip--warning', parked_status: 'chip--warning', said_parked: 'chip--warning', built_not_shipped: 'chip--info', started: 'chip--info', code_written: '', feature_half_done: '' };

function Evidence({ signals, labels }) {
  return (
    <ul className="lb-evidence">
      {signals.map((sg, i) => (
        <li key={i}>
          <span className={`chip ${REASON_CHIP[sg.kind] || ''}`}>{labels[sg.kind] || sg.kind}</span>{' '}
          <span className={sg.kind === 'said_parked' || sg.kind === 'code_written' ? 'jr-event__quote' : ''}>
            {sg.kind === 'said_parked' || sg.kind === 'code_written' ? `“${sg.text}”` : sg.text}
          </span>
          {(sg.by || sg.date) && <span className="subtle"> — {[sg.by, sg.date && fmtDay(sg.date)].filter(Boolean).join(', ')}</span>}
        </li>
      ))}
    </ul>
  );
}

function LeftFeature({ f, labels, params, storyEnabled, model, showToast, onOpenJourney }) {
  const [brief, setBrief] = useState({ text: '', busy: false, stage: '' });
  const [all, setAll] = useState(false);
  const writeBrief = async () => {
    setBrief({ text: '', busy: true, stage: 'Starting…' });
    try {
      await streamEvents('/api/worktrack/story', { ...params, group_by: 'feature', id: f.id, kind: 'resume', model_name: model }, (e) => {
        if (e.type === 'token') setBrief((b) => ({ ...b, text: b.text + e.text, stage: '' }));
        if (e.type === 'progress') setBrief((b) => ({ ...b, stage: e.stage }));
        if (e.type === 'error') throw new Error(e.detail);
      });
    } catch (err) {
      showToast && showToast(`Hand-over failed: ${err.message}`, 'error');
    } finally {
      setBrief((b) => ({ ...b, busy: false, stage: '' }));
    }
  };
  const tickets = all ? f.tickets : f.tickets.slice(0, 8);
  return (
    <section className="card lb-feature">
      <div className="card__head">
        <div style={{ minWidth: 0 }}>
          <div className="card__title">
            {f.url ? <a href={f.url} target="_blank" rel="noreferrer">{f.title}</a> : f.title}
            {f.id && !f.ungrouped && <span className="subtle mono"> · {f.id}</span>}
            {f.status && <span className="chip" style={{ marginLeft: 8 }}>{f.status}</span>}
          </div>
          <div className="card__desc">
            {f.done}/{f.total} tickets done{f.last_done ? ` (last on ${fmtDay(f.last_done)})` : ''}
            {' · '}{plural(f.tickets.length, 'ticket')} left behind{f.never_started ? ` · ${f.never_started} never started` : ''}
            {f.idle_days != null && ` · whole ${f.ungrouped ? 'group' : 'feature'} quiet for ${plural(f.idle_days, 'day')}`}
            {f.people.length > 0 && ` · ${f.people.slice(0, 4).join(', ')}${f.people.length > 4 ? ` +${f.people.length - 4}` : ''}`}
          </div>
          {f.signals.length > 0 && !f.tickets.some((t) => t.id === f.id) && <Evidence signals={f.signals} labels={labels} />}
        </div>
        <div className="row gap-6" style={{ flexShrink: 0 }}>
          {!f.ungrouped && <button className="btn btn--ghost btn--sm" onClick={() => onOpenJourney(f.id)}>Open journey</button>}
          {storyEnabled && !f.ungrouped && (
            <button className="btn btn--ghost btn--sm" onClick={writeBrief} disabled={brief.busy}>
              {brief.busy ? <span className="spinner" /> : <Sparkles size={14} />} {brief.text ? 'Write again' : 'Hand-over brief'}
            </button>
          )}
        </div>
      </div>
      <div className="card__body">
        {(brief.text || brief.stage) && (
          <div className="jr-story lb-brief">
            {brief.stage && <p className="subtle"><span className="spinner" /> {brief.stage}… (a minute or two on CPU)</p>}
            {brief.text && <AiMarkdown text={brief.text} className="markdown-body markdown-body--compact" />}
          </div>
        )}
        <div className="jr-steps-wrap">
          <table className="jr-steps lb-table">
            <thead>
              <tr><th>Ticket</th><th>Title</th><th>Status</th><th className="num">Quiet</th><th>Why it looks left behind</th><th>Last thing that happened</th></tr>
            </thead>
            <tbody>
              {tickets.map((t) => (
                <tr key={t.id}>
                  <td className="mono jr-nowrap">{t.url ? <a href={t.url} target="_blank" rel="noreferrer">{t.id}</a> : t.id}</td>
                  <td>{t.title}<div className="subtle">{[t.type, t.assignee].filter(Boolean).join(' · ')}</div></td>
                  <td className="jr-nowrap"><span className={`chip ${STATE_CHIP[t.state]}`}>{t.status || STATE_LABEL[t.state]}</span></td>
                  <td className="num jr-nowrap" title={`Last activity ${fmtDay(t.last_activity)}`}>{plural(t.idle_days ?? 0, 'day')}</td>
                  {/* "Feature half done" is in the card's header already. */}
                  <td><Evidence signals={t.signals.filter((sg) => sg.kind !== 'feature_half_done' || t.signals.length === 1)} labels={labels} /></td>
                  <td className="lb-last">
                    {t.last_event?.date && (
                      <>
                        <span className="subtle">{fmtDay(t.last_event.date)} · {EVENT_LABEL[t.last_event.kind]}{t.last_event.by ? ` · ${t.last_event.by}` : ''}</span>
                        <div className={t.last_event.kind === 'comment' ? 'jr-event__quote jr-clamp' : ''}>{t.last_event.text}</div>
                      </>
                    )}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
        {f.tickets.length > 8 && (
          <button className="btn btn--quiet btn--sm" onClick={() => setAll((v) => !v)}>{all ? 'Show fewer' : `Show all ${f.tickets.length}`}</button>
        )}
      </div>
    </section>
  );
}

function LeftBehind({ params, q, nonce, idleDays, storyEnabled, model, showToast, onOpenJourney, setLoading }) {
  const [data, setData] = useState(null);
  const [error, setError] = useState('');
  const [reason, setReason] = useState('');
  const [shown, setShown] = useState(15);
  useEffect(() => {
    if (!params.source) return undefined;
    let live = true;
    setLoading(true);
    setError('');
    const qs = new URLSearchParams({ source: params.source, idle_days: idleDays, q, ...(params.query ? { query: params.query } : {}), ...(nonce ? { refresh: 'true' } : {}) });
    jsonFetch(`/api/worktrack/left-behind?${qs}`)
      .then((r) => { if (live) { setData(r); setShown(15); } })
      .catch((e) => live && setError(e.message))
      .finally(() => live && setLoading(false));
    return () => { live = false; };
  }, [params.source, params.query, q, nonce, idleDays]);

  const labels = useMemo(() => Object.fromEntries((data?.reasons || []).map((r) => [r.kind, r.label])), [data]);
  const features = useMemo(() => {
    if (!data) return [];
    if (!reason) return data.features;
    return data.features
      .map((f) => ({ ...f, tickets: f.tickets.filter((t) => t.signals.some((sg) => sg.kind === reason)) }))
      .filter((f) => f.tickets.length || f.signals.some((sg) => sg.kind === reason));
  }, [data, reason]);

  if (error) return <p className="note note--danger">{error}</p>;
  if (!data) return <p className="subtle"><span className="spinner" /> Scanning every ticket, comment and status move…</p>;
  const s = data.summary;
  return (
    <div>
      {data.truncated && <p className="note">Only the first 2,000 tickets were read. Narrow the query to see the rest.</p>}
      <div className="jr-stats">
        {[
          [s.features.toLocaleString(), `feature${s.features === 1 ? '' : 's'} with work left behind`],
          [s.tickets.toLocaleString(), 'tickets started, then left'],
          [s.median_idle_days != null ? `${Math.round(s.median_idle_days)} d` : '—', 'quiet for (median)'],
          [s.oldest_idle_days != null ? `${s.oldest_idle_days} d` : '—', 'longest quiet'],
        ].map(([v, l]) => (
          <div key={l} className="jr-stat"><div className="jr-stat__value">{v}</div><div className="jr-stat__label">{l}</div></div>
        ))}
      </div>
      <p className="subtle" style={{ margin: '0 0 8px' }}>
        Open tickets with no status move or comment for {idleDays} days that were started, moved back, put on hold, or whose comments say they were set aside.
        Untouched backlog and work that was deployed or verified are left out. Filter by reason:
      </p>
      <div className="row gap-6" style={{ flexWrap: 'wrap', marginBottom: 14 }}>
        <button className={`chip is-clickable ${reason === '' ? 'chip--info' : ''}`} onClick={() => setReason('')} aria-pressed={reason === ''}>All reasons</button>
        {data.reasons.filter((r) => r.count).map((r) => (
          <button key={r.kind} className={`chip is-clickable ${reason === r.kind ? 'chip--info' : ''}`} title={r.help}
            onClick={() => setReason((k) => (k === r.kind ? '' : r.kind))} aria-pressed={reason === r.kind}>
            {r.label} · {r.count}
          </button>
        ))}
      </div>
      {features.length === 0 ? (
        <div className="card"><div className="empty">
          <h3>Nothing left behind</h3>
          <p>No started work has been quiet for {idleDays} days{q ? ` matching “${q}”` : ''}. Try a shorter quiet period.</p>
        </div></div>
      ) : (
        <>
          {features.slice(0, shown).map((f) => (
            <LeftFeature key={f.id || 'none'} f={f} labels={labels} params={params} storyEnabled={storyEnabled}
              model={model} showToast={showToast} onOpenJourney={onOpenJourney} />
          ))}
          {features.length > shown && (
            <button className="btn btn--ghost btn--sm" onClick={() => setShown((n) => n + 15)}>Show more ({features.length - shown} left)</button>
          )}
        </>
      )}
    </div>
  );
}

// -------------------------------------------------------------------- page --
export default function FeatureJourney({ showToast, model, storyAllowed = true }) {
  const [sources, setSources] = useState([]);
  const [storyEnabled, setStoryEnabled] = useState(false);
  const [source, setSource] = useState('');
  const [queryDraft, setQueryDraft] = useState('');
  const [query, setQuery] = useState('');
  const [groupBy, setGroupBy] = useState('feature');
  const [search, setSearch] = useState('');
  const q = useDebounced(search.trim(), 450);
  const [stateFilter, setStateFilter] = useState('all');
  const [hideSingles, setHideSingles] = useState(true);
  const [sort, setSort] = useState('recent');
  const [range, setRange] = useState('all');
  const [data, setData] = useState(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState('');
  const [openId, setOpenId] = useState(null);
  const [shown, setShown] = useState(PAGE);
  const [tip, setTip] = useState(null);
  const [nonce, setNonce] = useState(0);
  const [view, setView] = useState('journey');
  const [idleDays, setIdleDays] = useState(30);
  const [leftLoading, setLeftLoading] = useState(false);
  const fileRef = useRef(null);

  const loadSources = (select) => jsonFetch('/api/worktrack/sources').then((r) => {
    setSources(r.sources);
    setStoryEnabled(Boolean(r.story) && storyAllowed);
    const pick = select || (r.sources.find((s) => s.id === source) ? source : r.sources[0]?.id) || '';
    setSource(pick);
    const jira = r.sources.find((s) => s.id === 'jira');
    if (jira && !query) { setQuery(jira.query); setQueryDraft(jira.query); }
  }).catch((e) => setError(e.message));

  useEffect(() => { loadSources(); }, []);

  useEffect(() => {
    if (!source || view !== 'journey') return undefined;
    let live = true;
    setLoading(true);
    setError('');
    const qs = new URLSearchParams({ source, group_by: groupBy, q, ...(source === 'jira' ? { query } : {}), ...(nonce ? { refresh: 'true' } : {}) });
    jsonFetch(`/api/worktrack/journey?${qs}`)
      .then((r) => { if (live) { setData(r); setShown(PAGE); } })
      .catch((e) => live && setError(e.message))
      .finally(() => live && setLoading(false));
    return () => { live = false; };
  }, [source, query, groupBy, q, nonce, view]);

  const today = data?.today || new Date().toISOString().slice(0, 10);
  const t1 = toT(today);
  const t0 = useMemo(() => {
    const first = toT(data?.range.start || today);
    return range === 'all' ? first : Math.max(first, t1 - Number(range) * DAY);
  }, [data, range, t1]);

  const lanes = useMemo(() => {
    if (!data) return [];
    let out = data.groups.filter((g) => (stateFilter === 'all' || (stateFilter === 'active' ? g.state !== 'done' : g.state === 'done'))
      && (!hideSingles || g.total > 1 || g.ungrouped)
      && (!g.start || toT(g.end || today) >= t0));
    const by = {
      recent: (a, b) => (b.last_activity || '').localeCompare(a.last_activity || ''),
      start: (a, b) => (a.start || '9').localeCompare(b.start || '9'),
      size: (a, b) => b.total - a.total,
      progress: (a, b) => a.progress - b.progress || b.total - a.total,
    }[sort];
    out = [...out].sort((a, b) => (a.ungrouped - b.ungrouped) || by(a, b));
    return out;
  }, [data, stateFilter, hideSingles, sort, t0, today]);

  const upload = async (file) => {
    if (!file) return;
    const form = new FormData();
    form.append('file', file);
    try {
      const res = await fetch('/api/worktrack/files', { method: 'POST', body: form });
      const body = await res.json();
      if (!res.ok) throw new Error(body.detail || res.statusText);
      showToast && showToast(`Read ${plural(body.count, 'ticket')} from ${body.name}.`, 'success');
      loadSources(body.id);
    } catch (e) {
      showToast && showToast(e.message, 'error');
    }
  };

  const removeFile = async () => {
    await fetch(`/api/worktrack/files/${source.split(':')[1]}`, { method: 'DELETE' });
    setData(null);
    loadSources('');
  };

  const current = sources.find((s) => s.id === source);
  const s = data?.summary;
  const params = { source, group_by: groupBy, ...(source === 'jira' ? { query } : {}) };
  const openJourney = (id) => { setGroupBy('feature'); setStateFilter('all'); setHideSingles(false); setOpenId(id); setView('journey'); };
  const busy = view === 'journey' ? loading : leftLoading;

  return (
    <div className="journey rise" onPointerLeave={() => setTip(null)}>
      <div className="toolbar jr-filters">
        <div className="segmented" role="tablist" aria-label="View">
          {[['journey', 'How it was built'], ['left', 'Left behind']].map(([k, v]) => (
            <button key={k} role="tab" aria-selected={view === k} className={view === k ? 'is-active' : ''} onClick={() => setView(k)}>{v}</button>
          ))}
        </div>
        <select className="field field--sm" value={source} onChange={(e) => { setSource(e.target.value); setOpenId(null); }} aria-label="Source">
          {sources.length === 0 && <option value="">No source yet</option>}
          {sources.map((x) => <option key={x.id} value={x.id}>{x.kind === 'file' ? `File · ${x.name} (${x.count})` : x.name}</option>)}
        </select>
        <button className="btn btn--ghost btn--sm" onClick={() => fileRef.current?.click()} title="CSV or JSON export from Jira, GitHub, Linear, Azure DevOps or a spreadsheet">
          <Upload size={14} /> Import export file
        </button>
        <input ref={fileRef} type="file" accept=".csv,.json" hidden onChange={(e) => { upload(e.target.files[0]); e.target.value = ''; }} />
        {current?.kind === 'file' && (
          <button className="btn btn--quiet btn--sm btn--icon" onClick={removeFile} title="Remove this file" aria-label="Remove this file"><Trash size={14} /></button>
        )}
        {view === 'left' && (
          <select className="field field--sm" value={idleDays} onChange={(e) => setIdleDays(Number(e.target.value))} aria-label="Quiet for at least">
            {IDLE_CHOICES.map((d) => <option key={d} value={d}>Quiet for {d}+ days</option>)}
          </select>
        )}
        {view === 'journey' && <>
        <select className="field field--sm" value={groupBy} onChange={(e) => { setGroupBy(e.target.value); setOpenId(null); }} aria-label="Group by">
          {Object.entries(GROUP_LABEL).map(([k, v]) => <option key={k} value={k}>Group by {v.toLowerCase()}</option>)}
        </select>
        <select className="field field--sm" value={range} onChange={(e) => setRange(e.target.value)} aria-label="Time range">
          {RANGES.map(([k, v]) => <option key={k} value={k}>{v}</option>)}
        </select>
        <div className="segmented">
          {[['all', 'All'], ['active', 'Active'], ['done', 'Done']].map(([k, v]) => (
            <button key={k} className={stateFilter === k ? 'is-active' : ''} onClick={() => setStateFilter(k)}>{v}</button>
          ))}
        </div>
        <label className="row gap-6 subtle"><input type="checkbox" className="check" checked={hideSingles} onChange={(e) => setHideSingles(e.target.checked)} /> Hide one-ticket groups</label>
        </>}
        <span className="grow" />
        <button className="btn btn--ghost btn--sm btn--icon" onClick={() => setNonce((n) => n + 1)} title="Read again" aria-label="Read again" disabled={busy}>
          {busy ? <span className="spinner" /> : <Refresh size={14} />}
        </button>
      </div>

      <div className="toolbar jr-filters">
        <Search size={15} />
        <input className="field field--sm grow" placeholder="Search titles, descriptions and comments — e.g. AI assistant, guardrails, API"
          value={search} onChange={(e) => setSearch(e.target.value)} aria-label="Search tickets" />
        {view === 'journey' && <select className="field field--sm" value={sort} onChange={(e) => setSort(e.target.value)} aria-label="Sort">
          {SORTS.map(([k, v]) => <option key={k} value={k}>{v}</option>)}
        </select>}
        {source === 'jira' && (
          <form className="row gap-6 grow" onSubmit={(e) => { e.preventDefault(); setQuery(queryDraft.trim()); setOpenId(null); }}>
            <input className="field field--sm grow mono" value={queryDraft} onChange={(e) => setQueryDraft(e.target.value)}
              placeholder='JQL, e.g. project = AI  ·  labels = ai  ·  text ~ "assistant"' aria-label="Jira query" />
            <button className="btn btn--ghost btn--sm" type="submit">Apply</button>
          </form>
        )}
      </div>

      {error && <p className="note note--danger">{error}</p>}
      {!source && !error && (
        <div className="card"><div className="empty">
          <span className="empty__icon"><Calendar size={22} /></span>
          <h3>Add your tickets</h3>
          <p>Set JIRA_BASE_URL, JIRA_EMAIL and JIRA_API_TOKEN for Jira, or import a CSV / JSON export from any tracker.</p>
        </div></div>
      )}
      {view === 'left' && source && (
        <LeftBehind params={params} q={q} nonce={nonce} idleDays={idleDays} storyEnabled={storyEnabled}
          model={model} showToast={showToast} onOpenJourney={openJourney} setLoading={setLeftLoading} />
      )}
      {view === 'journey' && loading && !data && (
        <p className="subtle"><span className="spinner" /> Reading tickets{source === 'jira' ? ' from Jira — the first read of a large query can take a minute' : ''}…</p>
      )}

      {view === 'journey' && data && (
        <div className={loading ? 'jr-stale' : ''}>
          {data.truncated && <p className="note">Only the first 2,000 tickets were read. Narrow the query to see the rest.</p>}
          <div className="jr-stats">
            {[
              [s.groups.toLocaleString(), GROUP_LABEL[groupBy].replace(' (epic)', '') + (s.groups === 1 ? '' : 's')],
              [s.items.toLocaleString(), 'tickets'],
              [`${s.items ? Math.round((s.done / s.items) * 100) : 0}%`, `done (${s.done.toLocaleString()})`],
              [s.doing.toLocaleString(), 'in progress'],
              [s.median_days_to_done != null ? `${s.median_days_to_done} d` : '—', 'median time to done'],
            ].map(([v, l]) => (
              <div key={l} className="jr-stat"><div className="jr-stat__value">{v}</div><div className="jr-stat__label">{l}</div></div>
            ))}
          </div>

          <section className="card">
            <div className="card__head">
              <div>
                <div className="card__title">Tickets added and done</div>
                <div className="card__desc">Running totals per week{q ? ` · matching “${q}”` : ''}</div>
              </div>
              <div className="jr-legend">
                <span><span className="jr-key jr-key--line-added" /> Added</span>
                <span><span className="jr-key jr-key--line-done" /> Done</span>
              </div>
            </div>
            <div className="card__body"><BurnUp data={data.burnup} t0={t0} t1={t1} setTip={setTip} /></div>
          </section>

          <section className="card">
            <div className="card__head">
              <div>
                <div className="card__title">How each {GROUP_LABEL[groupBy].replace(' (epic)', '').toLowerCase()} was built</div>
                <div className="card__desc">
                  Bar: first ticket opened to last ticket done (or today) · dots: tickets finished · open a row for its steps, timeline and story
                </div>
              </div>
              <div className="jr-legend">
                {['done', 'doing', 'todo'].map((k) => <span key={k}><span className={`jr-key jr-key--${k}`} /> {STATE_LABEL[k]}</span>)}
              </div>
            </div>
            <div className="card__body">
              {lanes.length === 0 ? (
                <p className="subtle">Nothing matches. Try another search, range or filter{hideSingles ? ', or show one-ticket groups' : ''}.</p>
              ) : (
                <div className="jr-lanes">
                  <div className="jr-lane jr-lane--axis" aria-hidden="true">
                    <div />
                    <div className="jr-lane__track">
                      {axisTicks(t0, t1, 8).map(([t, label]) => (
                        <span key={t} className="jr-tick" style={{ left: `${((t - t0) / Math.max(DAY, t1 - t0)) * 100}%` }}>{label}</span>
                      ))}
                    </div>
                    <div />
                  </div>
                  {lanes.slice(0, shown).map((g) => (
                    <React.Fragment key={g.id || 'none'}>
                      <Lane g={g} t0={t0} t1={t1} today={today} open={openId === g.id}
                        onToggle={() => setOpenId((id) => (id === g.id ? null : g.id))} setTip={setTip} />
                      {openId === g.id && (
                        <FeatureDetail params={params} group={g} storyEnabled={storyEnabled && !g.ungrouped}
                          model={model} today={today} showToast={showToast} />
                      )}
                    </React.Fragment>
                  ))}
                  {lanes.length > shown && (
                    <button className="btn btn--ghost btn--sm" style={{ marginTop: 10 }} onClick={() => setShown((n) => n + PAGE)}>
                      Show more ({lanes.length - shown} left)
                    </button>
                  )}
                </div>
              )}
            </div>
          </section>
        </div>
      )}
      <Tooltip tip={tip} />
    </div>
  );
}
