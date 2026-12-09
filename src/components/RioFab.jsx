import React, { useEffect, useState } from 'react';
import { useRio, Orb, statusText } from './RioAssistant';
import { RioLive, RioWave } from './RioVisuals';
import { Sparkles, X, Stop } from './Icons';

// Rio on every page: a floating orb, with a card showing the current exchange.
export default function RioFab({ onOpen }) {
  const [snap, rio] = useRio();
  const [hidden, setHidden] = useState(false);
  const last = snap.messages.at(-1);
  const question = snap.messages.at(-2);
  const busy = ['listening', 'thinking', 'speaking'].includes(snap.state);

  // The card stays up while Rio is busy and for a little while after it answers.
  const [recent, setRecent] = useState(false);
  useEffect(() => {
    if (busy) {
      setRecent(true);
      return undefined;
    }
    const id = setTimeout(() => setRecent(false), 8000);
    return () => clearTimeout(id);
  }, [busy]);

  // A new question brings a dismissed card back.
  useEffect(() => setHidden(false), [snap.messages.length]);

  const showCard = !hidden && (busy || (recent && last?.role === 'assistant'));

  const onOrb = () => {
    if (['thinking', 'speaking'].includes(snap.state)) rio.interrupt();
    else rio.pushToTalk();
  };

  return (
    <div className="rio-fab">
      {showCard && (
        <div className="rio-fab__card rise" role="status">
          <div className="row gap-8">
            <span className="rio-fab__name"><Sparkles size={13} /> Rio</span>
            <span className="subtle rio-fab__status">{statusText(snap)}</span>
            <button className="icon-btn" onClick={() => setHidden(true)} aria-label="Hide">
              <X size={14} />
            </button>
          </div>
          {busy && <RioWave snap={snap} height={44} />}
          {question?.role === 'user' && <p className="rio-fab__q">“{question.content}”</p>}
          {last?.role === 'assistant' && last.content && <p className="rio-fab__a">{last.content}</p>}
          {last?.link && (
            <a className="btn btn--ghost btn--sm" href={last.link} target="_blank" rel="noreferrer">Open link</a>
          )}
          <div className="row gap-8 rio-fab__actions">
            {['thinking', 'speaking'].includes(snap.state) && (
              <button className="btn btn--ghost btn--sm" onClick={() => rio.interrupt()}><Stop size={13} /> Stop</button>
            )}
            <button className="btn btn--quiet btn--sm" onClick={onOpen}>Open Rio</button>
          </div>
        </div>
      )}
      <div className="rio-fab__controls">
        <button
          className={`rio-fab__hands ${snap.handsFree ? 'is-on' : ''}`}
          onClick={() => (snap.handsFree ? rio.stopHandsFree() : rio.startHandsFree())}
          disabled={snap.paused}
          title={snap.handsFree ? 'Stop hands-free listening' : 'Listen for “Hey Rio”'}
        >
          {snap.handsFree ? <RioLive snap={snap} /> : 'Hey Rio · off'}
        </button>
        <Orb snap={snap} size={58} onClick={onOrb} />
      </div>
    </div>
  );
}
