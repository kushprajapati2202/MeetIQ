import React, { useState, useEffect, useRef } from 'react';
import { jsonFetch } from '../lib/ai';
import { Image, Sparkles, Refresh } from './Icons';

const STATUS_LABEL = {
  pending: 'Not read yet',
  empty: 'No slide content',
  duplicate: 'Same as previous',
  error: 'Failed'
};

export default function SlidesPanel({ meetingId, onJumpToTime, showToast }) {
  const [data, setData] = useState(null);
  const [showAll, setShowAll] = useState(false);
  const timerRef = useRef(null);

  const load = async () => {
    try {
      setData(await jsonFetch(`/api/meetings/${meetingId}/slides`));
    } catch (err) {
      /* shown as empty state */
    }
  };

  useEffect(() => {
    setData(null);
    load();
    return () => clearTimeout(timerRef.current);
  }, [meetingId]);

  const job = data?.job;
  const running = job && ['extracting', 'queued', 'analyzing'].includes(job.stage);

  // Poll while a background job runs.
  useEffect(() => {
    clearTimeout(timerRef.current);
    if (running) timerRef.current = setTimeout(load, 3000);
  }, [data]);

  const post = async (path, body) => {
    try {
      await jsonFetch(`/api/meetings/${meetingId}/slides/${path}`, { method: 'POST', body: JSON.stringify(body || {}) });
      await load();
    } catch (err) {
      showToast && showToast(err.message, 'error');
    }
  };

  const frames = data?.frames || [];
  const pending = frames.filter((f) => f.status === 'pending' || f.status === 'error').length;
  const useful = frames.filter((f) => f.status === 'done');
  const shown = showAll ? frames : frames.filter((f) => f.status === 'done' || f.status === 'pending');

  return (
    <section className="card">
      <div className="card__head">
        <div>
          <div className="card__title">
            <Image size={17} />
            Screen share
            {useful.length > 0 && <span className="chip">{useful.length} slides</span>}
          </div>
          <div className="card__desc">
            Frames from the video, read by {data?.vision_model || 'the vision model'} · included in the minutes
          </div>
        </div>
        <div className="card__actions">
          {frames.length > 0 && (
            <button className="btn btn--ghost btn--sm" onClick={() => setShowAll((v) => !v)}>
              {showAll ? 'Hide empty' : 'Show all frames'}
            </button>
          )}
          {pending > 0 && !running && (
            <button className="btn btn--primary btn--sm" onClick={() => post('analyze')} disabled={!data?.vision_installed}
              title={data?.vision_installed ? '' : `Run: ollama pull ${data?.vision_model}`}>
              <Sparkles size={14} />
              Read {pending} frame{pending === 1 ? '' : 's'}
            </button>
          )}
        </div>
      </div>

      {running && (
        <div className="progress-strip" style={{ margin: 14 }}>
          <span className="spinner" />
          {job.stage === 'extracting'
            ? 'Taking frames from the video…'
            : job.stage === 'queued'
              ? 'Waiting for the vision model…'
              : `Reading frame ${Math.min(job.done + 1, job.total)} of ${job.total} (about 30–60 s each on CPU)…`}
        </div>
      )}
      {job?.stage === 'error' && (
        <div className="card__body subtle" style={{ fontSize: '0.84rem' }}>Last run failed: {job.error}</div>
      )}

      {frames.length === 0 && !running ? (
        <div className="empty">
          <span className="empty__icon"><Image size={22} /></span>
          <h3>No screen frames</h3>
          <p>
            Frames are captured when you import a video recording (e.g. from OBS). For a video that
            is still in the watched folder you can capture them now.
          </p>
          <button className="btn btn--ghost" onClick={() => post('extract')}>
            <Refresh size={15} />
            Capture from original video
          </button>
        </div>
      ) : (
        <div className="slides">
          {shown.map((f) => (
            <figure key={f.id} className={`slide slide--${f.status}`}>
              <button className="slide__img" onClick={() => onJumpToTime && onJumpToTime(f.time_seconds)} title="Play from here">
                <img src={f.image_url} alt={`Screen at ${f.label}`} loading="lazy" />
                <span className="slide__time">{f.label}</span>
              </button>
              <figcaption>
                {f.status === 'done' ? f.description : <span className="subtle">{STATUS_LABEL[f.status] || f.status}</span>}
              </figcaption>
            </figure>
          ))}
        </div>
      )}
    </section>
  );
}
