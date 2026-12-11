import React, { useRef } from 'react';
import { Waveform, Mic, History, Cpu, Lock, Search, ListChecks, Sparkles, ChevronLeft, ChevronRight, Layers } from './Icons';
import { groupOf, groupViews } from './ViewTabs';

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

  // Each grouped entry reopens the tab last used in it.
  const current = groupOf(activeView);
  const lastTab = useRef({});
  if (current && activeView !== 'details') lastTab.current[current] = activeView;
  const goGroup = (group) => {
    const views = groupViews(group, features).map(([v]) => v);
    const remembered = lastTab.current[group];
    go(views.includes(remembered) ? remembered : views[0]);
  };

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
        className={`nav-link ${current === 'new' ? 'is-active' : ''}`}
        onClick={() => goGroup('new')}
        title="New meeting: record or import a file"
      >
        <Mic size={17} />
        <span className="brand__text">New meeting</span>
      </button>

      <button
        className={`nav-link ${current === 'meetings' ? 'is-active' : ''}`}
        onClick={() => goGroup('meetings')}
        title={features.voices ? 'Meetings, voices and trash' : 'Meetings and trash'}
      >
        <History size={17} />
        <span className="brand__text">Meetings</span>
        {meetingCount > 0 && <span className="nav-link__count">{meetingCount}</span>}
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
        className={`nav-link ${current === 'tracker' ? 'is-active' : ''}`}
        onClick={() => goGroup('tracker')}
        title="Tracker: feature journey, AI work and AI sheet"
      >
        <Layers size={17} />
        <span className="brand__text">Tracker</span>
      </button>
      </>)}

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
