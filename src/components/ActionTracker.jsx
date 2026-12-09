import React, { useState, useEffect } from 'react';
import { ActionItemRow, dueState } from './ActionItems';
import { jsonFetch, today } from '../lib/ai';
import { ListChecks, Search } from './Icons';

const in7Days = () => {
  const d = new Date();
  d.setDate(d.getDate() + 7);
  return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}`;
};

const FILTERS = {
  open: (i) => i.status === 'open',
  overdue: (i) => dueState(i) === 'overdue',
  week: (i) => i.status === 'open' && i.due_on && i.due_on <= in7Days(),
  done: (i) => i.status === 'done',
  all: () => true
};

const ownerKey = (owner) => (owner || '').trim().split(/\s+/)[0].toLowerCase();

export default function ActionTracker({ onOpenMeeting, showToast }) {
  const [items, setItems] = useState(null);
  const [filter, setFilter] = useState('open');
  const [groupBy, setGroupBy] = useState(() => {
    try {
      return localStorage.getItem('smartmom-actions-group') || 'meeting';
    } catch (e) {
      return 'meeting';
    }
  });
  const [owner, setOwner] = useState('');

  useEffect(() => {
    jsonFetch('/api/action-items')
      .then(setItems)
      .catch((err) => {
        setItems([]);
        showToast && showToast(err.message, 'error');
      });
  }, []);

  const chooseGroup = (g) => {
    setGroupBy(g);
    try {
      localStorage.setItem('smartmom-actions-group', g);
    } catch (e) {
      /* the choice still applies for this visit */
    }
  };

  const onChange = (updated, err) => {
    if (err) return showToast && showToast(err.message, 'error');
    setItems((prev) => prev.map((i) => (i.id === updated.id ? { ...i, ...updated } : i)));
  };

  const onDelete = async (item) => {
    try {
      await jsonFetch(`/api/action-items/${item.id}`, { method: 'DELETE' });
      setItems((prev) => prev.filter((i) => i.id !== item.id));
    } catch (err) {
      showToast && showToast(err.message, 'error');
    }
  };

  const all = items || [];
  const counts = Object.fromEntries(Object.entries(FILTERS).map(([k, f]) => [k, all.filter(f).length]));
  const needle = owner.trim().toLowerCase();
  const visible = all
    .filter(FILTERS[filter])
    .filter((i) => !needle || `${i.owner} ${i.description}`.toLowerCase().includes(needle));

  // By meeting: newest meetings first (the API's order). By owner: people A-Z,
  // "Unassigned" last; within a person, soonest due first.
  const groups = [];
  if (groupBy === 'owner') {
    visible.forEach((i) => {
      const key = ownerKey(i.owner) || '~';
      let g = groups.find((x) => x.key === key);
      if (!g) groups.push((g = { key, title: i.owner || 'Unassigned', items: [] }));
      g.items.push(i);
    });
    groups.sort((a, b) => a.key.localeCompare(b.key));
    groups.forEach((g) => g.items.sort((a, b) => (a.due_on || '9999').localeCompare(b.due_on || '9999')));
  } else {
    visible.forEach((i) => {
      let g = groups.find((x) => x.key === i.meeting_id);
      if (!g) groups.push((g = { key: i.meeting_id, meeting_id: i.meeting_id, title: i.meeting_title, date: i.meeting_date, items: [] }));
      g.items.push(i);
    });
  }

  const labels = [
    ['open', `Open · ${counts.open}`],
    ['overdue', `Overdue · ${counts.overdue}`],
    ['week', `Due this week · ${counts.week}`],
    ['done', `Done · ${counts.done}`],
    ['all', 'All']
  ];

  return (
    <div className="stack gap-14 rise">
      <div className="page-head">
        <div>
          <h1>Action items</h1>
          <p>Every action item from your minutes in one place. Tick them off as they get done.</p>
        </div>
      </div>

      <div className="toolbar">
        <div className="segmented">
          {labels.map(([key, label]) => (
            <button key={key} className={filter === key ? 'is-active' : ''} onClick={() => setFilter(key)}>{label}</button>
          ))}
        </div>
        <div className="segmented" aria-label="Group by">
          {[['meeting', 'By meeting'], ['owner', 'By owner']].map(([key, label]) => (
            <button key={key} className={groupBy === key ? 'is-active' : ''} onClick={() => chooseGroup(key)}>{label}</button>
          ))}
        </div>
        <div className="row gap-8 grow" style={{ maxWidth: 320, marginLeft: 'auto' }}>
          <Search size={15} className="subtle" />
          <input className="field" style={{ padding: '6px 10px' }} placeholder="Filter by owner or text…"
            value={owner} onChange={(e) => setOwner(e.target.value)} />
        </div>
      </div>

      {items === null ? (
        <div className="progress-strip"><span className="spinner" /> Loading…</div>
      ) : groups.length === 0 ? (
        <div className="card">
          <div className="empty">
            <span className="empty__icon"><ListChecks size={22} /></span>
            <h3>{all.length === 0 ? 'No action items yet' : 'Nothing here'}</h3>
            <p>
              {all.length === 0
                ? 'Action items are collected automatically when minutes are generated.'
                : filter === 'overdue'
                  ? `Nothing is overdue as of ${today()}.`
                  : 'No action items match this filter.'}
            </p>
          </div>
        </div>
      ) : (
        groups.map((g) => (
          <section key={g.key} className="card">
            <div className="card__head">
              <div>
                <div className="card__title">{g.title}</div>
                <div className="card__desc">
                  {groupBy === 'owner'
                    ? `${g.items.length} item${g.items.length === 1 ? '' : 's'}`
                    : g.date}
                </div>
              </div>
              {g.meeting_id && (
                <div className="card__actions">
                  <button className="btn btn--ghost btn--sm" onClick={() => onOpenMeeting(g.meeting_id)}>Open meeting</button>
                </div>
              )}
            </div>
            <div className="card__body stack gap-10">
              {g.items.map((item) => (
                <ActionItemRow
                  key={item.id}
                  item={item}
                  onChange={onChange}
                  onDelete={onDelete}
                  onJumpToTime={groupBy === 'meeting' ? (t) => onOpenMeeting(g.meeting_id, t) : undefined}
                  meetingLabel={groupBy === 'owner' ? item.meeting_title : undefined}
                  onOpenMeeting={() => onOpenMeeting(item.meeting_id, item.timestamp_seconds)}
                />
              ))}
            </div>
          </section>
        ))
      )}
    </div>
  );
}
