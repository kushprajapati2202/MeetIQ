import React, { useState, useRef, useEffect } from 'react';
import {
  Mic, Headphones, Monitor, Play, Pause, Stop, Info, CheckCircle, Lock, Alert, Bell, Image, Refresh
} from './Icons';
import PeopleInput from './PeopleInput';
import { MarksPanel, LiveTranscriptPanel, LiveSummaryPanel, stamp } from './RecorderPanels';
import { ScreenFrameCapture, loadPrefs, savePrefs, defaultTitle } from '../lib/recorder';
import { features } from '../lib/features';

// Set by the Electron preload. In the desktop shell the main process answers
// getDisplayMedia() directly, so there is no picker dialog to explain.
const DESKTOP = typeof window !== 'undefined' && window.smartmom && window.smartmom.isDesktop;
const DESKTOP_SYSTEM_AUDIO = Boolean(DESKTOP && window.smartmom.hasSystemAudio);

// Live transcript: the recording is sent to the backend in pieces this often and
// transcribed as it arrives, so lines show up roughly a minute behind speech.
const LIVE_UPLOAD_MS = 30000;
const LIVE_POLL_MS = 8000;
// Lets the server tell a paused recording from a crashed browser.
const HEARTBEAT_MS = 30000;
const METER_MS = 125;
// A connected source that stays this quiet while recording gets a warning.
const SILENCE_WARN_SECONDS = 30;
const SOUND_LEVEL = 3; // meter percent that counts as sound

