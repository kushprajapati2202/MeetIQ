import React, { useState, useEffect, useRef } from 'react';
import Sidebar from './components/Sidebar';
import Topbar from './components/Topbar';
import SilentRecorder from './components/SilentRecorder';
import ImportRecording from './components/ImportRecording';
import MeetingList from './components/MeetingList';
import MeetingDetails from './components/MeetingDetails';
import TrashView from './components/TrashView';
import ExportModal from './components/ExportModal';
import Toast from './components/Toast';
import ComposeModal from './components/ComposeModal';
import GlossaryModal from './components/GlossaryModal';
import SearchView from './components/SearchView';
import ActionTracker from './components/ActionTracker';
import VoicesView from './components/VoicesView';
import FeatureBoard from './components/FeatureBoard';
import FeatureJourney from './components/FeatureJourney';
import AiSheet from './components/AiSheet';
import RioAssistant from './components/RioAssistant';
import RioFab from './components/RioFab';
import ConfirmDialog from './components/ConfirmDialog';
import SignIn from './components/SignIn';
import { RioGlow } from './components/RioVisuals';
import { getRio } from './lib/rioVoice';
import useJobs from './lib/useJobs';
import { Trash, Alert } from './components/Icons';
import { streamEvents, jsonFetch } from './lib/ai';
import { loadFeatures, features } from './lib/features';
import ViewTabs from './components/ViewTabs';

const API_BASE = '/api';

export default function App() {
  const [auth, setAuth] = useState('checking'); // checking, required, ok

  useEffect(() => {
    fetch(`${API_BASE}/auth/status`)
      .then((r) => r.json())
      .then(async (s) => {
        if (s.required && !s.authenticated) return setAuth('required');
        await loadFeatures(); // transcript-only installs hide the AI parts
        setAuth('ok');
      })
      .catch(() => setAuth('ok')); // backend down: let the app show its usual errors
    const onRequired = () => setAuth('required');
    window.addEventListener('smartmom:auth-required', onRequired);
    return () => window.removeEventListener('smartmom:auth-required', onRequired);
  }, []);

  if (auth === 'checking') return null;
  // Reload after signing in so everything (Rio's wake word too) starts with the cookie.
  if (auth === 'required') return <SignIn onSignedIn={() => window.location.reload()} />;
  return <Workspace />;
}

