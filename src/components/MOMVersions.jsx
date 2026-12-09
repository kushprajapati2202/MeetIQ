import React, { useEffect, useMemo, useState } from 'react';
import { jsonFetch } from '../lib/ai';
import { diffLines } from '../lib/diff';
import { Clock, Undo, X } from './Icons';

const REASON = {
  regenerated: 'Replaced by regenerated minutes',
  edited: 'Replaced by an edit',
  restored: 'Replaced by a restore'
};

const when = (iso) => {
  if (!iso) return '';
  const d = new Date(iso.endsWith('Z') ? iso : `${iso}Z`);
  return d.toLocaleString(undefined, { day: 'numeric', month: 'short', hour: '2-digit', minute: '2-digit' });
};

// Earlier versions of the minutes: what changed compared with the current
// minutes, and restoring one (which keeps the current minutes as a version too).
export default function MOMVersions({ meetingId, current, onRestored, onClose, showToast }) {
  const [versions, setVersions] = useState(null);
  const [selected, setSelected] = useState(null); // full version
  const [restoring, setRestoring] = useState(false);

  useEffect(() => {
    jsonFetch(`/api/meetings/${meetingId}/mom/versions`)
      .then((list) => {
        setVersions(list);
        if (list.length) open(list[0].id);
      })
      .catch((err) => {
        setVersions([]);
        showToast && showToast(err.message, 'error');
      });
  }, [meetingId]);

  const open = async (id) => {
    try {
      setSelected(await jsonFetch(`/api/meetings/${meetingId}/mom/versions/${id}`));
    } catch (err) {
      showToast && showToast(err.message, 'error');
    }
  };

  const diff = useMemo(
    () => (selected ? diffLines(selected.markdown_content, current || '') : []),
    [selected, current]
  );
  const changes = diff.filter((d) => d.type !== 'same').length;

  const restore = async () => {
    setRestoring(true);
    try {
      const mom = await jsonFetch(`/api/meetings/${meetingId}/mom/versions/${selected.id}/restore`, { method: 'POST' });
      onRestored(mom);
      showToast && showToast('Earlier minutes restored. The minutes they replaced are kept in the history.', 'success');
      onClose();
    } catch (err) {
      showToast && showToast(err.message, 'error');
      setRestoring(false);
    }
  };

  return (
    <div className="overlay" onClick={onClose}>
      <div className="dialog dialog--wide" role="dialog" aria-modal="true" aria-label="Minutes history"
        onClick={(e) => e.stopPropagation()}>
        <div className="row gap-8">
          <h3 className="grow" style={{ margin: 0 }}>Minutes history</h3>
          <button className="btn btn--quiet btn--sm btn--icon" onClick={onClose} aria-label="Close"><X size={15} /></button>
        </div>
        <p>Every time the minutes are regenerated, edited or restored, the version they replace is kept here.</p>

        {versions === null ? (
          <div className="progress-strip" style={{ marginTop: 14 }}><span className="spinner" /> Loading…</div>
        ) : versions.length === 0 ? (
          <p style={{ marginTop: 14 }}>No earlier versions yet.</p>
        ) : (
          <div className="versions">
            <div className="versions__list">
              {versions.map((v) => (
                <button key={v.id} className={`versions__item ${selected?.id === v.id ? 'is-active' : ''}`}
                  onClick={() => open(v.id)}>
                  <div className="row gap-6">
                    <Clock size={12} />
                    <strong>{when(v.created_at)}</strong>
                    {v.status === 'approved' && <span className="badge-status approved">approved</span>}
                    {v.edited && <span className="badge-status edited">edited</span>}
                  </div>
                  <div className="subtle">{REASON[v.reason] || v.reason} · {when(v.replaced_at)}</div>
                  <div className="subtle">{v.model_used || 'unknown model'} · {v.template || 'general'}</div>
                </button>
              ))}
            </div>
            <div className="versions__view">
              {selected && (
                <>
                  <div className="row gap-8" style={{ flexWrap: 'wrap' }}>
                    <span className="subtle grow" style={{ fontSize: '0.8rem' }}>
                      {changes === 0
                        ? 'Same as the current minutes.'
                        : <>Changes from this version to the current minutes: <span className="diff__del">removed</span>{' '}
                          <span className="diff__add">added</span></>}
                    </span>
                    <button className="btn btn--primary btn--sm" onClick={restore} disabled={restoring || changes === 0}>
                      {restoring ? <span className="spinner" /> : <Undo size={14} />}
                      Restore this version
                    </button>
                  </div>
                  <div className="diff" aria-label="Differences">
                    {diff.map((d, i) => (
                      <div key={i} className={`diff__${d.type}`}>
                        {d.type === 'add' ? '+ ' : d.type === 'del' ? '- ' : '  '}{d.text || ' '}
                      </div>
                    ))}
                  </div>
                </>
              )}
            </div>
          </div>
        )}
      </div>
    </div>
  );
}
