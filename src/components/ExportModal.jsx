import React from 'react';
import { FileText, FileCode, Braces, Download, X } from './Icons';
import { features } from '../lib/features';

const TRANSCRIPT_FORMATS = [
  { key: 'txt', icon: FileText, name: 'Text', hint: 'Plain .txt with times' },
  { key: 'docx', icon: FileCode, name: 'Word', hint: 'Editable .docx' },
  { key: 'pdf', icon: FileText, name: 'PDF', hint: 'Printable' },
  { key: 'srt', icon: Download, name: 'SRT', hint: 'Subtitles' },
  { key: 'vtt', icon: Download, name: 'VTT', hint: 'Web subtitles' }
];

const FORMATS = [
  { key: 'pdf', icon: FileText, name: 'PDF', hint: 'Formatted report' },
  { key: 'docx', icon: FileCode, name: 'Word', hint: 'Editable .docx' },
  { key: 'markdown', icon: Download, name: 'Markdown', hint: 'Notion / GitHub' },
  { key: 'json', icon: Braces, name: 'JSON', hint: 'Structured schema' }
];

export default function ExportModal({ isOpen, onClose, meetingId, meetingTitle }) {
  if (!isOpen) return null;

  const ai = features().ai;
  const open = (path) => window.open(`/api/meetings/${meetingId}/export/${path}`, '_blank');

  const tiles = (formats, prefix) => (
    <div className="tile-grid">
      {formats.map(({ key, icon: Icon, name, hint }) => (
        <button key={key} className="tile" onClick={() => open(`${prefix}${key}`)}>
          <span className="tile__icon">
            <Icon size={17} />
          </span>
          <span className="tile__name">{name}</span>
          <span className="tile__hint">{hint}</span>
        </button>
      ))}
    </div>
  );

  return (
    <div className="overlay" onClick={onClose}>
      <div className="dialog" onClick={(e) => e.stopPropagation()}>
        <div className="row" style={{ marginBottom: 18 }}>
          <div className="grow">
            <h3>Export</h3>
            <p style={{ fontSize: '0.82rem' }}>
              Download “{meetingTitle}”.
            </p>
          </div>
          <button className="icon-btn" onClick={onClose} aria-label="Close">
            <X size={16} />
          </button>
        </div>

        {ai && (
          <>
            <div className="field-label" style={{ marginBottom: 8 }}>Minutes</div>
            {tiles(FORMATS, '')}
          </>
        )}
        <div className="field-label" style={{ margin: ai ? '18px 0 8px' : '0 0 8px' }}>Transcript</div>
        {tiles(TRANSCRIPT_FORMATS, 'transcript/')}
      </div>
    </div>
  );
}
