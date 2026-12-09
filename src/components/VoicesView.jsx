import React, { useState, useEffect, useRef } from 'react';
import { jsonFetch } from '../lib/ai';
import { Headphones, Play, Pause, Trash, Edit, Check, X, Calendar, Refresh, Info, Lock } from './Icons';

// One shared player, so starting a clip stops the previous one.
function useClipPlayer() {
  const audioRef = useRef(null);
  const [playing, setPlaying] = useState(null);

  useEffect(() => () => audioRef.current?.pause(), []);

  const toggle = (speakerId) => {
    if (!speakerId) return;
    if (playing === speakerId) {
      audioRef.current?.pause();
      setPlaying(null);
      return;
    }
    audioRef.current?.pause();
    const audio = new Audio(`/api/voices/speakers/${speakerId}/clip`);
    audio.onended = () => setPlaying(null);
    audio.onerror = () => setPlaying(null);
    audio.play().catch(() => setPlaying(null));
    audioRef.current = audio;
    setPlaying(speakerId);
  };
  return { playing, toggle };
}

function PlayButton({ speakerId, player, label = 'Play' }) {
  const on = player.playing === speakerId;
  return (
    <button className="btn btn--ghost btn--sm" onClick={() => player.toggle(speakerId)} disabled={!speakerId}
      aria-label={on ? 'Stop clip' : 'Play a clip of this voice'}>
      {on ? <Pause size={13} /> : <Play size={13} />}
      {on ? 'Stop' : label}
    </button>
  );
}

function NameForm({ speaker, people, onAssign }) {
  const [name, setName] = useState('');
  const listId = `people-${speaker.id}`;
  const submit = (e) => {
    e.preventDefault();
    if (name.trim()) onAssign(speaker, { name: name.trim() });
  };
  return (
    <form className="row gap-8 voice-name" onSubmit={submit}>
      <input className="field" list={listId} placeholder="Who is this?" value={name} onChange={(e) => setName(e.target.value)} />
      <datalist id={listId}>
        {people.map((p) => <option key={p.id} value={p.name} />)}
      </datalist>
      <button className="btn btn--primary btn--sm" type="submit" disabled={!name.trim()}>
        <Check size={13} />
        Save
      </button>
    </form>
  );
}

