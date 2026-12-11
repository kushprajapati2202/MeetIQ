import React from 'react';
import { Waveform, Mic, History, Cpu, Lock, Upload, Search, ListChecks, Headphones, Sparkles, ChevronLeft, ChevronRight, Layers, Table, Trash, Calendar } from './Icons';

export default function Sidebar({
  activeView,
  setActiveView,
  meetingCount,
  selectedModel,
  setSelectedModel,
  availableModels,
  isRecordingActive,
  showToast,
  openActionCount,
  ollamaOnline,
  features = { ai: true, voices: true, rio: true },
  collapsed,
  onToggleCollapsed
}) {
  const go = (target) => {
    if (isRecordingActive) {
      if (showToast) showToast('Navigation is locked while recording. Stop the recording first.', 'warning');
      return;
    }
    setActiveView(target);
  };

  const isHistory = activeView === 'history' || activeView === 'details';

  return (
    <aside className="sidebar">
      <button className="brand" onClick={() => go('recorder')} title="SmartMOM">
        <span className="brand__mark">
          <Waveform size={18} />
        </span>
        <span className="brand__text">
          <span className="brand__name">SmartMOM</span>
          <span className="brand__tag">Meeting Intelligence</span>
        </span>
      </button>

      <div className="nav-label">Workspace</div>

      <button
        className={`nav-link ${activeView === 'recorder' ? 'is-active' : ''}`}
        onClick={() => go('recorder')}
        title="Record"
      >
        <Mic size={17} />
        <span className="brand__text">Record</span>
      </button>

      <button
        className={`nav-link ${activeView === 'import' ? 'is-active' : ''}`}
        onClick={() => go('import')}
        title="Import file"
      >
        <Upload size={17} />
        <span className="brand__text">Import file</span>
      </button>

      <button
        className={`nav-link ${isHistory ? 'is-active' : ''}`}
        onClick={() => go('history')}
        title="Meetings"
      >
        <History size={17} />
        <span className="brand__text">Meetings</span>
        {meetingCount > 0 && <span className="nav-link__count">{meetingCount}</span>}
      </button>

      <button
        className={`nav-link ${activeView === 'trash' ? 'is-active' : ''}`}
        onClick={() => go('trash')}
        title="Trash"
      >
        <Trash size={17} />
        <span className="brand__text">Trash</span>
      </button>

      {features.ai && (<>
      <div className="nav-label">Intelligence</div>

      {features.rio && (
      <button
        className={`nav-link ${activeView === 'rio' ? 'is-active' : ''}`}
        onClick={() => go('rio')}
        title="Rio assistant"
      >
        <Sparkles size={17} />
        <span className="brand__text">Rio assistant</span>
      </button>
      )}

      <button
        className={`nav-link ${activeView === 'search' ? 'is-active' : ''}`}
        onClick={() => go('search')}
        title="Search & ask"
      >
        <Search size={17} />
        <span className="brand__text">Search &amp; ask</span>
      </button>

      <button
        className={`nav-link ${activeView === 'actions' ? 'is-active' : ''}`}
        onClick={() => go('actions')}
        title="Action items"
      >
        <ListChecks size={17} />
        <span className="brand__text">Action items</span>
        {openActionCount > 0 && <span className="nav-link__count">{openActionCount}</span>}
      </button>

      <button
        className={`nav-link ${activeView === 'journey' ? 'is-active' : ''}`}
        onClick={() => go('journey')}
        title="Feature journey"
      >
        <Calendar size={17} />
        <span className="brand__text">Feature journey</span>
      </button>

      <button
        className={`nav-link ${activeView === 'features' ? 'is-active' : ''}`}
        onClick={() => go('features')}
        title="AI work"
      >
        <Layers size={17} />
        <span className="brand__text">AI work</span>
      </button>

      <button
        className={`nav-link ${activeView === 'sheet' ? 'is-active' : ''}`}
        onClick={() => go('sheet')}
        title="AI sheet"
      >
        <Table size={17} />
        <span className="brand__text">AI sheet</span>
      </button>
      </>)}

      {features.voices && (
      <button
        className={`nav-link ${activeView === 'voices' ? 'is-active' : ''}`}
        onClick={() => go('voices')}
        title="Voices"
      >
        <Headphones size={17} />
        <span className="brand__text">Voices</span>
      </button>
      )}

      <div className="sidebar__foot">
        <button
          className="nav-link sidebar__toggle"
          onClick={onToggleCollapsed}
          title={collapsed ? 'Expand sidebar' : 'Collapse sidebar'}
          aria-label={collapsed ? 'Expand sidebar' : 'Collapse sidebar'}
          aria-expanded={!collapsed}
        >
          {collapsed ? <ChevronRight size={17} /> : <ChevronLeft size={17} />}
          <span className="brand__text">Collapse</span>
        </button>
        {isRecordingActive ? (
          <div className="rec-pill" title="Recording in progress — navigation locked">
            <Lock size={15} />
            <span>Recording · locked</span>
          </div>
        ) : !features.ai ? (
          <div className="model-pod">
            <div className="model-pod__head">
              <Cpu size={13} />
              Transcript-only edition
            </div>
          </div>
        ) : (
          <div className="model-pod">
            <div className="model-pod__head">
              <Cpu size={13} />
              Ollama model
              {ollamaOnline === false && <span className="chip chip--danger" style={{ marginLeft: 'auto' }}>offline</span>}
            </div>
            <select
              value={selectedModel}
              onChange={(e) => setSelectedModel(e.target.value)}
              aria-label="Ollama model"
            >
              {availableModels.map((m) => (
                <option key={m} value={m}>
                  {m}
                </option>
              ))}
            </select>
          </div>
        )}
      </div>
    </aside>
  );
}
