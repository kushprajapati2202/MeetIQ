import React, { useEffect, useRef, useSyncExternalStore } from 'react';
import { getRio } from '../lib/rioVoice';

// What Rio is doing, in a word, for the live badge.
const LIVE_LABELS = {
  off: 'Off',
  wake: 'Ready · say “Hey Rio”',
  listening: 'Listening',
  thinking: 'Thinking',
  speaking: 'Speaking'
};

// A pulsing dot and label: the "is it live?" indicator.
export function RioLive({ snap, compact = false }) {
  const label = snap.paused ? 'Paused' : LIVE_LABELS[snap.state];
  return (
    <span className={`rio-live rio-live--${snap.paused ? 'off' : snap.state}`} role="status" aria-live="polite">
      <span className="rio-live__dot" />
      {!compact && <span>{label}</span>}
    </span>
  );
}

// Siri-style waveform. Follows the mic level while listening and Rio's words
// while speaking; drawn on a canvas every animation frame, outside React.
export function RioWave({ snap, height = 96 }) {
  const canvasRef = useRef(null);
  const stateRef = useRef(snap.state);
  stateRef.current = snap.paused ? 'off' : snap.state;

  useEffect(() => {
    const canvas = canvasRef.current;
    const ctx = canvas.getContext('2d');
    const rio = getRio();
    const reduced = window.matchMedia?.('(prefers-reduced-motion: reduce)').matches;
    let raf = 0;
    let amp = 0;
    let phase = 0;
    let colors = [];

    const readColors = () => {
      const css = getComputedStyle(canvas);
      colors = ['--accent', '--info', '--rio-pink'].map((v) => css.getPropertyValue(v).trim() || '#7c5cff');
    };
    readColors();
    const themeObserver = new MutationObserver(readColors);
    themeObserver.observe(document.documentElement, { attributes: true, attributeFilter: ['data-theme'] });

    const resize = () => {
      const dpr = window.devicePixelRatio || 1;
      canvas.width = canvas.clientWidth * dpr;
      canvas.height = canvas.clientHeight * dpr;
      ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    };
    resize();
    const sizeObserver = new ResizeObserver(resize);
    sizeObserver.observe(canvas);

    const target = (now) => {
      switch (stateRef.current) {
        case 'listening': return 0.12 + Math.min(1, rio.levelNow * 1.6) * 0.88;
        case 'speaking': {
          // Rio's own voice: follow its real loudness.
          const out = rio.outputLevel();
          if (out >= 0) return 0.14 + out * 0.86;
          // System voices can't be measured: a burst on every spoken word.
          const sinceWord = (now - rio.lastWordAt) / 1000;
          return 0.3 + 0.55 * Math.exp(-sinceWord * 5) + 0.12 * Math.abs(Math.sin(now / 170));
        }
        case 'thinking': return 0.18 + 0.08 * Math.sin(now / 260);
        case 'wake': return 0.05 + Math.min(1, rio.levelNow * 1.6) * 0.25;
        default: return 0.02;
      }
    };

    const draw = (now) => {
      const w = canvas.clientWidth;
      const h = canvas.clientHeight;
      const t = target(now);
      amp += (t - amp) * (t > amp ? 0.35 : 0.08); // fast attack, slow release
      const state = stateRef.current;
      phase += reduced ? 0 : state === 'thinking' ? 0.16 : 0.07 + amp * 0.12;

      ctx.clearRect(0, 0, w, h);
      ctx.globalCompositeOperation = 'lighter';
      const mid = h / 2;
      const curves = [
        { k: 1.6, speed: 1, color: colors[0], width: 2.4 },
        { k: 2.3, speed: -1.3, color: colors[1], width: 2 },
        { k: 3.1, speed: 0.8, color: colors[2], width: 1.6 }
      ];
      curves.forEach((c, i) => {
        const height = mid * 0.9 * amp * (1 - i * 0.18);
        ctx.beginPath();
        for (let x = 0; x <= w; x += 2) {
          const u = (x / w) * 4 - 2; // -2..2
          const attenuation = Math.pow(4 / (4 + u ** 4), 4); // tapers to the edges
          const y = mid + height * attenuation * Math.sin(c.k * u * Math.PI + phase * c.speed);
          if (x === 0) ctx.moveTo(x, y);
          else ctx.lineTo(x, y);
        }
        ctx.strokeStyle = c.color;
        ctx.lineWidth = c.width;
        ctx.shadowColor = c.color;
        ctx.shadowBlur = 12 * amp;
        ctx.globalAlpha = state === 'off' ? 0.35 : 0.9;
        ctx.stroke();
      });
      ctx.globalAlpha = 1;
      ctx.shadowBlur = 0;
      raf = requestAnimationFrame(draw);
    };
    raf = requestAnimationFrame(draw);
    return () => {
      cancelAnimationFrame(raf);
      sizeObserver.disconnect();
      themeObserver.disconnect();
    };
  }, []);

  return <canvas ref={canvasRef} className="rio-wave" style={{ height }} aria-hidden="true" />;
}

// A soft glow around the whole window while Rio listens, thinks or speaks,
// so you can tell it is live from any page.
export function RioGlow() {
  const rio = getRio();
  const snap = useSyncExternalStore((fn) => rio.subscribe(fn), rio.getSnapshot);
  const active = !snap.paused && ['listening', 'thinking', 'speaking'].includes(snap.state);
  return <div className={`rio-glow ${active ? `is-on rio-glow--${snap.state}` : ''}`} aria-hidden="true" />;
}