export default function VoicesView({ onOpenMeeting, showToast }) {
  const [status, setStatus] = useState(null);
  const [people, setPeople] = useState([]);
  const [speakers, setSpeakers] = useState([]);
  const [filter, setFilter] = useState('unnamed'); // unnamed, all
  const [editing, setEditing] = useState(null); // person id being renamed
  const [draft, setDraft] = useState('');
  const [confirmDelete, setConfirmDelete] = useState(null);
  const player = useClipPlayer();
  const pollRef = useRef(null);

  const load = async () => {
    try {
      const [s, p, sp] = await Promise.all([
        jsonFetch('/api/voices/status'),
        jsonFetch('/api/voices/people'),
        jsonFetch('/api/voices/speakers')
      ]);
      setStatus(s);
      setPeople(p);
      setSpeakers(sp);
    } catch (err) {
      showToast && showToast(err.message, 'error');
    }
  };

  useEffect(() => {
    load();
    return () => clearTimeout(pollRef.current);
  }, []);

  const assign = async (speaker, body) => {
    try {
      const res = await jsonFetch(`/api/voices/speakers/${speaker.id}/assign`, { method: 'POST', body: JSON.stringify(body) });
      const n = res.recognised_elsewhere.length;
      showToast && showToast(
        `Saved as ${res.speaker.person_name}.` + (n ? ` Also recognised in ${n} other place${n === 1 ? '' : 's'}.` : ''),
        'success'
      );
      load();
    } catch (err) {
      showToast && showToast(err.message, 'error');
    }
  };

  const unassign = async (speaker) => {
    try {
      await jsonFetch(`/api/voices/speakers/${speaker.id}/unassign`, { method: 'POST' });
      load();
    } catch (err) {
      showToast && showToast(err.message, 'error');
    }
  };

  const rename = async (person) => {
    try {
      await jsonFetch(`/api/voices/people/${person.id}`, { method: 'PATCH', body: JSON.stringify({ name: draft }) });
      setEditing(null);
      load();
    } catch (err) {
      showToast && showToast(err.message, 'error');
    }
  };

  const remove = async (person) => {
    setConfirmDelete(null);
    try {
      await jsonFetch(`/api/voices/people/${person.id}`, { method: 'DELETE' });
      showToast && showToast(`Deleted ${person.name}'s voiceprint.`, 'success');
      load();
    } catch (err) {
      showToast && showToast(err.message, 'error');
    }
  };

  const identifyAll = async () => {
    try {
      const { started } = await jsonFetch('/api/voices/identify-all', { method: 'POST' });
      showToast && showToast(started ? `Listening to ${started} meeting${started === 1 ? '' : 's'}… this page refreshes as they finish.` : 'Every meeting is already done.', 'info');
      const tick = async () => {
        await load();
        pollRef.current = setTimeout(tick, 8000);
      };
      if (started) tick();
    } catch (err) {
      showToast && showToast(err.message, 'error');
    }
  };

  useEffect(() => {
    if (status && status.meetings_pending.length === 0) clearTimeout(pollRef.current);
  }, [status]);

  const unnamed = speakers.filter((s) => !s.person_id);
  const suggested = unnamed.filter((s) => s.suggested_person_id);
  const shown = filter === 'unnamed' ? unnamed : speakers;

  // Group speakers by meeting, newest first (the API's order).
  const groups = [];
  shown.forEach((s) => {
    let g = groups.find((x) => x.meeting_id === s.meeting_id);
    if (!g) groups.push((g = { meeting_id: s.meeting_id, title: s.meeting_title, date: s.meeting_date, speakers: [] }));
    g.speakers.push(s);
  });

  return (
    <div className="stack gap-14 rise">
      <div className="page-head">
        <div>
          <h1>Voices</h1>
          <p>
            Tell the app who is speaking once and it recognises them in every meeting after that.
            Play a clip, type the name, done.
          </p>
        </div>
        {status && status.meetings_pending.length > 0 && (
          <div className="page-head__actions">
            <button className="btn btn--primary" onClick={identifyAll}>
              <Refresh size={15} />
              Find voices in {status.meetings_pending.length} meeting{status.meetings_pending.length === 1 ? '' : 's'}
            </button>
          </div>
        )}
      </div>

      {status && !status.model_installed && (
        <div className="note note--warning">
          <span className="note__icon"><Info size={16} /></span>
          <div>
            <strong>The voice models aren't installed.</strong> Needed:
            {(status.missing || []).map((m) => (
              <div key={m.path}>
                <span className="mono">{m.path}</span> from{' '}
                <a href={m.url} className="mono">{m.url}</a>
              </div>
            ))}
          </div>
        </div>
      )}

      <div className="note">
        <span className="note__icon"><Lock size={16} /></span>
        <div>
          Voiceprints are stored only in this app's local database and are never uploaded.
          Deleting a person removes their voiceprint everywhere.
        </div>
      </div>

      {/* ---------------------------------------------------------- library -- */}
      <section className="card">
        <div className="card__head">
          <div>
            <div className="card__title"><Headphones size={17} /> Voice library</div>
            <div className="card__desc">
              {people.length ? `${people.length} known voice${people.length === 1 ? '' : 's'}` : 'Nobody named yet'}
            </div>
          </div>
        </div>
        {people.length === 0 ? (
          <div className="card__body subtle" style={{ fontSize: '0.86rem' }}>
            Name a speaker below and they appear here. Each meeting they're named in makes the
            voiceprint more reliable.
          </div>
        ) : (
          <div className="voice-grid">
            {people.map((p) => (
              <div key={p.id} className="voice-card">
                <span className="voice-card__avatar">{p.name.slice(0, 1).toUpperCase()}</span>
                <div className="grow">
                  {editing === p.id ? (
                    <form className="row gap-6" onSubmit={(e) => { e.preventDefault(); rename(p); }}>
                      <input className="field field--inline grow" autoFocus value={draft} onChange={(e) => setDraft(e.target.value)} />
                      <button className="btn btn--primary btn--sm btn--icon" type="submit" aria-label="Save name"><Check size={13} /></button>
                      <button className="btn btn--quiet btn--sm btn--icon" type="button" onClick={() => setEditing(null)} aria-label="Cancel"><X size={13} /></button>
                    </form>
                  ) : (
                    <div className="voice-card__name">{p.name}</div>
                  )}
                  <div className="voice-card__meta">
                    {p.meetings} meeting{p.meetings === 1 ? '' : 's'} · {Math.max(1, Math.round(p.seconds / 60))} min of voice
                    {p.samples > 0 && ` · ${p.samples} sample${p.samples === 1 ? '' : 's'}`}
                  </div>
                </div>
                <div className="row gap-6">
                  <PlayButton speakerId={p.sample_speaker_id} player={player} />
                  <button className="btn btn--quiet btn--sm btn--icon" onClick={() => { setEditing(p.id); setDraft(p.name); }} aria-label={`Rename ${p.name}`}>
                    <Edit size={13} />
                  </button>
                  <button className="btn btn--quiet btn--sm btn--icon" onClick={() => setConfirmDelete(p)} aria-label={`Delete ${p.name}`}>
                    <Trash size={13} />
                  </button>
                </div>
              </div>
            ))}
          </div>
        )}
      </section>

      {/* -------------------------------------------------------- speakers -- */}
      <div className="toolbar">
        <div className="segmented">
          <button className={filter === 'unnamed' ? 'is-active' : ''} onClick={() => setFilter('unnamed')}>
            To name · {unnamed.length}
          </button>
          <button className={filter === 'all' ? 'is-active' : ''} onClick={() => setFilter('all')}>
            All speakers · {speakers.length}
          </button>
        </div>
        {suggested.length > 0 && filter === 'unnamed' && (
          <span className="subtle" style={{ fontSize: '0.8rem', marginLeft: 'auto' }}>
            {suggested.length} with a likely match — check and confirm
          </span>
        )}
      </div>

      {groups.length === 0 ? (
        <div className="card">
          <div className="empty">
            <span className="empty__icon"><Headphones size={22} /></span>
            <h3>{speakers.length === 0 ? 'No voices found yet' : 'Everyone is named'}</h3>
            <p>
              {speakers.length === 0
                ? 'Voices are found automatically after a meeting is transcribed. Use “Find voices” for meetings transcribed before this feature existed.'
                : 'New voices from upcoming meetings will show up here.'}
            </p>
          </div>
        </div>
      ) : (
        groups.map((g) => (
          <section key={g.meeting_id} className="card">
            <div className="card__head">
              <div>
                <div className="card__title">{g.title}</div>
                <div className="card__desc"><Calendar size={12} /> {g.date}</div>
              </div>
              <div className="card__actions">
                <button className="btn btn--ghost btn--sm" onClick={() => onOpenMeeting(g.meeting_id)}>Open meeting</button>
              </div>
            </div>
            <div className="card__body stack gap-10">
              {g.speakers.map((s) => (
                <div key={s.id} className={`voice-row ${s.person_id ? 'is-named' : ''}`}>
                  <PlayButton speakerId={s.id} player={player} label={`Play ${s.sample_label}`} />
                  <div className="grow stack gap-6">
                    <div className="row wrap gap-8">
                      <strong>{s.person_name || s.label}</strong>
                      {s.person_name && !s.confirmed && (
                        <span className="chip chip--info" title={`Voice similarity ${Math.round((s.match_score || 0) * 100)}%`}>
                          recognised automatically
                        </span>
                      )}
                      {s.channel === 'left' && <span className="chip">your microphone</span>}
                      <span className="subtle" style={{ fontSize: '0.78rem' }}>
                        {Math.max(1, Math.round(s.seconds / 60))} min · {s.line_count} lines
                      </span>
                    </div>
                    {s.person_name ? (
                      <div className="row gap-8">
                        {!s.confirmed && (
                          <button className="btn btn--ghost btn--sm" onClick={() => assign(s, { person_id: s.person_id })}>
                            <Check size={13} /> Yes, it's {s.person_name}
                          </button>
                        )}
                        <button className="btn btn--quiet btn--sm" onClick={() => unassign(s)}>
                          <X size={13} /> Not {s.person_name}
                        </button>
                      </div>
                    ) : (
                      <div className="row wrap gap-8">
                        {s.suggested_name && (
                          <button className="btn btn--ghost btn--sm" onClick={() => assign(s, { person_id: s.suggested_person_id })}
                            title={`Voice similarity ${Math.round(s.suggested_score * 100)}%`}>
                            Is it {s.suggested_name}?
                          </button>
                        )}
                        <NameForm speaker={s} people={people} onAssign={assign} />
                      </div>
                    )}
                  </div>
                </div>
              ))}
            </div>
          </section>
        ))
      )}

      {confirmDelete && (
        <div className="overlay" onClick={() => setConfirmDelete(null)}>
          <div className="dialog" onClick={(e) => e.stopPropagation()}>
            <div className="dialog__icon" style={{ background: 'var(--danger-soft)', color: 'var(--danger)' }}>
              <Trash size={21} />
            </div>
            <h3>Delete {confirmDelete.name}'s voiceprint?</h3>
            <p>
              Their lines in past meetings go back to “Speaker N”, and they won't be recognised in
              new meetings until you name them again.
            </p>
            <div className="dialog__actions">
              <button className="btn btn--ghost" onClick={() => setConfirmDelete(null)}>Cancel</button>
              <button className="btn btn--danger-solid" onClick={() => remove(confirmDelete)}>Delete voiceprint</button>
            </div>
          </div>
        </div>
      )}
    </div>
  );
}
