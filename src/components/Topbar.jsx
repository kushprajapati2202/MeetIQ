import React from 'react';
import { Sun, Moon, ArrowLeft, Download } from './Icons';

export default function Topbar({
  title,
  subtitle,
  theme,
  onToggleTheme,
  onBack,
  onExport,
  isRecordingActive
}) {
  return (
    <header className="topbar">
      {onBack && (
        <button className="btn btn--quiet btn--sm" onClick={onBack}>
          <ArrowLeft size={15} />
          Back
        </button>
      )}

      <div className="grow">
        <div className="topbar__title">{title}</div>
        {subtitle && <div className="topbar__sub">{subtitle}</div>}
      </div>

      {isRecordingActive && (
        <span className="chip chip--danger">
          <span className="dot dot--pulse" />
          Recording
        </span>
      )}

      {onExport && (
        <button className="btn btn--ghost btn--sm" onClick={onExport}>
          <Download size={15} />
          Export
        </button>
      )}

      <button
        className="icon-btn"
        onClick={onToggleTheme}
        title={theme === 'dark' ? 'Switch to light theme' : 'Switch to dark theme'}
        aria-label="Toggle colour theme"
      >
        {theme === 'dark' ? <Sun size={17} /> : <Moon size={17} />}
      </button>
    </header>
  );
}