function Workspace() {
  const F = features(); // what this install offers: { mode, ai, voices, rio }
  // #rio opens Rio full screen (focus mode), e.g. as a bookmark or desktop shortcut.
  const [activeView, setActiveView] = useState(() => (F.rio && window.location.hash === '#rio' ? 'rio' : 'recorder')); // recorder, history, trash, details, rio, ...
  const [rioFocus, setRioFocus] = useState(() => F.rio && window.location.hash === '#rio');
  const [sidebarCollapsed, setSidebarCollapsed] = useState(() => {
    try {
      return localStorage.getItem('smartmom-sidebar') === 'collapsed';
    } catch (e) {
      return false;
    }
  });
  const [meetingCount, setMeetingCount] = useState(0);
  const [meetingsVersion, setMeetingsVersion] = useState(0); // bump to reload the meeting list
  const [selectedMeetingId, setSelectedMeetingId] = useState(null);
  const [currentMeeting, setCurrentMeeting] = useState(null);
  const [transcript, setTranscript] = useState([]);
  const [mom, setMom] = useState(null);
  const [recordingInfo, setRecordingInfo] = useState(null);
  const [playbackTime, setPlaybackTime] = useState(null);

  const [isExportModalOpen, setIsExportModalOpen] = useState(false);
  const [availableModels, setAvailableModels] = useState(['llama3.2:latest', 'llama3.2:1b']);
  const [selectedModel, setSelectedModel] = useState('llama3.2:latest');
  const [ollamaOnline, setOllamaOnline] = useState(null);
  const [audioSeek, setAudioSeek] = useState(null); // {time, key}
  const [templates, setTemplates] = useState([]);
  const [template, setTemplate] = useState('general');

  // AI features
  const [actionItems, setActionItems] = useState([]);
  const [notes, setNotes] = useState([]); // moments marked while recording
  const [insights, setInsights] = useState(null);
  const [isRegeneratingInsights, setIsRegeneratingInsights] = useState(false);
  const [cleanup, setCleanup] = useState(null); // {stage, step, total}
  const [composeKind, setComposeKind] = useState(null); // email, translate
  const [isGlossaryOpen, setIsGlossaryOpen] = useState(false);
  const [sidePanel, setSidePanel] = useState('minutes'); // minutes, actions, chat, screens
  const [openActionCount, setOpenActionCount] = useState(0);
  const [interruptedJob, setInterruptedJob] = useState(null);
  // Jobs outlive navigation; their results only apply to the meeting still open.
  const selectedIdRef = useRef(null);
  const activeViewRef = useRef(activeView);
  activeViewRef.current = activeView;

  // Reload a meeting after a long operation, unless the user has moved on.
  const refreshIfOpen = async (meetingId) => {
    if (selectedIdRef.current === meetingId && activeViewRef.current === 'details') {
      await loadMeetingDetails(meetingId);
    }
  };
  const [toast, setToast] = useState(null);
  const [deleteConfirmId, setDeleteConfirmId] = useState(null);
  const [bulkDeleteIds, setBulkDeleteIds] = useState(null);
  const [isRecordingActive, setIsRecordingActive] = useState(false);

  const [theme, setTheme] = useState(
    () => document.documentElement.getAttribute('data-theme') || 'dark'
  );

  // Events of background jobs this page follows (see useJobs).
  const handleJobEvent = (meetingId, kind, e) => {
    const isCurrent = selectedIdRef.current === meetingId;
    if (e.type === 'warning') showToast(e.detail, 'warning');
    if (kind === 'transcribe') {
      if (e.type === 'transcribed') refreshIfOpen(meetingId);
      if (e.type === 'next_job') watchJob(e.job_id, meetingId, e.kind);
      return;
    }
    if (e.type === 'mom') {
      if (isCurrent) setMom(e.mom);
    } else if (e.type === 'action_items') {
      if (isCurrent) setActionItems(e.items);
    } else if (e.type === 'insights') {
      if (isCurrent) setInsights(e.insights);
    } else if (e.type === 'renamed') {
      if (isCurrent) setCurrentMeeting((m) => (m ? { ...m, title: e.title } : m));
      showToast(`Named the meeting “${e.title}”.`, 'info');
    }
  };
  const { jobs, follow, isFollowing } = useJobs(handleJobEvent);
  const meetingJobs = (selectedMeetingId && jobs[selectedMeetingId]) || {};

  useEffect(() => {
    refreshMeetings();
    if (!F.ai) return;
    fetchOllamaModels();
    jsonFetch(`${API_BASE}/mom-templates`).then(setTemplates).catch(() => {});
  }, []);

  // Rio: pause while a meeting records (so it doesn't answer the meeting), and
  // let it switch pages.
  useEffect(() => {
    if (!F.rio) return;
    getRio().setPaused(isRecordingActive);
  }, [isRecordingActive]);

  useEffect(() => {
    if (!F.rio) return;
    getRio().onAction = (action) => {
      if (action.kind === 'navigate') {
        setRioFocus(false);
        safeSetActiveView(action.view);
      }
    };
  });

  // The desktop app shows Rio's state in the tray and brings the window up when it wakes.
  useEffect(() => {
    if (!F.rio || !window.smartmom?.rioState) return undefined;
    let last = null;
    return getRio().subscribe((snap) => {
      if (snap.state !== last) {
        last = snap.state;
        window.smartmom.rioState(snap.state);
      }
    });
  }, []);

  // Ctrl+Shift+Space talks to Rio from anywhere (the desktop app also registers it system-wide).
  useEffect(() => {
    if (!F.rio) return undefined;
    const onKey = (e) => {
      if (e.code === 'Space' && e.shiftKey && (e.ctrlKey || e.metaKey)) {
        e.preventDefault();
        getRio().pushToTalk();
      }
    };
    window.addEventListener('keydown', onKey);
    const offDesktop = window.smartmom?.onRioShortcut?.(() => getRio().pushToTalk());
    return () => {
      window.removeEventListener('keydown', onKey);
      if (typeof offDesktop === 'function') offDesktop();
    };
  }, []);

  useEffect(() => {
    if (!F.rio) return undefined;
    const onHash = () => {
      if (window.location.hash === '#rio') {
        setRioFocus(true);
        safeSetActiveView('rio');
      }
    };
    window.addEventListener('hashchange', onHash);
    return () => window.removeEventListener('hashchange', onHash);
  });

  useEffect(() => {
    const hash = rioFocus ? '#rio' : '';
    if (window.location.hash !== hash) {
      window.history.replaceState(null, '', `${window.location.pathname}${window.location.search}${hash}`);
    }
  }, [rioFocus]);

  const seekTo = (time) => setAudioSeek({ time, key: Date.now() });

  useEffect(() => {
    document.documentElement.setAttribute('data-theme', theme);
    try {
      localStorage.setItem('smartmom-theme', theme);
    } catch (e) {
      /* storage unavailable — the theme still applies for this session */
    }
  }, [theme]);

  const toggleTheme = () => setTheme((t) => (t === 'dark' ? 'light' : 'dark'));

  const toggleSidebar = () => setSidebarCollapsed((collapsed) => {
    try {
      localStorage.setItem('smartmom-sidebar', collapsed ? 'expanded' : 'collapsed');
    } catch (e) {
      /* storage unavailable — the choice still applies for this session */
    }
    return !collapsed;
  });

  const showToast = (message, type = 'info', action = null) => {
    setToast({ message, type, action });
    setTimeout(() => {
      setToast(prev => (prev && prev.message === message ? null : prev));
    }, action ? 8000 : 4500);
  };

  const safeSetActiveView = (newView) => {
    if (isRecordingActive) {
      showToast('Recording is active — navigation is locked until you stop it.', 'warning');
      return;
    }
    setActiveView(newView);
  };

  const fetchOllamaModels = async () => {
    try {
      const res = await fetch(`${API_BASE}/meetings/sample/mom/ollama-models`);
      if (res.ok) {
        const data = await res.json();
        setOllamaOnline(Boolean(data.ollama_online));
        if (data.available_allowed_models && data.available_allowed_models.length > 0) {
          setAvailableModels(data.available_allowed_models);
          setSelectedModel(data.default_model || data.available_allowed_models[0]);
        }
      }
    } catch (e) {
      console.warn("Using default model list.");
    }
  };

  // The meeting list loads its own pages; this refreshes it and the counts.
  const refreshMeetings = async () => {
    setMeetingsVersion((v) => v + 1);
    try {
      const res = await fetch(`${API_BASE}/meetings?limit=0`);
      if (res.ok) setMeetingCount(Number(res.headers.get('X-Total-Count') || 0));
    } catch (err) {
      console.error("Error counting meetings:", err);
    }
    refreshActionCount();
  };

  const refreshActionCount = async () => {
    if (!F.ai) return;
    try {
      const open = await jsonFetch(`${API_BASE}/action-items?status=open`);
      setOpenActionCount(open.length);
    } catch (err) {
      /* the badge is optional */
    }
  };

  // Follow a background job, then refresh what it changed.
  const watchJob = (jobId, meetingId, kind) =>
    follow(jobId, meetingId, kind)
      .then(async () => {
        await refreshIfOpen(meetingId);
        refreshMeetings();
        if (kind === 'mom') showToast('Minutes written.', 'success');
        else showToast('Transcript ready.', 'success');
      })
      .catch((err) => {
        showToast(`${kind === 'mom' ? 'Minutes' : 'Transcription'} failed: ${err.message}`, 'error');
      });

  // Transcribe on the server; with minutes, the server writes them right after.
  const startTranscription = async (meetingId, { minutes = false } = {}) => {
    if (!meetingId) return;
    try {
      const { job_id: jobId } = await jsonFetch(`${API_BASE}/meetings/${meetingId}/transcript/generate`, {
        method: 'POST',
        body: JSON.stringify({ minutes: minutes && F.ai, model_name: selectedModel, template })
      });
      setInterruptedJob(null);
      showToast('Transcribing on the server. You can leave this page; it keeps going.', 'info');
      watchJob(jobId, meetingId, 'transcribe');
    } catch (err) {
      showToast('Transcription error: ' + err.message, 'error');
    }
  };

  const startMinutes = async (meetingId) => {
    try {
      const { job_id: jobId } = await jsonFetch(`${API_BASE}/meetings/${meetingId}/mom/analyze/job`, {
        method: 'POST',
        body: JSON.stringify({ model_name: selectedModel, template })
      });
      setInterruptedJob(null);
      watchJob(jobId, meetingId, 'mom');
    } catch (err) {
      showToast('Minutes generation error: ' + err.message, 'error');
    }
  };

  const loadMeetingDetails = async (meetingId) => {
    if (isRecordingActive) {
      showToast('Navigation is locked while recording. Stop the recording first.', 'warning');
      return;
    }

    if (meetingId !== selectedIdRef.current) {
      setActionItems([]);
      setInsights(null);
      setNotes([]);
      setInterruptedJob(null);
    }
    setSelectedMeetingId(meetingId);
    selectedIdRef.current = meetingId;
    setPlaybackTime(null);
    setAudioSeek(null);

    try {
      const mRes = await fetch(`${API_BASE}/meetings/${meetingId}`);
      if (!mRes.ok) throw new Error(mRes.status === 404 ? 'it was deleted' : `error ${mRes.status}`);
      setCurrentMeeting(await mRes.json());

      const [segments, momData, items, ins, marked, recData, meetingJobList] = await Promise.all([
        jsonFetch(`${API_BASE}/meetings/${meetingId}/transcript`).catch(() => []),
        jsonFetch(`${API_BASE}/meetings/${meetingId}/mom`).catch(() => null),
        jsonFetch(`${API_BASE}/meetings/${meetingId}/action-items`).catch(() => []),
        jsonFetch(`${API_BASE}/meetings/${meetingId}/insights`).catch(() => null),
        jsonFetch(`${API_BASE}/meetings/${meetingId}/notes`).catch(() => []),
        jsonFetch(`${API_BASE}/meetings/${meetingId}/recording`).catch(() => null),
        jsonFetch(`${API_BASE}/meetings/${meetingId}/jobs`).catch(() => [])
      ]);
      setTranscript(segments);
      setMom(momData);
      if (momData?.template) setTemplate(momData.template);
      setActionItems(items);
      setInsights(ins);
      setNotes(marked);
      setRecordingInfo(recData);

      // Re-attach to work still running on the server (e.g. after a reload),
      // and say so when the last run was cut short by a server restart.
      meetingJobList.forEach((job) => {
        if (job.running && !isFollowing(job.id)) watchJob(job.id, meetingId, job.kind);
      });
      const cut = meetingJobList.find((job) => !job.running && job.status === 'error'
        && (job.error || '').startsWith('Interrupted'));
      setInterruptedJob(cut || null);

      setActiveView('details');
    } catch (err) {
      console.error("Error loading meeting details:", err);
      showToast("Could not load meeting: " + err.message, 'error');
    }
  };

  const handleRecordingFinished = async (meetingId, { autoMinutes: wantMinutes = false, hasTranscript = false, retranscribe = false } = {}) => {
    const autoMinutes = wantMinutes && F.ai;
    setIsRecordingActive(false);
    refreshMeetings();
    await loadMeetingDetails(meetingId);
    // The live transcript missed stretches of the recording: redo it in one full pass.
    if (retranscribe && hasTranscript) return startTranscription(meetingId, { minutes: autoMinutes });
    if (!autoMinutes) return;
    // Without a live transcript (live mode was off or failed), transcribe first.
    if (hasTranscript) startMinutes(meetingId);
    else startTranscription(meetingId, { minutes: true });
  };

  const handleImportFinished = async (meetingId, autoTranscribe) => {
    refreshMeetings();
    await loadMeetingDetails(meetingId);
    if (autoTranscribe) startTranscription(meetingId, { minutes: true });
  };

  const handleGenerateTranscriptAndMom = () => startTranscription(selectedMeetingId, { minutes: true });

  const handleRegenerateMomOnly = () => {
    if (!selectedMeetingId) return;
    setSidePanel('minutes');
    if (!transcript || transcript.length === 0) {
      showToast("No transcript yet — generating one first…", "info");
      startTranscription(selectedMeetingId, { minutes: true });
      return;
    }
    startMinutes(selectedMeetingId);
  };

  const handleRenameMeeting = async (title) => {
    try {
      const updated = await jsonFetch(`${API_BASE}/meetings/${selectedMeetingId}`, {
        method: 'PATCH',
        body: JSON.stringify({ title })
      });
      setCurrentMeeting(updated);
      refreshMeetings();
      showToast('Meeting renamed.', 'success');
    } catch (err) {
      showToast('Rename failed: ' + err.message, 'error');
    }
  };

  const handleRegenerateInsights = async () => {
    const meetingId = selectedMeetingId;
    setIsRegeneratingInsights(true);
    try {
      const ins = await jsonFetch(`${API_BASE}/meetings/${meetingId}/insights`, {
        method: 'POST',
        body: JSON.stringify({ model_name: selectedModel })
      });
      if (selectedIdRef.current === meetingId) setInsights(ins);
    } catch (err) {
      showToast('Chapters/tags failed: ' + err.message, 'error');
    } finally {
      setIsRegeneratingInsights(false);
    }
  };

  const handleCleanup = async () => {
    const meetingId = selectedMeetingId;
    setCleanup({ stage: 'Starting clean-up…', step: 0, total: 0 });
    try {
      let result = null;
      await streamEvents(`${API_BASE}/meetings/${meetingId}/transcript/cleanup`, { model_name: selectedModel }, (e) => {
        if (e.type === 'progress') setCleanup({ stage: e.stage, step: e.step, total: e.total });
        if (e.type === 'done') result = e;
      });
      await refreshIfOpen(meetingId);
      if (result) {
        showToast(
          result.changed
            ? `Corrected ${result.changed} of ${result.total_lines} lines. Use ↶ to undo.`
            : 'No corrections needed.',
          'success'
        );
      }
    } catch (err) {
      showToast('Clean-up failed: ' + err.message, 'error');
    } finally {
      setCleanup(null);
    }
  };

  const handleRevertCleanup = async () => {
    try {
      const { reverted } = await jsonFetch(`${API_BASE}/meetings/${selectedMeetingId}/transcript/cleanup/revert`, { method: 'POST' });
      await loadMeetingDetails(selectedMeetingId);
      showToast(`Restored the original text of ${reverted} lines.`, 'success');
    } catch (err) {
      showToast('Revert failed: ' + err.message, 'error');
    }
  };

  const openMeetingAt = async (meetingId, time) => {
    await loadMeetingDetails(meetingId);
    if (time != null) {
      setSidePanel('minutes');
      seekTo(time);
    }
  };

  const handleSaveMarkdown = async (newMarkdownText) => {
    if (!selectedMeetingId) return;
    try {
      await jsonFetch(`${API_BASE}/meetings/${selectedMeetingId}/mom`, {
        method: 'PUT',
        body: JSON.stringify({ markdown_content: newMarkdownText })
      });
      await loadMeetingDetails(selectedMeetingId);
      refreshActionCount();
      showToast("Markdown saved. The previous version is in the history.", "success");
    } catch (err) {
      console.error("Error saving markdown:", err);
      showToast("Could not save markdown: " + err.message, "error");
    }
  };

  const handleApproveMom = async () => {
    if (!selectedMeetingId) return;
    try {
      await jsonFetch(`${API_BASE}/meetings/${selectedMeetingId}/mom/approve`, { method: 'PUT' });
      await loadMeetingDetails(selectedMeetingId);
      refreshMeetings();
      showToast("Minutes approved and marked complete.", "success");
    } catch (err) {
      console.error(err);
      showToast("Approval error: " + err.message, "error");
    }
  };

  const restoreMeetings = async (ids) => {
    try {
      await Promise.all(ids.map((id) => jsonFetch(`${API_BASE}/meetings/${id}/restore`, { method: 'POST' })));
      refreshMeetings();
      showToast(ids.length === 1 ? 'Meeting restored.' : `Restored ${ids.length} meetings.`, 'success');
    } catch (err) {
      showToast('Restore failed: ' + err.message, 'error');
    }
  };

  const executeDeleteMeeting = async () => {
    if (!deleteConfirmId) return;
    const targetId = deleteConfirmId;
    setDeleteConfirmId(null);

    try {
      await jsonFetch(`${API_BASE}/meetings/${targetId}`, { method: 'DELETE' });
      refreshMeetings();
      showToast('Meeting moved to the trash.', 'success', { label: 'Undo', onClick: () => restoreMeetings([targetId]) });
      safeSetActiveView('history');
    } catch (err) {
      console.error("Error deleting meeting:", err);
      showToast("Delete error: " + err.message, "error");
    }
  };

  const executeBulkDelete = async () => {
    if (!bulkDeleteIds || bulkDeleteIds.length === 0) return;
    const idsToDelete = [...bulkDeleteIds];
    setBulkDeleteIds(null);

    try {
      const data = await jsonFetch(`${API_BASE}/meetings/bulk-delete`, {
        method: 'POST',
        body: JSON.stringify({ meeting_ids: idsToDelete })
      });
      refreshMeetings();
      showToast(`Moved ${data.deleted_count} meetings to the trash.`, 'success',
        { label: 'Undo', onClick: () => restoreMeetings(idsToDelete) });
    } catch (err) {
      console.error("Error during bulk delete:", err);
      showToast("Bulk delete error: " + err.message, "error");
    }
  };

  const topbarProps = {
    recorder: { title: 'Record a meeting', subtitle: 'Capture the call and your microphone, each on its own channel' },
    import: { title: 'Import a recording', subtitle: 'Convert MP4 or other media to MP3, then transcribe it' },
    history: { title: 'Meetings', subtitle: `${meetingCount} archived session${meetingCount === 1 ? '' : 's'}` },
    trash: { title: 'Trash', subtitle: 'Deleted meetings, restorable for 30 days', onBack: () => safeSetActiveView('history') },
    search: { title: 'Search & ask', subtitle: 'Semantic search and Q&A across every transcript' },
    actions: { title: 'Action items', subtitle: `${openActionCount} open across all meetings` },
    voices: { title: 'Voices', subtitle: 'Who is speaking, recognised by voice' },
    features: { title: 'AI work', subtitle: 'Assistant, APIs, integrations, and every other use of AI' },
    journey: { title: 'Feature journey', subtitle: 'How each feature was built, ticket by ticket, from Jira or any tracker' },
    sheet: { title: 'AI sheet', subtitle: 'Every epic and linked case, with the Jira write-up in the row' },
    rio: { title: 'Rio', subtitle: 'Your voice assistant · say “Hey Rio” or press Space' },
    details: {
      title: currentMeeting?.title || 'Meeting',
      subtitle: currentMeeting?.meeting_date,
      onBack: () => safeSetActiveView('history'),
      onExport: () => setIsExportModalOpen(true)
    }
  }[activeView] || {};

  if (activeView === 'rio' && rioFocus) {
    return (
      <div className="rio-focus-shell">
        <RioAssistant availableModels={availableModels} showToast={showToast} focusMode onToggleFocus={() => setRioFocus(false)} />
        <RioGlow />
        <Toast toast={toast} onClose={() => setToast(null)} />
      </div>
    );
  }

  return (
    <div className={`shell ${sidebarCollapsed ? 'shell--collapsed' : ''}`}>
      <Sidebar
        collapsed={sidebarCollapsed}
        onToggleCollapsed={toggleSidebar}
        activeView={activeView}
        setActiveView={safeSetActiveView}
        meetingCount={meetingCount}
        selectedModel={selectedModel}
        setSelectedModel={setSelectedModel}
        availableModels={availableModels}
        isRecordingActive={isRecordingActive}
        showToast={showToast}
        features={F}
        openActionCount={openActionCount}
        ollamaOnline={ollamaOnline}
      />

      <div className="workspace">
        <Topbar
          {...topbarProps}
          theme={theme}
          onToggleTheme={toggleTheme}
          isRecordingActive={isRecordingActive}
        />

        <main className={`canvas ${activeView === 'sheet' ? 'canvas--sheet' : ''} ${['details', 'rio', 'sheet', 'journey'].includes(activeView) ? '' : 'canvas--narrow'}`}>
          {!isRecordingActive && <ViewTabs activeView={activeView} onSelect={safeSetActiveView} features={F} />}

          {activeView === 'recorder' && (
            <SilentRecorder
              currentMeeting={null}
              onRecordingFinished={handleRecordingFinished}
              showToast={showToast}
              onRecordingStateChange={setIsRecordingActive}
            />
          )}

          {activeView === 'import' && (
            <ImportRecording
              onImportFinished={handleImportFinished}
              onOpenMeeting={loadMeetingDetails}
              showToast={showToast}
            />
          )}

          {activeView === 'history' && (
            <MeetingList
              refreshKey={meetingsVersion}
              onSelectMeeting={loadMeetingDetails}
              onNewRecording={() => safeSetActiveView('recorder')}
              onImportFile={() => safeSetActiveView('import')}
              onDeleteMeeting={setDeleteConfirmId}
              onBulkDeleteMeetings={setBulkDeleteIds}
              onOpenTrash={() => safeSetActiveView('trash')}
            />
          )}

          {activeView === 'trash' && (
            <TrashView onBack={() => safeSetActiveView('history')} onChanged={refreshMeetings} showToast={showToast} />
          )}

          {activeView === 'search' && (
            <SearchView model={selectedModel} onOpenMeeting={openMeetingAt} showToast={showToast} />
          )}

          {activeView === 'actions' && (
            <ActionTracker
              onOpenMeeting={(id, t) => {
                refreshActionCount();
                openMeetingAt(id, t);
              }}
              showToast={showToast}
            />
          )}

          {activeView === 'voices' && (
            <VoicesView onOpenMeeting={(id) => openMeetingAt(id)} showToast={showToast} />
          )}

          {activeView === 'features' && (
            <FeatureBoard showToast={showToast} />
          )}

          {activeView === 'journey' && (
            <FeatureJourney showToast={showToast} model={selectedModel} storyAllowed={F.ai} />
          )}

          {activeView === 'sheet' && (
            <AiSheet showToast={showToast} />
          )}

          {activeView === 'rio' && (
            <RioAssistant availableModels={availableModels} showToast={showToast} focusMode={false} onToggleFocus={() => setRioFocus(true)} />
          )}

          {activeView === 'details' && currentMeeting && (
            <MeetingDetails
              meeting={currentMeeting}
              recordingInfo={recordingInfo}
              transcript={transcript}
              mom={mom}
              setMom={setMom}
              actionItems={actionItems}
              setActionItems={setActionItems}
              insights={insights}
              notes={notes}
              playbackTime={playbackTime}
              setPlaybackTime={setPlaybackTime}
              audioSeek={audioSeek}
              seekTo={seekTo}
              sidePanel={sidePanel}
              setSidePanel={setSidePanel}
              momJob={meetingJobs.mom}
              transcribeJob={meetingJobs.transcribe}
              interruptedJob={interruptedJob}
              templates={templates}
              template={template}
              setTemplate={setTemplate}
              selectedModel={selectedModel}
              features={F}
              onGenerateTranscript={handleGenerateTranscriptAndMom}
              onRegenerateMom={handleRegenerateMomOnly}
              onRename={handleRenameMeeting}
              onRegenerateInsights={handleRegenerateInsights}
              isRegeneratingInsights={isRegeneratingInsights}
              onCleanup={handleCleanup}
              onRevertCleanup={handleRevertCleanup}
              cleanup={cleanup}
              onOpenGlossary={() => setIsGlossaryOpen(true)}
              onApprove={handleApproveMom}
              onSaveMarkdown={handleSaveMarkdown}
              onExport={() => setIsExportModalOpen(true)}
              onCompose={setComposeKind}
              onMeetingUpdated={(updated) => {
                setCurrentMeeting(updated);
                refreshMeetings();
              }}
              onOpenMeeting={openMeetingAt}
              onActionCountChanged={refreshActionCount}
              showToast={showToast}
            />
          )}
        </main>
      </div>

      {deleteConfirmId && (
        <ConfirmDialog
          icon={<Trash size={21} />}
          title="Delete this meeting?"
          confirmLabel="Move to trash"
          onCancel={() => setDeleteConfirmId(null)}
          onConfirm={executeDeleteMeeting}
        >
          The meeting moves to the trash. You can restore it for 30 days; after that its recording,
          transcript and minutes are removed from <span className="mono">archive_meetings</span> for good.
        </ConfirmDialog>
      )}

      {bulkDeleteIds && (
        <ConfirmDialog
          icon={<Alert size={21} />}
          title={`Delete ${bulkDeleteIds.length} meetings?`}
          confirmLabel={`Move ${bulkDeleteIds.length} to trash`}
          onCancel={() => setBulkDeleteIds(null)}
          onConfirm={executeBulkDelete}
        >
          The selected meetings move to the trash. You can restore them for 30 days; after that they are
          removed from <span className="mono">archive_meetings</span> for good.
        </ConfirmDialog>
      )}

      <ExportModal
        isOpen={isExportModalOpen}
        onClose={() => setIsExportModalOpen(false)}
        meetingId={selectedMeetingId}
        meetingTitle={currentMeeting?.title || ''}
      />

      {composeKind && (
        <ComposeModal
          kind={composeKind}
          onClose={() => setComposeKind(null)}
          meetingId={selectedMeetingId}
          meetingTitle={currentMeeting?.title || ''}
          models={availableModels}
          defaultModel={selectedModel}
          showToast={showToast}
        />
      )}

      {isGlossaryOpen && <GlossaryModal onClose={() => setIsGlossaryOpen(false)} showToast={showToast} />}

      {F.rio && activeView !== 'rio' && <RioFab onOpen={() => safeSetActiveView('rio')} />}
      {F.rio && <RioGlow />}

      <Toast toast={toast} onClose={() => setToast(null)} />
    </div>
  );
}
