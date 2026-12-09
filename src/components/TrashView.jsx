import React, { useEffect, useState } from 'react';
import ConfirmDialog from './ConfirmDialog';
import { jsonFetch } from '../lib/ai';
import { Trash, Undo, ArrowLeft, Alert } from './Icons';

const day = (iso) => {
  if (!iso) return '';
  const d = new Date(iso.endsWith('Z') ? iso : `${iso}Z`);
  return d.toLocaleDateString(undefined, { day: 'numeric', month: 'short', year: 'numeric' });
};

// Deleted meetings: restorable until they are removed for good after 30 days.
export default function TrashView({ onBack, onChanged, showToast }) {
  const [items, setItems] = useState(null);
  const [confirm, setConfirm] = useState(null); // {id, title} or 'all'

  const load = () =>
    jsonFetch('/api/trash')
      .then(setItems)
      .catch((err) => {
        setItems([]);
        showToast(err.message, 'error');
      });

  useEffect(() => {
    load();
  }, []);

  const restore = async (m) => {
    try {
      await jsonFetch(`/api/meetings/${m.id}/restore`, { method: 'POST' });
      setItems((prev) => prev.filter((x) => x.id !== m.id));
      onChanged();
      showToast(`Restored “${m.title}”.`, 'success');
    } catch (err) {
      showToast(err.message, 'error');
    }
  };

  const destroy = async () => {
    const target = confirm;
    setConfirm(null);
    try {
      if (target === 'all') {
        await jsonFetch('/api/trash', { method: 'DELETE' });
        setItems([]);
      } else {
        await jsonFetch(`/api/trash/${target.id}`, { method: 'DELETE' });
        setItems((prev) => prev.filter((x) => x.id !== target.id));
      }
      showToast('Deleted permanently.', 'success');
    } catch (err) {
      showToast(err.message, 'error');
    }
  };

  return (
    <div className="stack gap-14 rise">
      <div className="page-head">
        <div>
          <h1>Trash</h1>
          <p>Deleted meetings stay here for 30 days, then they and their recordings are removed for good.</p>
        </div>
        <div className="page-head__actions">
          <button className="btn btn--ghost" onClick={onBack}>
            <ArrowLeft size={15} />
            Meetings
          </button>
          {items && items.length > 0 && (
            <button className="btn btn--danger" onClick={() => setConfirm('all')}>
              <Trash size={15} />
              Empty trash
            </button>
          )}
        </div>
      </div>

      {items === null ? (
        <div className="progress-strip"><span className="spinner" /> Loading…</div>
      ) : items.length === 0 ? (
        <div className="card">
          <div className="empty">
            <span className="empty__icon"><Trash size={22} /></span>
            <h3>Trash is empty</h3>
            <p>Meetings you delete appear here, and can be restored for 30 days.</p>
          </div>
        </div>
      ) : (
        <div className="stack gap-8">
          {items.map((m) => (
            <div key={m.id} className="meeting-row" style={{ cursor: 'default' }}>
              <div className="meeting-row__main">
                <div className="meeting-row__title">{m.title}</div>
                <div className="meeting-row__meta">
                  <span>{m.meeting_date}</span>
                  <span>Deleted {day(m.deleted_at)} · removed for good {day(m.purge_at)}</span>
                </div>
              </div>
              <div className="row gap-8">
                <button className="btn btn--ghost btn--sm" onClick={() => restore(m)}>
                  <Undo size={14} />
                  Restore
                </button>
                <button className="btn btn--danger btn--sm btn--icon" onClick={() => setConfirm(m)}
                  aria-label={`Delete ${m.title} permanently`}>
                  <Trash size={15} />
                </button>
              </div>
            </div>
          ))}
        </div>
      )}

      {confirm && (
        <ConfirmDialog
          icon={<Alert size={21} />}
          title={confirm === 'all' ? `Permanently delete ${items.length} meetings?` : 'Delete permanently?'}
          confirmLabel="Delete permanently"
          onCancel={() => setConfirm(null)}
          onConfirm={destroy}
        >
          {confirm === 'all'
            ? 'Every meeting in the trash, with its recording, transcript and minutes, is removed from '
            : `“${confirm.title}”, with its recording, transcript and minutes, is removed from `}
          <span className="mono">archive_meetings</span>. This cannot be undone.
        </ConfirmDialog>
      )}
    </div>
  );
}
