import React, { useState, useEffect, useRef } from 'react';
import {
  Headphones, Calendar, Trash, Plus, ChevronLeft, ChevronRight, Mic, Search, Upload
} from './Icons';

const ITEMS_PER_PAGE = 8;

const STATUS = {
  approved:    { label: 'Approved',   cls: 'chip--success' },
  completed:   { label: 'Approved',   cls: 'chip--success' },
  analyzed:    { label: 'MOM ready',  cls: 'chip--accent' },
  transcribed: { label: 'Transcribed', cls: 'chip--info' },
  recorded:    { label: 'Audio saved', cls: 'chip--warning' },
  recording:   { label: 'Recording',   cls: 'chip--danger' }
};

// Groups understood by GET /api/meetings?status=
const STATUS_FILTERS = [
  ['', 'Any status'],
  ['audio', 'Audio only'],
  ['transcribed', 'Transcribed'],
  ['minutes', 'Minutes ready'],
  ['approved', 'Approved']
];

const EMPTY_FILTERS = { q: '', status: '', tag: '', participant: '', date_from: '', date_to: '', sort: 'newest' };

// Page numbers to show: all when few, else first, last and the ones around the current page.
const pageNumbers = (page, total) => {
  if (total <= 7) return Array.from({ length: total }, (_, i) => i + 1);
  const set = new Set([1, total, page - 1, page, page + 1].filter((n) => n >= 1 && n <= total));
  const out = [];
  [...set].sort((a, b) => a - b).forEach((n, i, arr) => {
    if (i && n - arr[i - 1] > 1) out.push(`gap-${n}`);
    out.push(n);
  });
  return out;
};

