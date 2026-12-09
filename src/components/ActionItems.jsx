import React, { useEffect, useState } from 'react';
import { jsonFetch, stamp, today } from '../lib/ai';
import { ListChecks, Plus, Trash, Refresh, Clock } from './Icons';

const PRIORITY_CLS = { High: 'chip--danger', Medium: 'chip--warning', Low: 'chip--info' };

const addDays = (iso, n) => {
  const [y, m, d] = iso.split('-').map(Number);
  const t = new Date(y, m - 1, d + n);
  return `${t.getFullYear()}-${String(t.getMonth() + 1).padStart(2, '0')}-${String(t.getDate()).padStart(2, '0')}`;
};

// overdue / soon (within 2 days) / '' for an open item with a resolved due date.
export const dueState = (item) => {
  if (!item.due_on || item.status === 'done') return '';
  const now = today();
  if (item.due_on < now) return 'overdue';
  return item.due_on <= addDays(now, 2) ? 'soon' : '';
};

const SOURCE_BADGE = {
  edited: ['edited', 'Changed by hand: kept as it is when the minutes are regenerated'],
  manual: ['added', 'Added by hand: kept when the minutes are regenerated']
};

export function ActionItemRow({ item, onChange, onDelete, onJumpToTime, meetingLabel, onOpenMeeting }) {
  const [editing, setEditing] = useState(null); // field being edited
  const [draft, setDraft] = useState('');
  const done = item.status === 'done';
  const due = dueState(item);
  const badge = SOURCE_BADGE[item.source];

  const save = async (fields) => {
    try {
      const updated = await jsonFetch(`/api/action-items/${item.id}`, {
        method: 'PATCH',
        body: JSON.stringify(fields)
      });
      onChange(updated);
    } catch (err) {
      onChange(item, err);
    }
  };

  const startEdit = (field) => {
    setEditing(field);
    setDraft(item[field] || '');
  };

  const commit = () => {
    const field = editing;
    setEditing(null);
    if (field && draft.trim() !== (item[field] || '') && (field !== 'description' || draft.trim())) {
      save({ [field]: draft.trim() });
    }
  };

  const editable = (field, placeholder) =>
    editing === field ? (
      <input
        className="field field--inline"
        autoFocus
        value={draft}
        placeholder={placeholder}
        onChange={(e) => setDraft(e.target.value)}
        onBlur={commit}
        onKeyDown={(e) => {
          if (e.key === 'Enter') commit();
          if (e.key === 'Escape') setEditing(null);
        }}
      />
    ) : (
      <button className={`action__field ${item[field] ? '' : 'is-empty'}`} onClick={() => startEdit(field)} title="Click to edit">
        {item[field] || placeholder}
      </button>
    );

  return (
    <div className={`action ${done ? 'is-done' : ''}`}>
      <input
        type="checkbox"
        className="check"
        checked={done}
        onChange={() => save({ status: done ? 'open' : 'done' })}
        aria-label={done ? 'Mark as open' : 'Mark as done'}
      />
      <div className="grow stack gap-6">
        <div className="action__desc">{editable('description', 'Describe the task')}</div>
        <div className="action__meta">
          <span>Owner: {editable('owner', 'Unassigned')}</span>
          <span className={due ? `action__due--${due}` : ''}>
            Due: {item.due_date !== item.due_on && editable('due_date', 'No date')}
            {' '}
            <input
              type="date"
              className="action__date"
              value={item.due_on || ''}
              onChange={(e) => save({ due_on: e.target.value })}
              aria-label="Due date"
              title={due === 'overdue' ? 'Overdue' : 'Pick a due date'}
            />
            {due === 'overdue' && ' overdue'}
          </span>
          <select
            className={`chip ${PRIORITY_CLS[item.priority] || ''}`}
            value={item.priority}
            onChange={(e) => save({ priority: e.target.value })}
            aria-label="Priority"
          >
            <option>High</option>
            <option>Medium</option>
            <option>Low</option>
          </select>
          {item.timestamp_seconds != null && onJumpToTime && (
            <button className="cite" onClick={() => onJumpToTime(item.timestamp_seconds)} title="Play where this came up">
              <Clock size={12} /> {stamp(item.timestamp_seconds)}
            </button>
          )}
          {badge && <span className="chip" title={badge[1]}>{badge[0]}</span>}
          {meetingLabel && (
            <button className="cite cite--source" onClick={onOpenMeeting} title="Open meeting">
              {meetingLabel}
            </button>
          )}
        </div>
      </div>
      {onDelete && (
        <button className="btn btn--quiet btn--sm btn--icon" onClick={() => onDelete(item)} aria-label="Delete action item">
          <Trash size={14} />
        </button>
      )}
    </div>
  );
}

