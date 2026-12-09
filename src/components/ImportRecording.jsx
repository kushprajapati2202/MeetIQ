import React, { useState, useRef, useEffect } from 'react';
import { Upload, FileText, X, Info, Folder, Refresh } from './Icons';

const ACCEPT =
  'video/*,audio/*,.mp4,.m4v,.mov,.mkv,.webm,.avi,.wmv,.mp3,.m4a,.aac,.wav,.ogg,.opus,.flac,.wma';

// New OBS recordings show up without a manual refresh.
const FOLDER_POLL_MS = 15000;

const formatBytes = (bytes) => {
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(0)} KB`;
  if (bytes < 1024 * 1024 * 1024) return `${(bytes / (1024 * 1024)).toFixed(1)} MB`;
  return `${(bytes / (1024 * 1024 * 1024)).toFixed(2)} GB`;
};

const stripExtension = (name) => name.replace(/\.[^.]+$/, '');

export default function ImportRecording({ onImportFinished, onOpenMeeting, showToast }) {
  const [file, setFile] = useState(null);
  const [title, setTitle] = useState('');
  const [meetingDate, setMeetingDate] = useState(new Date().toISOString().split('T')[0]);
  const [autoTranscribe, setAutoTranscribe] = useState(true);
  const [phase, setPhase] = useState('idle'); // idle, uploading, converting
  const [progress, setProgress] = useState(0);
  const [isDragOver, setIsDragOver] = useState(false);
  const inputRef = useRef(null);

  const [folder, setFolder] = useState(null); // { folder, exists, files }
  const [isLoadingFolder, setIsLoadingFolder] = useState(false);
  const [importingName, setImportingName] = useState(null);

  const isBusy = phase !== 'idle' || importingName !== null;

  const loadFolder = async ({ quiet = false } = {}) => {
    if (!quiet) setIsLoadingFolder(true);
    try {
      const res = await fetch('/api/meetings/import/folder');
      if (res.ok) setFolder(await res.json());
    } catch (e) {
      if (!quiet && showToast) showToast('Could not read the recordings folder.', 'error');
    } finally {
      if (!quiet) setIsLoadingFolder(false);
    }
  };

  useEffect(() => {
    loadFolder();
    const timer = setInterval(() => loadFolder({ quiet: true }), FOLDER_POLL_MS);
    return () => clearInterval(timer);
  }, []);

  const importFromFolder = async (entry) => {
    if (isBusy) return;
    setImportingName(entry.name);
    try {
      const res = await fetch('/api/meetings/import/folder', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          file_name: entry.name,
          meeting_date: entry.modified.split('T')[0]
        })
      });
      let data = null;
      try {
        data = await res.json();
      } catch (e) { /* body was not JSON */ }
      if (!res.ok || !data) throw new Error((data && data.detail) || `${res.status} ${res.statusText}`);

      if (showToast) showToast(`Converted “${entry.name}” to MP3.`, 'success');
      onImportFinished(data.id, autoTranscribe);
    } catch (err) {
      if (showToast) showToast('Import failed: ' + err.message, 'error');
      setImportingName(null);
    }
  };

  const pickFile = (picked) => {
    if (!picked) return;
    setFile(picked);
    if (!title.trim()) setTitle(stripExtension(picked.name));
  };

  const clearFile = () => {
    setFile(null);
    setTitle('');
    if (inputRef.current) inputRef.current.value = '';
  };

  const handleDrop = (e) => {
    e.preventDefault();
    setIsDragOver(false);
    if (isBusy) return;
    pickFile(e.dataTransfer.files && e.dataTransfer.files[0]);
  };

  const failImport = (message) => {
    setPhase('idle');
    setProgress(0);
    if (showToast) showToast('Import failed: ' + message, 'error');
  };

  // XHR rather than fetch: fetch has no upload progress, and video files are large.
  const startUpload = () => {
    if (!file || isBusy) return;

    const formData = new FormData();
    formData.append('file', file, file.name);
    formData.append('title', title.trim());
    formData.append('meeting_date', meetingDate);

    const xhr = new XMLHttpRequest();
    xhr.open('POST', '/api/meetings/import');

    xhr.upload.onprogress = (e) => {
      if (e.lengthComputable) setProgress(Math.round((e.loaded / e.total) * 100));
    };
    xhr.upload.onload = () => setPhase('converting');

    xhr.onload = () => {
      let data = null;
      try {
        data = JSON.parse(xhr.responseText);
      } catch (e) { /* body was not JSON */ }

      if (xhr.status !== 201 || !data) {
        failImport((data && data.detail) || `${xhr.status} ${xhr.statusText}`);
        return;
      }

      setPhase('idle');
      if (showToast) showToast('Converted to MP3 and saved to your meetings.', 'success');
      onImportFinished(data.id, autoTranscribe);
    };
    xhr.onerror = () => failImport('network error — is the backend running?');

    setProgress(0);
    setPhase('uploading');
    xhr.send(formData);
  };

  const files = (folder && folder.files) || [];

  return (
    <div className="stack gap-18 rise">
      <div className="page-head">
        <div>
          <h1>Import a recording</h1>
          <p>
            Pick an OBS recording from your recordings folder, or upload any audio/video file.
            It is converted to MP3, saved to the archive and made ready for transcription.
          </p>
        </div>
      </div>

      <label className="row gap-8" style={{ cursor: 'pointer' }}>
        <input
          type="checkbox"
          className="check"
          checked={autoTranscribe}
          onChange={(e) => setAutoTranscribe(e.target.checked)}
          disabled={isBusy}
        />
        <span style={{ fontSize: '0.86rem' }}>
          Generate the transcript and minutes right after import
        </span>
      </label>

      <div className="card">
        <div className="card__head">
          <div className="grow">
            <div className="card__title">
              <Folder size={17} />
              Recordings folder
            </div>
            <div className="card__desc mono">{folder ? folder.folder : 'Loading…'}</div>
          </div>
          <div className="card__actions">
            <button
              className="btn btn--quiet btn--sm"
              onClick={() => loadFolder()}
              disabled={isLoadingFolder}
            >
              {isLoadingFolder ? <span className="spinner" /> : <Refresh size={14} />}
              Refresh
            </button>
          </div>
        </div>

        <div className="card__body stack gap-8">
          {folder && !folder.exists && (
            <div className="note">
              <span className="note__icon">
                <Info size={16} />
              </span>
              <div>
                <strong>Folder not found.</strong> Start the backend with{' '}
                <span className="mono">RECORDINGS_WATCH_DIR=/path/to/recordings</span> to point
                it at the folder where OBS saves.
              </div>
            </div>
          )}

          {folder && folder.exists && files.length === 0 && (
            <p className="subtle" style={{ fontSize: '0.84rem' }}>
              No audio or video files here yet. New OBS recordings appear automatically.
            </p>
          )}

          {files.map((entry) => {
            const isImporting = importingName === entry.name;
            return (
              <div key={entry.name} className="file-pill">
                <span className="file-pill__icon">
                  <FileText size={18} />
                </span>
                <div className="grow">
                  <div className="file-pill__name" title={entry.name}>{entry.name}</div>
                  <div className="file-pill__meta">
                    {formatBytes(entry.size)} · {new Date(entry.modified).toLocaleString()}
                  </div>
                </div>
                <div className="file-pill__actions">
                  {entry.in_progress ? (
                    <span className="chip chip--warning">Still recording</span>
                  ) : entry.meeting_id ? (
                    <>
                      <span className="chip chip--success">Imported</span>
                      <button
                        className="btn btn--ghost btn--sm"
                        onClick={() => onOpenMeeting(entry.meeting_id)}
                        disabled={isBusy}
                      >
                        Open
                      </button>
                    </>
                  ) : (
                    <button
                      className="btn btn--primary btn--sm"
                      onClick={() => importFromFolder(entry)}
                      disabled={isBusy}
                    >
                      {isImporting ? <span className="spinner" /> : <Upload size={14} />}
                      {isImporting ? 'Converting…' : autoTranscribe ? 'Import & transcribe' : 'Import'}
                    </button>
                  )}
                </div>
              </div>
            );
          })}
        </div>
      </div>

      <div className="stack gap-10">
        <div className="field-label">Or upload a file from somewhere else</div>

        {!file ? (
          <label
            className={`dropzone ${isDragOver ? 'is-over' : ''}`}
            onDragOver={(e) => {
              e.preventDefault();
              setIsDragOver(true);
            }}
            onDragLeave={() => setIsDragOver(false)}
            onDrop={handleDrop}
          >
            <input
              ref={inputRef}
              type="file"
              accept={ACCEPT}
              hidden
              onChange={(e) => pickFile(e.target.files && e.target.files[0])}
            />
            <span className="dropzone__icon">
              <Upload size={24} />
            </span>
            <span className="dropzone__title">Drop a file here or click to browse</span>
            <span className="dropzone__hint">MP4, MOV, MKV, WEBM, MP3, M4A, WAV and more</span>
          </label>
        ) : (
          <div className="card">
            <div className="card__body stack gap-14">
              <div className="file-pill">
                <span className="file-pill__icon">
                  <FileText size={18} />
                </span>
                <div className="grow">
                  <div className="file-pill__name">{file.name}</div>
                  <div className="file-pill__meta">{formatBytes(file.size)}</div>
                </div>
                <button
                  className="icon-btn"
                  onClick={clearFile}
                  disabled={isBusy}
                  aria-label="Remove file"
                >
                  <X size={16} />
                </button>
              </div>

              <div className="import-fields">
                <label className="stack gap-6">
                  <span className="field-label">Meeting title</span>
                  <input
                    className="field"
                    value={title}
                    onChange={(e) => setTitle(e.target.value)}
                    placeholder="e.g. Sprint planning"
                    disabled={isBusy}
                  />
                </label>
                <label className="stack gap-6">
                  <span className="field-label">Meeting date</span>
                  <input
                    type="date"
                    className="field"
                    value={meetingDate}
                    onChange={(e) => setMeetingDate(e.target.value)}
                    disabled={isBusy}
                  />
                </label>
              </div>

              <div className="row gap-8" style={{ justifyContent: 'flex-end' }}>
                <button className="btn btn--primary btn--lg" onClick={startUpload} disabled={isBusy}>
                  {phase !== 'idle' ? <span className="spinner" /> : <Upload size={16} />}
                  {phase !== 'idle' ? 'Importing…' : 'Convert to MP3 & import'}
                </button>
              </div>
            </div>
          </div>
        )}
      </div>

      {phase === 'uploading' && (
        <div className="stack gap-8">
          <div className="progress-strip">
            <span className="spinner" />
            Uploading… {progress}%
          </div>
          <div className="upload-bar">
            <div className="upload-bar__fill" style={{ width: `${progress}%` }} />
          </div>
        </div>
      )}

      {(phase === 'converting' || importingName) && (
        <div className="progress-strip">
          <span className="spinner" />
          Converting to MP3 and preparing audio for transcription…
        </div>
      )}

      <div className="note">
        <span className="note__icon">
          <Info size={16} />
        </span>
        <div>
          <strong>Your originals are safe.</strong> Files in the recordings folder are left
          untouched. For uploads only the audio is kept. The MP3 can be downloaded from the
          meeting's playback bar.
        </div>
      </div>
    </div>
  );
}