export default function SilentRecorder({ currentMeeting, onRecordingFinished, showToast, onRecordingStateChange }) {
  const prefs = loadPrefs();
  const [recordingState, setRecordingState] = useState('idle'); // idle, recording, paused, finished
  const [captureSource, setCaptureSource] = useState(prefs.captureSource || 'both'); // 'both', 'system', 'mic'
  const [seconds, setSeconds] = useState(0);
  const [recordingBlob, setRecordingBlob] = useState(null);
  const [previewUrl, setPreviewUrl] = useState(null);
  const [isProcessing, setIsProcessing] = useState(false);
  const [uploadProgress, setUploadProgress] = useState('');

  // Meeting details, asked before starting.
  const [title, setTitle] = useState('');
  const [hostName, setHostName] = useState(prefs.hostName || '');
  const [participants, setParticipants] = useState('');
  const [autoMinutes, setAutoMinutes] = useState(prefs.autoMinutes ?? true);
  // Off by default: holding the screen can stop Teams / Meet / Zoom from
  // sharing it. (A new pref name, so earlier "on" choices don't carry over.)
  const [captureSlidesPref, setCaptureSlides] = useState(prefs.captureScreenFrames ?? false);
  const captureSlides = captureSlidesPref && features().ai; // frames are only read by the AI
  const [micDevices, setMicDevices] = useState([]);
  const [micId, setMicId] = useState(prefs.micId || '');

  // OBS-Style Dual Audio Level Meters
  const [micLevel, setMicLevel] = useState(0);
  const [systemLevel, setSystemLevel] = useState(0);
  const [capturedBothSides, setCapturedBothSides] = useState(false);

  // Problems noticed while recording.
  const [systemLost, setSystemLost] = useState(false);
  const [silentSources, setSilentSources] = useState([]); // 'mic' | 'system'

  // Recording health: proof that audio reaches the recorder, the server and the
  // transcript, not just the meters. Refreshed once a second.
  const [health, setHealth] = useState(null);
  const lastDataAtRef = useRef(0);
  const recordedBytesRef = useRef(0);
  const transcribedUntilRef = useRef(0);

  // Marked moments and captured screen frames.
  const [marks, setMarks] = useState([]);
  const [markText, setMarkText] = useState('');
  const [frameCount, setFrameCount] = useState(0);

  const mediaRecorderRef = useRef(null);
  const audioChunksRef = useRef([]);
  const timerRef = useRef(null);
  // onstop/autoSaveToHistory close over the render that started the recording,
  // where `seconds` is still 0. The ref carries the live value to the upload.
  const secondsRef = useRef(0);
  const animFrameRef = useRef(null);
  const audioCtxRef = useRef(null);
  const activeStreamsRef = useRef([]);
  const channelLayoutRef = useRef('');
  // The stereo mix: microphone on the left channel, call audio on the right.
  const mergerRef = useRef(null);
  const systemInputRef = useRef(null);
  const micAnalyserRef = useRef(null);
  const systemAnalyserRef = useRef(null);
  const lastSoundRef = useRef({ mic: 0, system: 0 });
  const silenceTimerRef = useRef(null);
  const frameCaptureRef = useRef(null);
  const recordingStateRef = useRef('idle');

  // Live transcript state. sentChunks/sentBytes track how much of the recording
  // the backend already has; uploads are chained so they arrive in order.
  const [liveSegments, setLiveSegments] = useState([]);
  const [liveBusy, setLiveBusy] = useState(false);
  const [liveWarning, setLiveWarning] = useState('');
  const [liveEnabled, setLiveEnabled] = useState(false);
  const [liveSummary, setLiveSummary] = useState('');
  const [liveSummaryBusy, setLiveSummaryBusy] = useState(false);
  const meetingIdRef = useRef(null);
  const mimeTypeRef = useRef('audio/webm');
  const sentChunksRef = useRef(0);
  const sentBytesRef = useRef(0);
  const uploadChainRef = useRef(Promise.resolve());
  const liveOkRef = useRef(false);
  const lastIndexRef = useRef(0);
  const liveTimersRef = useRef([]);
  const liveReaderRef = useRef(null);

  const isLocked = recordingState === 'recording' || recordingState === 'paused';
  const isLive = recordingState === 'recording';
  const isDone = recordingState === 'finished';

  const stopLiveTimers = () => {
    liveTimersRef.current.forEach(clearInterval);
    liveTimersRef.current = [];
  };

  useEffect(() => {
    if (liveReaderRef.current) {
      liveReaderRef.current.scrollTop = liveReaderRef.current.scrollHeight;
    }
  }, [liveSegments.length]);

  useEffect(() => {
    return () => {
      stopLiveTimers();
      if (timerRef.current) clearInterval(timerRef.current);
      if (silenceTimerRef.current) clearInterval(silenceTimerRef.current);
      if (animFrameRef.current) clearInterval(animFrameRef.current);
      if (frameCaptureRef.current) frameCaptureRef.current.stop();
      if (audioCtxRef.current) audioCtxRef.current.close().catch(() => {});
      activeStreamsRef.current.forEach(stream => {
        if (stream && stream.getTracks) stream.getTracks().forEach(t => t.stop());
      });
    };
  }, []);

  // Closing or reloading the tab mid-recording would lose whatever the server
  // doesn't have yet; the browser asks for confirmation first.
  useEffect(() => {
    if (!isLocked && !isProcessing) return undefined;
    const warn = (e) => {
      e.preventDefault();
      e.returnValue = '';
    };
    window.addEventListener('beforeunload', warn);
    return () => window.removeEventListener('beforeunload', warn);
  }, [isLocked, isProcessing]);

  // Microphone list. Names only appear once microphone permission is granted.
  const refreshMics = async () => {
    try {
      const devices = await navigator.mediaDevices.enumerateDevices();
      setMicDevices(devices.filter((d) => d.kind === 'audioinput' && d.deviceId !== 'communications'));
    } catch (e) {
      setMicDevices([]);
    }
  };

  useEffect(() => {
    refreshMics();
    navigator.mediaDevices?.addEventListener?.('devicechange', refreshMics);
    return () => navigator.mediaDevices?.removeEventListener?.('devicechange', refreshMics);
  }, []);

  // "M" marks the current moment (when not typing in a field).
  useEffect(() => {
    if (!isLocked) return undefined;
    const onKey = (e) => {
      const tag = (e.target.tagName || '').toLowerCase();
      if (tag === 'input' || tag === 'textarea' || e.metaKey || e.ctrlKey || e.altKey) return;
      if (e.key === 'm' || e.key === 'M') {
        e.preventDefault();
        addMark('');
      }
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [isLocked]);

  const updateRecordingLockState = (newState) => {
    setRecordingState(newState);
    recordingStateRef.current = newState;
    const isActive = newState === 'recording' || newState === 'paused';
    if (onRecordingStateChange) {
      onRecordingStateChange(isActive);
    }
  };

  const formatTimer = (totalSecs) => {
    const hrs = Math.floor(totalSecs / 3600);
    const mins = Math.floor((totalSecs % 3600) / 60);
    const secs = Math.floor(totalSecs % 60);
    if (hrs > 0) {
      return `${hrs.toString().padStart(2, '0')}:${mins.toString().padStart(2, '0')}:${secs.toString().padStart(2, '0')}`;
    }
    return `${mins.toString().padStart(2, '0')}:${secs.toString().padStart(2, '0')}`;
  };

  const createMeeting = async () => {
    const createRes = await fetch('/api/meetings', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        title: title.trim() || defaultTitle(),
        meeting_date: new Date().toISOString().split('T')[0],
        description: 'Archived recording',
        host_name: hostName.trim(),
        participants: participants.trim().replace(/,$/, '')
      })
    });
    if (!createRes.ok) throw new Error(await describeFailure(createRes, 'Could not create meeting entry'));
    const createdData = await createRes.json();
    return createdData.id;
  };

  // Sends everything recorded since the last upload. A failed upload is retried
  // on the next tick; the byte offset lets the backend ignore duplicates.
  const flushLive = () => {
    uploadChainRef.current = uploadChainRef.current.then(async () => {
      const meetingId = meetingIdRef.current;
      if (!meetingId || !liveOkRef.current) return;
      const chunks = audioChunksRef.current.slice(sentChunksRef.current);
      if (chunks.length === 0) return;

      const blob = new Blob(chunks, { type: mimeTypeRef.current });
      const formData = new FormData();
      formData.append('offset', sentBytesRef.current.toString());
      formData.append('channel_layout', channelLayoutRef.current);
      formData.append('file', blob, 'chunk.webm');
      try {
        const res = await fetch(`/api/meetings/${meetingId}/live/chunk`, { method: 'POST', body: formData });
        if (res.status === 409) {
          // The backend's copy has a gap it cannot recover from. Recording goes
          // on; the full file is uploaded at the end as before.
          liveOkRef.current = false;
          setLiveWarning('Live transcript stopped. The full transcript will be available after the recording is saved.');
          return;
        }
        if (!res.ok) throw new Error(`${res.status} ${res.statusText}`);
        sentChunksRef.current += chunks.length;
        sentBytesRef.current += blob.size;
        setLiveWarning('');
      } catch (err) {
        console.warn('Live upload failed, will retry:', err);
        setLiveWarning('Live transcript is catching up — the connection to the server dropped.');
      }
    });
    return uploadChainRef.current;
  };

  const sendHeartbeat = () => {
    const meetingId = meetingIdRef.current;
    if (meetingId && liveOkRef.current) {
      fetch(`/api/meetings/${meetingId}/live/heartbeat`, { method: 'POST' }).catch(() => {});
    }
  };

  const pollLive = async () => {
    const meetingId = meetingIdRef.current;
    if (!meetingId) return;
    try {
      const res = await fetch(`/api/meetings/${meetingId}/live?after=${lastIndexRef.current}`);
      if (!res.ok) return;
      const data = await res.json();
      setLiveBusy(Boolean(data.busy));
      transcribedUntilRef.current = data.transcribed_until || 0;
      if (data.summary) setLiveSummary(data.summary);
      setLiveSummaryBusy(Boolean(data.summary_busy));
      if (data.segments.length > 0) {
        lastIndexRef.current = data.segments[data.segments.length - 1].segment_index;
        setLiveSegments((prev) => [...prev, ...data.segments]);
      }
    } catch (err) {
      /* next poll will try again */
    }
  };

  // ---------------------------------------------------------- marked moments --
  const addMark = async (text) => {
    const meetingId = meetingIdRef.current;
    const time = secondsRef.current;
    if (!meetingId) {
      showToast && showToast('Marks need the meeting to be saved on the server.', 'warning');
      return;
    }
    try {
      const res = await fetch(`/api/meetings/${meetingId}/notes`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ time_seconds: time, text })
      });
      if (!res.ok) throw new Error(`${res.status}`);
      const note = await res.json();
      setMarks((prev) => [...prev, note]);
      if (!text && showToast) showToast(`Marked ${stamp(time)}. Add a note below if you like.`, 'success');
    } catch (err) {
      showToast && showToast('Could not save the mark: ' + err.message, 'error');
    }
  };

  const updateMark = async (note, text) => {
    setMarks((prev) => prev.map((m) => (m.id === note.id ? { ...m, text } : m)));
    try {
      await fetch(`/api/meetings/${note.meeting_id}/notes/${note.id}`, {
        method: 'PATCH',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ time_seconds: note.time_seconds, text })
      });
    } catch (err) {
      /* kept locally; the user can retry by editing again */
    }
  };

  const removeMark = async (note) => {
    setMarks((prev) => prev.filter((m) => m.id !== note.id));
    fetch(`/api/meetings/${note.meeting_id}/notes/${note.id}`, { method: 'DELETE' }).catch(() => {});
  };

  // ------------------------------------------------------------ screen frames --
  const uploadFrame = async (blob) => {
    const meetingId = meetingIdRef.current;
    if (!meetingId) return;
    const form = new FormData();
    form.append('time_seconds', String(secondsRef.current));
    form.append('file', blob, 'frame.jpg');
    try {
      const res = await fetch(`/api/meetings/${meetingId}/slides/frame`, { method: 'POST', body: form });
      if (res.ok && (await res.json()).status === 'stored') setFrameCount((n) => n + 1);
    } catch (err) {
      /* a missed frame is not worth interrupting the meeting for */
    }
  };

  const startFrameCapture = (displayStream) => {
    const videoTrack = displayStream.getVideoTracks()[0];
    if (!videoTrack) return;
    if (!captureSlides) {
      // Only the call audio is wanted: release the screen right away so the
      // meeting app's own screen share is never competing with this capture.
      // The audio track keeps running on its own.
      videoTrack.stop();
      return;
    }
    if (!frameCaptureRef.current) frameCaptureRef.current = new ScreenFrameCapture(uploadFrame);
    frameCaptureRef.current.start(videoTrack);
  };

  // --------------------------------------------------------- system audio --
  // Connects the call audio to the right channel. Used at start and to share again.
  const connectSystemAudio = async () => {
    const audioCtx = audioCtxRef.current;
    if (showToast && !DESKTOP) {
      showToast('Opening the screen-share prompt — choose Entire screen.', 'info');
    }
    // W3C Display Surface Constraints: Force Entire Screen (monitor) & pre-select system audio
    const displayStream = await navigator.mediaDevices.getDisplayMedia({
      // Only used for occasional slide frames (checked every 5 s), so a very low
      // frame rate keeps screen capture almost free.
      video: {
        displaySurface: 'monitor',
        frameRate: { ideal: 1, max: 2 }
      },
      audio: {
        systemAudio: 'include',
        autoGainControl: true,
        echoCancellation: true,
        noiseSuppression: true,
        suppressLocalAudioPlayback: false
      },
      selfBrowserSurface: 'exclude',
      // No "Share this tab instead" button: it is easily clicked by mistake
      // when sharing in the meeting app, and would switch this capture instead.
      surfaceSwitching: 'exclude'
    });
    activeStreamsRef.current.push(displayStream);

    const systemAudioTracks = displayStream.getAudioTracks();
    if (!systemAudioTracks || systemAudioTracks.length === 0) {
      if (showToast) showToast('No system audio track — check that "Share system audio" was on.', 'warning');
      displayStream.getTracks().forEach((t) => t.stop());
      return false;
    }

    const systemSource = audioCtx.createMediaStreamSource(new MediaStream([systemAudioTracks[0]]));
    systemSource.connect(systemInputRef.current);

    // OBS Signal Meter for Incoming System Audio
    const analyser = audioCtx.createAnalyser();
    analyser.fftSize = 64;
    systemInputRef.current.connect(analyser);
    systemAnalyserRef.current = analyser;
    lastSoundRef.current.system = Date.now();

    // Clicking the browser's "Stop sharing" bar ends the track while the
    // recording goes on: say so loudly instead of silently losing the call.
    systemAudioTracks[0].onended = () => {
      if (recordingStateRef.current === 'recording' || recordingStateRef.current === 'paused') {
        setSystemLost(true);
        systemAnalyserRef.current = null;
        if (frameCaptureRef.current) frameCaptureRef.current.stop();
        if (showToast) showToast('Call audio is no longer being shared — only your microphone is recording.', 'error');
      }
    };

    setSystemLost(false);
    startFrameCapture(displayStream);
    if (showToast) showToast('System audio connected.', 'success');
    return true;
  };

  const reshareSystemAudio = async () => {
    try {
      if (await connectSystemAudio()) setCapturedBothSides(Boolean(micAnalyserRef.current));
    } catch (err) {
      if (showToast) showToast('Screen share was not started: ' + err.message, 'warning');
    }
  };

  // Levels are sampled on timers (not animation frames, which stop in a
  // background tab, where this page usually is).
  const levelOf = (analyser) => {
    if (!analyser) return 0;
    const data = new Uint8Array(analyser.frequencyBinCount);
    analyser.getByteFrequencyData(data);
    let sum = 0;
    for (let i = 0; i < data.length; i++) sum += data[i];
    return Math.min(100, Math.round((sum / data.length / 128) * 100));
  };

  const checkSilence = () => {
    if (recordingStateRef.current !== 'recording') return;
    const now = Date.now();
    const quiet = [];
    [['mic', micAnalyserRef.current], ['system', systemAnalyserRef.current]].forEach(([key, analyser]) => {
      if (!analyser) return;
      if (levelOf(analyser) >= SOUND_LEVEL) lastSoundRef.current[key] = now;
      else if (now - lastSoundRef.current[key] > SILENCE_WARN_SECONDS * 1000) quiet.push(key);
    });
    setSilentSources((prev) => (prev.join() === quiet.join() ? prev : quiet));
    setHealth(computeHealth(now));
  };

  // Each MediaRecorder chunk is one second (start(1000)), so the chunks the
  // server has confirmed are the seconds it holds.
  const computeHealth = (now) => {
    const elapsed = secondsRef.current;
    const quietFor = Math.round((now - lastDataAtRef.current) / 1000);
    const recorder = quietFor <= 4
      ? { level: 'ok', text: `Capturing · ${(recordedBytesRef.current / 1048576).toFixed(1)} MB` }
      : { level: 'bad', text: `No audio has reached the recorder for ${quietFor} s` };
    if (!liveOkRef.current) {
      return { recorder, server: { level: 'info', text: 'Kept in this browser, uploaded when you stop' } };
    }
    const saved = sentChunksRef.current;
    const behind = elapsed - saved;
    const server = {
      level: behind <= 45 ? 'ok' : behind <= 90 ? 'warn' : 'bad',
      text: `Saved up to ${formatTimer(saved)}${behind > 45 ? ` · ${behind} s waiting to upload` : ''}`
    };
    const done = Math.floor(transcribedUntilRef.current);
    const transcript = {
      level: elapsed - done <= 120 ? 'ok' : 'warn',
      text: `Transcribed up to ${formatTimer(done)}${elapsed - done > 120 ? ' · catching up' : ''}`
    };
    return { recorder, server, transcript };
  };

  const startRecording = async () => {
    savePrefs({ hostName: hostName.trim(), autoMinutes, captureScreenFrames: captureSlides, captureSource, micId });
    try {
      audioChunksRef.current = [];
      activeStreamsRef.current = [];
      micAnalyserRef.current = null;
      systemAnalyserRef.current = null;
      setMarks([]);
      setFrameCount(0);
      setSystemLost(false);
      setSilentSources([]);
      setHealth(null);
      lastDataAtRef.current = Date.now();
      recordedBytesRef.current = 0;
      transcribedUntilRef.current = 0;
      let finalAudioStream;
      let hasSystemAudioTrack = false;
      let hasMicAudioTrack = false;

      const audioCtx = new (window.AudioContext || window.webkitAudioContext)();
      audioCtxRef.current = audioCtx;
      if (audioCtx.state === 'suspended') {
        await audioCtx.resume();
      }

      const destNode = audioCtx.createMediaStreamDestination();
      destNode.channelCount = 2;

      // Each side is folded to mono first, then placed on its own channel:
      // left = microphone, right = call audio. The server compares the two
      // channels to tell who is speaking.
      const merger = audioCtx.createChannelMerger(2);
      merger.connect(destNode);
      mergerRef.current = merger;
      const monoInput = () => {
        const g = audioCtx.createGain();
        g.channelCount = 1;
        g.channelCountMode = 'explicit';
        g.channelInterpretation = 'speakers';
        return g;
      };
      const micInput = monoInput();
      const systemInput = monoInput();
      systemInputRef.current = systemInput;

      // 1. Microphone Stream Capture (Your Voice)
      if (captureSource === 'both' || captureSource === 'mic') {
        try {
          const micStream = await navigator.mediaDevices.getUserMedia({
            audio: {
              ...(micId ? { deviceId: { exact: micId } } : {}),
              echoCancellation: true,
              noiseSuppression: true,
              autoGainControl: true
            }
          });
          activeStreamsRef.current.push(micStream);
          const micSource = audioCtx.createMediaStreamSource(micStream);
          micSource.connect(micInput);

          // OBS Signal Meter for Mic
          const micAnalyser = audioCtx.createAnalyser();
          micAnalyser.fftSize = 64;
          // Measured after the mix input, so the meter shows what is recorded.
          micInput.connect(micAnalyser);
          micAnalyserRef.current = micAnalyser;

          hasMicAudioTrack = true;
          refreshMics(); // names are available now that permission was granted
        } catch (micErr) {
          console.warn("Microphone access note:", micErr);
          if (micId && showToast) showToast('The chosen microphone could not be opened; check the device list.', 'warning');
        }
      }

      // 2. System Speaker Audio Stream Capture (Entire Screen + System Audio Pre-Selected)
      if ((captureSource === 'both' || captureSource === 'system') && navigator.mediaDevices.getDisplayMedia) {
        try {
          hasSystemAudioTrack = await connectSystemAudio();
        } catch (displayErr) {
          console.warn("Display media system audio capture error:", displayErr);
        }
      }

      const dual = hasSystemAudioTrack && hasMicAudioTrack;
      setCapturedBothSides(dual);
      channelLayoutRef.current = dual ? 'dual' : '';
      // A single source plays in both ears; only a two-sided recording is split.
      micInput.connect(merger, 0, 0);
      systemInput.connect(merger, 0, 1);
      if (!dual) {
        micInput.connect(merger, 0, 1);
        systemInput.connect(merger, 0, 0);
      }

      if (hasSystemAudioTrack || hasMicAudioTrack) {
        finalAudioStream = destNode.stream;
      } else {
        throw new Error("No active audio tracks captured. Please grant microphone or system audio permissions.");
      }

      // Dual level meters, ~8 updates a second: smooth enough to read, without
      // re-rendering the whole recorder on every animation frame.
      const updateDualMeters = () => {
        setMicLevel(levelOf(micAnalyserRef.current));
        setSystemLevel(levelOf(systemAnalyserRef.current));
      };
      updateDualMeters();
      animFrameRef.current = setInterval(updateDualMeters, METER_MS);
      lastSoundRef.current = { mic: Date.now(), system: Date.now() };
      silenceTimerRef.current = setInterval(checkSilence, 1000);

      let mimeType = 'audio/webm';
      if (MediaRecorder.isTypeSupported('audio/webm;codecs=opus')) {
        mimeType = 'audio/webm;codecs=opus';
      } else if (MediaRecorder.isTypeSupported('audio/mp4')) {
        mimeType = 'audio/mp4';
      }

      const mediaRecorder = new MediaRecorder(finalAudioStream, { mimeType });
      mediaRecorderRef.current = mediaRecorder;
      mimeTypeRef.current = mimeType;

      // Live transcription needs the meeting to exist up front. Pieces of a WEBM
      // recording join back into one valid file; other formats skip live mode.
      meetingIdRef.current = currentMeeting?.id || null;
      sentChunksRef.current = 0;
      sentBytesRef.current = 0;
      lastIndexRef.current = 0;
      uploadChainRef.current = Promise.resolve();
      setLiveSegments([]);
      setLiveSummary('');
      setLiveWarning('');
      setLiveBusy(false);
      if (!meetingIdRef.current) {
        try {
          meetingIdRef.current = await createMeeting();
        } catch (err) {
          console.warn('Meeting not created yet, live transcript disabled:', err);
        }
      }
      liveOkRef.current = Boolean(meetingIdRef.current) && mimeType.startsWith('audio/webm');
      setLiveEnabled(liveOkRef.current);

      mediaRecorder.ondataavailable = (event) => {
        if (event.data && event.data.size > 0) {
          audioChunksRef.current.push(event.data);
          lastDataAtRef.current = Date.now();
          recordedBytesRef.current += event.data.size;
        }
      };

      mediaRecorder.onstop = () => {
        stopLiveTimers();
        clearInterval(silenceTimerRef.current);
        if (frameCaptureRef.current) frameCaptureRef.current.stop();
        const blob = new Blob(audioChunksRef.current, { type: mimeType });
        setRecordingBlob(blob);
        const url = URL.createObjectURL(blob);
        setPreviewUrl(url);

        updateRecordingLockState('finished');
        if (animFrameRef.current) clearInterval(animFrameRef.current);
        setMicLevel(0);
        setSystemLevel(0);
        setSilentSources([]);

        autoSaveToHistory(blob);
      };

      mediaRecorder.start(1000);
      if (liveOkRef.current) {
        liveTimersRef.current = [
          setInterval(flushLive, LIVE_UPLOAD_MS),
          setInterval(pollLive, LIVE_POLL_MS),
          setInterval(sendHeartbeat, HEARTBEAT_MS)
        ];
      }
      updateRecordingLockState('recording');
      setSeconds(0);
      secondsRef.current = 0;

      timerRef.current = setInterval(() => {
        secondsRef.current += 1;
        setSeconds(secondsRef.current);
      }, 1000);

    } catch (err) {
      console.error("Recording start error:", err);
      activeStreamsRef.current.forEach((s) => s.getTracks().forEach((t) => t.stop()));
      if (frameCaptureRef.current) frameCaptureRef.current.stop();
      clearInterval(silenceTimerRef.current);
      if (showToast) {
        showToast("Could not start capture: " + err.message, 'error');
      }
    }
  };

  const pauseRecording = () => {
    if (mediaRecorderRef.current && recordingState === 'recording') {
      mediaRecorderRef.current.pause();
      updateRecordingLockState('paused');
      if (timerRef.current) clearInterval(timerRef.current);
      if (frameCaptureRef.current) frameCaptureRef.current.setPaused(true);
      setSilentSources([]);
      if (showToast) showToast('Recording paused.', 'warning');
    }
  };

  const resumeRecording = () => {
    if (mediaRecorderRef.current && recordingState === 'paused') {
      mediaRecorderRef.current.resume();
      updateRecordingLockState('recording');
      lastSoundRef.current = { mic: Date.now(), system: Date.now() };
      if (frameCaptureRef.current) frameCaptureRef.current.setPaused(false);
      timerRef.current = setInterval(() => {
        secondsRef.current += 1;
        setSeconds(secondsRef.current);
      }, 1000);
      if (showToast) showToast('Recording resumed.', 'info');
    }
  };

  const stopRecording = () => {
    if (mediaRecorderRef.current && (recordingState === 'recording' || recordingState === 'paused')) {
      mediaRecorderRef.current.stop();
      if (timerRef.current) clearInterval(timerRef.current);
      activeStreamsRef.current.forEach(stream => {
        if (stream && stream.getTracks) stream.getTracks().forEach(t => t.stop());
      });
    }
  };

  // Surfaces the backend's error detail instead of a generic message.
  const describeFailure = async (res, fallback) => {
    try {
      const data = await res.json();
      if (data && data.detail) return `${fallback} (${res.status}): ${data.detail}`;
    } catch (e) { /* body was not JSON */ }
    return `${fallback} (${res.status} ${res.statusText})`;
  };

  const autoSaveToHistory = async (blob) => {
    if (!blob) return;

    setIsProcessing(true);
    setUploadProgress('Saving audio to the archive…');

    try {
      let targetMeetingId = meetingIdRef.current;

      // The backend already holds most of the recording from the live uploads:
      // send the rest, transcribe the last few seconds, and skip the full upload.
      if (targetMeetingId && liveOkRef.current) {
        setUploadProgress('Finishing the live transcript…');
        await flushLive();
        if (liveOkRef.current && sentBytesRef.current === blob.size) {
          const res = await fetch(`/api/meetings/${targetMeetingId}/live/finish`, {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({
              duration_seconds: secondsRef.current,
              total_bytes: blob.size,
              channel_layout: channelLayoutRef.current
            })
          });
          if (res.ok) {
            const { segment_count: lines = 0, audio_seconds: saved = 0, gaps = [] } =
              await res.json().catch(() => ({}));
            setIsProcessing(false);
            const short = secondsRef.current - Math.round(saved);
            if (showToast) {
              if (saved && short > 5) {
                showToast(`Saved ${formatTimer(saved)} of audio, ${short} s shorter than the timer.`, 'warning');
              } else {
                showToast(`Recording saved: ${formatTimer(saved || secondsRef.current)} of audio.`, 'success');
              }
            }
            // The live transcript skipped long stretches: transcribe the whole
            // file again in one pass so nothing said there is lost.
            const retranscribe = lines === 0 || gaps.length > 0;
            if (gaps.length > 0 && showToast) {
              const where = gaps.slice(0, 3).map(([a, b]) => `${formatTimer(a)}–${formatTimer(b)}`).join(', ');
              showToast(`Live transcript has gaps (${where}). Transcribing the full recording again.`, 'info');
            }
            onRecordingFinished(targetMeetingId, { autoMinutes, hasTranscript: lines > 0, retranscribe });
            return;
          }
          console.warn(await describeFailure(res, 'Live finish failed; uploading the full recording'));
        }
      }

      if (!targetMeetingId) {
        setUploadProgress('Creating the meeting entry…');
        targetMeetingId = await createMeeting();
      }

      setUploadProgress('Uploading the recording…');
      const formData = new FormData();
      formData.append('file', blob, 'recording.webm');
      formData.append('duration_seconds', secondsRef.current.toString());
      formData.append('channel_layout', channelLayoutRef.current);

      const res = await fetch(`/api/meetings/${targetMeetingId}/recording`, {
        method: 'POST',
        body: formData
      });

      if (!res.ok) throw new Error(await describeFailure(res, 'Recording save failed'));

      setUploadProgress('Saved. Unlocking navigation…');
      setIsProcessing(false);

      if (showToast) showToast('Recording saved to your meetings.', 'success');
      onRecordingFinished(targetMeetingId, { autoMinutes, hasTranscript: false });

    } catch (err) {
      console.error(err);
      if (showToast) showToast("Could not save the recording: " + err.message, 'error');
      setIsProcessing(false);
    }
  };

  const SOURCES = [
    { key: 'both',   icon: Headphones, name: 'Both sides', hint: 'System audio + your microphone' },
    { key: 'system', icon: Monitor,    name: 'System only', hint: 'Incoming call audio' },
    { key: 'mic',    icon: Mic,        name: 'Mic only',    hint: 'Your voice only' }
  ];

  const statusText = {
    idle: 'Pick your sources, then start capturing.',
    recording: 'Recording — capturing live audio signal.',
    paused: 'Paused. Stop and save when you are done.',
    finished: 'Saved to the archive and ready to transcribe.'
  }[recordingState];

  const meterFill = (level, kind) =>
    level > 70 ? 'meter__fill meter__fill--hot' : `meter__fill meter__fill--${kind}`;

  const usesMic = captureSource === 'both' || captureSource === 'mic';
  const usesSystem = captureSource === 'both' || captureSource === 'system';

  return (
    <div className="stack gap-18 rise">
      <div className="page-head">
        <div>
          <h1>New recording</h1>
          <p>
            Captures the meeting call and your microphone, each on its own channel so the
            transcript can tell you apart from the others, saved straight into the local archive.
          </p>
        </div>
      </div>

      {recordingState === 'idle' && (
        <div className="stack gap-14">
          <div className="source-grid">
            {SOURCES.map(({ key, icon: Icon, name, hint }) => (
              <button
                key={key}
                className={`source-opt ${captureSource === key ? 'is-active' : ''}`}
                onClick={() => setCaptureSource(key)}
              >
                <span className="source-opt__icon">
                  <Icon size={19} />
                </span>
                <span className="source-opt__name">{name}</span>
                <span className="source-opt__hint">{hint}</span>
              </button>
            ))}
          </div>

          <section className="card card__body rec-setup">
            <label className="stack gap-6">
              <span className="field-label">Meeting title</span>
              <input className="field" placeholder={`${defaultTitle()} (a title is suggested after the minutes)`}
                value={title} onChange={(e) => setTitle(e.target.value)} />
            </label>
            <label className="stack gap-6">
              <span className="field-label">Your name</span>
              <input className="field" placeholder="Used for your lines and action items"
                value={hostName} onChange={(e) => setHostName(e.target.value)} />
            </label>
            <label className="stack gap-6 rec-setup__wide">
              <span className="field-label">Other participants</span>
              <PeopleInput placeholder="e.g. Priya, Rahul, Deb — helps spell names and assign owners"
                value={participants} onChange={setParticipants} />
            </label>
            {usesMic && (
              <label className="stack gap-6">
                <span className="field-label">Microphone</span>
                <select className="field" value={micId} onChange={(e) => setMicId(e.target.value)}>
                  <option value="">System default</option>
                  {micDevices.filter((d) => d.deviceId && d.deviceId !== 'default').map((d, i) => (
                    <option key={d.deviceId} value={d.deviceId}>{d.label || `Microphone ${i + 1}`}</option>
                  ))}
                </select>
              </label>
            )}
            {features().ai && <div className="stack gap-8 rec-setup__toggles">
              <label className="row gap-8">
                <input type="checkbox" className="check" checked={autoMinutes} onChange={(e) => setAutoMinutes(e.target.checked)} />
                <span>Write the minutes automatically when I stop</span>
              </label>
              {usesSystem && (
                <label className="row gap-8">
                  <input type="checkbox" className="check" checked={captureSlides} onChange={(e) => setCaptureSlides(e.target.checked)} />
                  <span>Capture slides from the shared screen (kept locally; leave off if your own screen share in Teams / Meet / Zoom stops working)</span>
                </label>
              )}
            </div>}
          </section>

          {captureSource === 'both' && (
            <div className="note">
              <span className="note__icon"><Headphones size={16} /></span>
              <div>
                <strong>Use headphones.</strong> Through speakers, the call is also picked up by your
                microphone: it lands in the transcript twice and those lines can't be told apart by speaker.
              </div>
            </div>
          )}

          {usesSystem &&
            (DESKTOP ? (
              <div className={`note ${DESKTOP_SYSTEM_AUDIO ? 'note--success' : ''}`}>
                <span className="note__icon">
                  {DESKTOP_SYSTEM_AUDIO ? <CheckCircle size={16} /> : <Info size={16} />}
                </span>
                <div>
                  {DESKTOP_SYSTEM_AUDIO ? (
                    <>
                      <strong>Desktop capture is set up.</strong> The entire screen and system
                      audio are captured automatically — no prompt, no sharing indicator.
                    </>
                  ) : (
                    <>
                      <strong>System audio is unavailable on this platform.</strong> Loopback
                      capture currently works on Windows only, so this session will record your
                      microphone alone.
                    </>
                  )}
                </div>
              </div>
            ) : (
              <div className="note">
                <span className="note__icon">
                  <Info size={16} />
                </span>
                <div>
                  <strong>Share system audio must be on.</strong> The browser prompt opens on{' '}
                  <strong>Entire screen</strong> — switch on “Share system audio” at the bottom
                  left, or only your microphone will be captured.
                </div>
              </div>
            ))}
        </div>
      )}

      {isLocked && systemLost && (
        <div className="note note--danger">
          <span className="note__icon"><Alert size={16} /></span>
          <div className="grow">
            <strong>The call audio stopped being shared.</strong> Only your microphone is being
            recorded now, so the other side of the conversation is missing.
          </div>
          <button className="btn btn--primary btn--sm" onClick={reshareSystemAudio}>
            <Refresh size={14} />
            Share again
          </button>
        </div>
      )}

      {isLive && silentSources.length > 0 && (
        <div className="note note--warning">
          <span className="note__icon"><Bell size={16} /></span>
          <div>
            {silentSources.includes('system') && (
              <div><strong>No sound from the call for {SILENCE_WARN_SECONDS}+ s.</strong> Is the call muted, or was “Share system audio” left off?</div>
            )}
            {silentSources.includes('mic') && (
              <div><strong>Your microphone has been silent for {SILENCE_WARN_SECONDS}+ s.</strong> Check it isn’t muted or set to the wrong device.</div>
            )}
          </div>
        </div>
      )}

      <div className={`rec-stage ${isLive ? 'is-live' : ''}`}>
        {isLocked && (
          <span className="chip chip--danger" style={{ position: 'absolute', top: 14, right: 14 }}>
            <Lock size={12} />
            Navigation locked
          </span>
        )}

        {isLive && (
          <div className="meters">
            <div className="meters__label">
              Live signal{capturedBothSides ? ' · separate channels' : ''}
            </div>

            {usesMic && (
              <div>
                <div className="meter__head">
                  <span>Microphone{capturedBothSides ? ' (you)' : ''}</span>
                  <span className="meter__val">{micLevel}%</span>
                </div>
                <div className="meter__track">
                  <div className={meterFill(micLevel, 'mic')} style={{ width: `${micLevel}%` }} />
                </div>
              </div>
            )}

            {usesSystem && (
              <div>
                <div className="meter__head">
                  <span>System / call audio{capturedBothSides ? ' (others)' : ''}</span>
                  <span className="meter__val">{systemLost ? 'lost' : `${systemLevel}%`}</span>
                </div>
                <div className="meter__track">
                  <div className={meterFill(systemLevel, 'sys')} style={{ width: `${systemLevel}%` }} />
                </div>
              </div>
            )}

            {health && (
              <div className="rec-health">
                {[['Recorder', health.recorder], ['Server', health.server], ['Transcript', health.transcript]]
                  .filter(([, row]) => row)
                  .map(([label, row]) => (
                    <div key={label} className={`rec-health__row is-${row.level}`}>
                      <span className="dot" />
                      <span className="rec-health__label">{label}</span>
                      <span className="rec-health__text">{row.text}</span>
                    </div>
                  ))}
              </div>
            )}
          </div>
        )}

        <div className={`rec-orb ${isLive ? 'is-live' : ''} ${isDone ? 'is-done' : ''}`}>
          {isDone ? <CheckCircle size={34} /> : <Mic size={34} />}
        </div>

        <div className="rec-time">{formatTimer(seconds)}</div>

        <div className="rec-status">
          {isLive && <span className="dot dot--pulse" style={{ color: 'var(--danger)' }} />}
          {statusText}
        </div>

        <div className="rec-controls">
          {recordingState === 'idle' && (
            <button className="btn btn--primary btn--lg" onClick={startRecording}>
              <Mic size={17} />
              Start recording
            </button>
          )}

          {recordingState === 'recording' && (
            <>
              <button className="btn btn--ghost btn--lg" onClick={() => addMark('')} title="Mark this moment (M)">
                <Bell size={16} />
                Mark
              </button>
              <button className="btn btn--ghost btn--lg" onClick={pauseRecording}>
                <Pause size={16} />
                Pause
              </button>
              <button className="btn btn--danger-solid btn--lg" onClick={stopRecording}>
                <Stop size={16} />
                Stop &amp; save
              </button>
            </>
          )}

          {recordingState === 'paused' && (
            <>
              <button className="btn btn--primary btn--lg" onClick={resumeRecording}>
                <Play size={16} />
                Resume
              </button>
              <button className="btn btn--danger-solid btn--lg" onClick={stopRecording}>
                <Stop size={16} />
                Stop &amp; save
              </button>
            </>
          )}
        </div>

        {isLocked && frameCount > 0 && (
          <div className="rec-status subtle">
            <Image size={14} /> {frameCount} slide{frameCount === 1 ? '' : 's'} captured from the screen
          </div>
        )}
      </div>

      {isLocked && (
        <MarksPanel marks={marks} markText={markText} setMarkText={setMarkText}
          onAdd={addMark} onUpdate={updateMark} onRemove={removeMark} />
      )}

      {liveEnabled && (isLocked || isProcessing || liveSegments.length > 0) && (
        <LiveTranscriptPanel segments={liveSegments} busy={liveBusy} warning={liveWarning} readerRef={liveReaderRef} />
      )}

      {liveEnabled && (isLocked || isProcessing) && (liveSummary || liveSummaryBusy) && (
        <LiveSummaryPanel summary={liveSummary} busy={liveSummaryBusy} />
      )}

      {previewUrl && (
        <div className="stack gap-10">
          <div className="note note--success">
            <span className="note__icon">
              <CheckCircle size={16} />
            </span>
            <div>
              <strong>Recording saved.</strong> Play it back below, or open it from Meetings to
              transcribe.
            </div>
          </div>
          <div className="player">
            <audio src={previewUrl} controls />
          </div>
        </div>
      )}

      {isProcessing && (
        <div className="progress-strip">
          <span className="spinner" />
          {uploadProgress}
        </div>
      )}
    </div>
  );
}