export default function ActionItemsPanel({
  meetingId, items, setItems, hasMom, model, onJumpToTime, onOpenMeeting, showToast
}) {
  const [adding, setAdding] = useState('');
  const [extracting, setExtracting] = useState(false);
  const [carried, setCarried] = useState([]);
  const openCount = items.filter((i) => i.status !== 'done').length;

  // Open items from earlier meetings with the same people.
  useEffect(() => {
    setCarried([]);
    jsonFetch(`/api/meetings/${meetingId}/action-items/carried`).then(setCarried).catch(() => {});
  }, [meetingId]);

  const onCarriedChange = (updated, err) => {
    if (err) return showToast && showToast(err.message, 'error');
    setCarried((prev) => prev.map((i) => (i.id === updated.id ? { ...i, ...updated } : i)));
  };

  const onChange = (updated, err) => {
    if (err) return showToast && showToast(err.message, 'error');
    setItems((prev) => prev.map((i) => (i.id === updated.id ? updated : i)));
  };

  const onDelete = async (item) => {
    try {
      await jsonFetch(`/api/action-items/${item.id}`, { method: 'DELETE' });
      setItems((prev) => prev.filter((i) => i.id !== item.id));
    } catch (err) {
      showToast && showToast(err.message, 'error');
    }
  };

  const add = async (e) => {
    e.preventDefault();
    if (!adding.trim()) return;
    try {
      const item = await jsonFetch(`/api/meetings/${meetingId}/action-items`, {
        method: 'POST',
        body: JSON.stringify({ description: adding.trim() })
      });
      setItems((prev) => [...prev, item]);
      setAdding('');
    } catch (err) {
      showToast && showToast(err.message, 'error');
    }
  };

  const reextract = async () => {
    setExtracting(true);
    try {
      const fresh = await jsonFetch(`/api/meetings/${meetingId}/action-items/extract`, {
        method: 'POST',
        body: JSON.stringify({ model_name: model })
      });
      setItems(fresh);
      showToast && showToast(`Found ${fresh.length} action item${fresh.length === 1 ? '' : 's'}.`, 'success');
    } catch (err) {
      showToast && showToast(err.message, 'error');
    } finally {
      setExtracting(false);
    }
  };

  return (
    <section className="card">
      <div className="card__head">
        <div>
          <div className="card__title">
            <ListChecks size={17} />
            Action items
            {items.length > 0 && <span className="chip">{openCount} open</span>}
          </div>
          <div className="card__desc">Taken from the minutes · tick them off as they get done</div>
        </div>
        {hasMom && (
          <div className="card__actions">
            <button className="btn btn--ghost btn--sm" onClick={reextract} disabled={extracting}
              title="Ask the model to re-read the action items from the minutes">
              {extracting ? <span className="spinner" /> : <Refresh size={14} />}
              {extracting ? 'Reading…' : 'Re-extract'}
            </button>
          </div>
        )}
      </div>

      <div className="card__body stack gap-10">
        {items.length === 0 ? (
          <p className="subtle" style={{ fontSize: '0.85rem' }}>
            {hasMom
              ? 'No action items in the minutes. Add one below, or re-extract them with the model.'
              : 'Action items appear here once the minutes are generated.'}
          </p>
        ) : (
          items.map((item) => (
            <ActionItemRow key={item.id} item={item} onChange={onChange} onDelete={onDelete} onJumpToTime={onJumpToTime} />
          ))
        )}

        {carried.length > 0 && (
          <div className="carried">
            <div className="carried__head">Still open from earlier meetings with these people · {carried.length}</div>
            <div className="stack gap-10">
              {carried.map((item) => (
                <ActionItemRow
                  key={item.id}
                  item={item}
                  onChange={onCarriedChange}
                  meetingLabel={`${item.meeting_title}${item.meeting_date ? ` · ${item.meeting_date}` : ''}`}
                  onOpenMeeting={() => onOpenMeeting && onOpenMeeting(item.meeting_id, item.timestamp_seconds)}
                />
              ))}
            </div>
          </div>
        )}

        <form className="row gap-8" onSubmit={add}>
          <input
            className="field"
            placeholder="Add an action item…"
            value={adding}
            onChange={(e) => setAdding(e.target.value)}
          />
          <button className="btn btn--ghost" type="submit" disabled={!adding.trim()}>
            <Plus size={14} />
            Add
          </button>
        </form>
      </div>
    </section>
  );
}