export default function MeetingList({
  refreshKey, onSelectMeeting, onNewRecording, onImportFile, onDeleteMeeting, onBulkDeleteMeetings, onOpenTrash
}) {
  const [filters, setFilters] = useState(EMPTY_FILTERS);
  const [query, setQuery] = useState(''); // typed text; applied to filters.q after a pause
  const [page, setPage] = useState(1);
  const [result, setResult] = useState({ meetings: null, total: 0 });
  const [facets, setFacets] = useState({ tags: [], people: [], total: null });
  const [selectedIds, setSelectedIds] = useState([]);
  const requestRef = useRef(0);

  useEffect(() => {
    fetch('/api/meetings/facets').then((r) => (r.ok ? r.json() : null)).then((f) => f && setFacets(f)).catch(() => {});
  }, [refreshKey]);

  useEffect(() => {
    const t = setTimeout(() => {
      setFilters((f) => (f.q === query ? f : { ...f, q: query }));
      setPage(1);
    }, 250);
    return () => clearTimeout(t);
  }, [query]);

  useEffect(() => {
    const id = ++requestRef.current;
    const params = new URLSearchParams({ limit: ITEMS_PER_PAGE, offset: (page - 1) * ITEMS_PER_PAGE });
    Object.entries(filters).forEach(([k, v]) => v && params.set(k, v));
    fetch(`/api/meetings?${params}`)
      .then(async (res) => {
        if (!res.ok || id !== requestRef.current) return;
        const meetings = await res.json();
        setResult({ meetings, total: Number(res.headers.get('X-Total-Count') || meetings.length) });
      })
      .catch((err) => console.error('Error fetching meetings:', err));
  }, [filters, page, refreshKey]);

  useEffect(() => {
    setSelectedIds([]);
  }, [refreshKey]);

  const set = (key) => (e) => {
    setFilters((f) => ({ ...f, [key]: e.target.value }));
    setPage(1);
  };
  const filtered = Object.entries(filters).some(([k, v]) => k !== 'sort' && v);
  const clearFilters = () => {
    setQuery('');
    setFilters(EMPTY_FILTERS);
    setPage(1);
  };

  const currentMeetings = result.meetings || [];
  const totalMeetings = result.total;
  const totalPages = Math.ceil(totalMeetings / ITEMS_PER_PAGE) || 1;
  const startIndex = (page - 1) * ITEMS_PER_PAGE;
  const endIndex = Math.min(startIndex + ITEMS_PER_PAGE, totalMeetings);

  useEffect(() => {
    if (page > totalPages) setPage(totalPages);
  }, [totalPages]);

  const handleSelectAll = (e) => {
    const idsOnPage = currentMeetings.map((m) => m.id);
    if (e.target.checked) {
      setSelectedIds((prev) => Array.from(new Set([...prev, ...idsOnPage])));
    } else {
      const onPage = new Set(idsOnPage);
      setSelectedIds((prev) => prev.filter((id) => !onPage.has(id)));
    }
  };

  const handleToggleSelect = (meetingId) => {
    setSelectedIds((prev) =>
      prev.includes(meetingId) ? prev.filter((id) => id !== meetingId) : [...prev, meetingId]
    );
  };

  const isAllCurrentSelected =
    currentMeetings.length > 0 && currentMeetings.every((m) => selectedIds.includes(m.id));

  const statusOf = (status) => STATUS[status] || { label: status || 'Draft', cls: '' };
  const noMeetingsAtAll = facets.total === 0 && !filtered;

  return (
    <div className="stack gap-14 rise">
      <div className="page-head">
        <div>
          <h1>Meeting archive</h1>
          <p>
            Recordings, word-timestamped transcripts and generated minutes, all stored locally.
          </p>
        </div>
        <div className="page-head__actions">
          {selectedIds.length > 0 && (
            <button className="btn btn--danger" onClick={() => onBulkDeleteMeetings(selectedIds)}>
              <Trash size={15} />
              Delete {selectedIds.length}
            </button>
          )}
          <button className="btn btn--ghost" onClick={onOpenTrash} title="Deleted meetings, restorable for 30 days">
            <Trash size={15} />
            Trash
          </button>
          <button className="btn btn--ghost" onClick={onImportFile}>
            <Upload size={15} />
            Import file
          </button>
          <button className="btn btn--primary" onClick={onNewRecording}>
            <Plus size={15} />
            New recording
          </button>
        </div>
      </div>

      {noMeetingsAtAll ? (
        <div className="card">
          <div className="empty">
            <span className="empty__icon">
              <Mic size={22} />
            </span>
            <h3>No meetings yet</h3>
            <p>
              Record a call and the audio lands in <span className="mono">archive_meetings</span>,
              ready for on-demand transcription and AI minutes.
            </p>
            <button className="btn btn--primary btn--lg" onClick={onNewRecording}>
              <Mic size={16} />
              Start your first recording
            </button>
          </div>
        </div>
      ) : (
        <>
          <div className="toolbar">
            <label className="row gap-8" style={{ cursor: 'pointer' }}>
              <input
                type="checkbox"
                className="check"
                checked={isAllCurrentSelected}
                onChange={handleSelectAll}
              />
              <span style={{ fontSize: '0.82rem' }} className="muted">
                Select page
              </span>
            </label>

            <div className="row gap-8 grow" style={{ maxWidth: 320 }}>
              <Search size={15} className="subtle" />
              <input
                className="field"
                style={{ padding: '6px 10px' }}
                placeholder="Search titles, tags, people…"
                value={query}
                onChange={(e) => setQuery(e.target.value)}
                aria-label="Search meetings"
              />
            </div>

            <span className="subtle" style={{ fontSize: '0.79rem', marginLeft: 'auto' }}>
              {selectedIds.length > 0
                ? `${selectedIds.length} selected`
                : `${totalMeetings} meeting${totalMeetings === 1 ? '' : 's'}`}
            </span>

            <div className="filters" style={{ flexBasis: '100%' }}>
              <select className="field" value={filters.status} onChange={set('status')} aria-label="Status">
                {STATUS_FILTERS.map(([v, l]) => <option key={v} value={v}>{l}</option>)}
              </select>
              {facets.tags.length > 0 && (
                <select className="field" value={filters.tag} onChange={set('tag')} aria-label="Tag">
                  <option value="">Any tag</option>
                  {facets.tags.map((t) => <option key={t} value={t}>{t}</option>)}
                </select>
              )}
              {facets.people.length > 0 && (
                <select className="field" value={filters.participant} onChange={set('participant')} aria-label="Person">
                  <option value="">Anyone</option>
                  {facets.people.map((p) => <option key={p} value={p}>{p}</option>)}
                </select>
              )}
              <input type="date" className="field field--date" value={filters.date_from} onChange={set('date_from')}
                aria-label="From date" title="From" />
              <span className="subtle">–</span>
              <input type="date" className="field field--date" value={filters.date_to} onChange={set('date_to')}
                aria-label="To date" title="To" />
              <select className="field" value={filters.sort} onChange={set('sort')} aria-label="Sort">
                <option value="newest">Newest recorded</option>
                <option value="date">Meeting date</option>
              </select>
              {filtered && (
                <button className="btn btn--quiet btn--sm" onClick={clearFilters}>Clear filters</button>
              )}
            </div>
          </div>

          <div className="stack gap-8">
            {result.meetings === null && (
              <div className="progress-strip"><span className="spinner" /> Loading…</div>
            )}
            {currentMeetings.map((m) => {
              const badge = statusOf(m.status);
              const isSelected = selectedIds.includes(m.id);

              return (
                <div
                  key={m.id}
                  className={`meeting-row ${isSelected ? 'is-selected' : ''}`}
                  onClick={() => onSelectMeeting(m.id)}
                >
                  <input
                    type="checkbox"
                    className="check"
                    checked={isSelected}
                    onChange={() => handleToggleSelect(m.id)}
                    onClick={(e) => e.stopPropagation()}
                    aria-label={`Select ${m.title}`}
                  />

                  <span className="meeting-row__avatar">
                    <Headphones size={18} />
                  </span>

                  <div className="meeting-row__main">
                    <div className="meeting-row__title">{m.title}</div>
                    <div className="meeting-row__meta">
                      <span>
                        <Calendar size={13} />
                        {m.meeting_date}
                      </span>
                      {(m.people || []).length > 0 && (
                        <span title={m.people.join(', ')}>
                          {m.people.slice(0, 3).join(', ')}{m.people.length > 3 ? ` +${m.people.length - 3}` : ''}
                        </span>
                      )}
                      {(m.tags || []).slice(0, 4).map((t) => (
                        <span key={t} className="chip chip--tag">{t}</span>
                      ))}
                    </div>
                  </div>

                  <span className={`chip ${badge.cls}`}>{badge.label}</span>

                  <div className="meeting-row__actions" onClick={(e) => e.stopPropagation()}>
                    <button className="btn btn--ghost btn--sm" onClick={() => onSelectMeeting(m.id)}>
                      Open
                    </button>
                    <button
                      className="btn btn--danger btn--sm btn--icon"
                      onClick={() => onDeleteMeeting(m.id)}
                      aria-label="Delete meeting"
                    >
                      <Trash size={15} />
                    </button>
                  </div>
                </div>
              );
            })}

            {result.meetings !== null && currentMeetings.length === 0 && (
              <div className="card">
                <div className="empty">
                  <span className="empty__icon">
                    <Search size={20} />
                  </span>
                  <h3>No matches</h3>
                  <p>No meetings match these filters.</p>
                  {filtered && <button className="btn btn--ghost" onClick={clearFilters}>Clear filters</button>}
                </div>
              </div>
            )}
          </div>

          {totalPages > 1 && (
            <div className="toolbar">
              <span className="subtle" style={{ fontSize: '0.79rem' }}>
                {startIndex + 1}–{endIndex} of {totalMeetings}
              </span>

              <div className="pager" style={{ marginLeft: 'auto' }}>
                <button
                  className="btn btn--quiet btn--sm btn--icon"
                  onClick={() => setPage((p) => Math.max(1, p - 1))}
                  disabled={page === 1}
                  aria-label="Previous page"
                >
                  <ChevronLeft size={15} />
                </button>

                {pageNumbers(page, totalPages).map((n) => (typeof n === 'number' ? (
                  <button
                    key={n}
                    className={`pager__num ${n === page ? 'is-active' : ''}`}
                    onClick={() => setPage(n)}
                  >
                    {n}
                  </button>
                ) : <span key={n} className="subtle">…</span>))}

                <button
                  className="btn btn--quiet btn--sm btn--icon"
                  onClick={() => setPage((p) => Math.min(totalPages, p + 1))}
                  disabled={page === totalPages}
                  aria-label="Next page"
                >
                  <ChevronRight size={15} />
                </button>
              </div>
            </div>
          )}
        </>
      )}
    </div>
  );
}
