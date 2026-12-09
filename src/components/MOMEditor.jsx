import React, { useState, useEffect } from 'react';
import AiMarkdown from './AiMarkdown';
import ConfirmDialog from './ConfirmDialog';
import MOMVersions from './MOMVersions';
import { FileText, Eye, Edit, Copy, Check, Download, Refresh, Sparkles, Save, Mail, Globe, Clock, Alert } from './Icons';

export default function MOMEditor({
  mom, meeting, onApprove, onSaveMarkdown, onExport, onJumpToTime,
  onRegenerateMom, isGeneratingMom, streaming, onCompose,
  templates = [], template, onTemplateChange, onRestored, showToast
}) {
  const [activeView, setActiveView] = useState('preview'); // preview, edit
  const [markdownText, setMarkdownText] = useState('');
  const [copied, setCopied] = useState(false);
  const [confirmRegenerate, setConfirmRegenerate] = useState(false);
  const [historyOpen, setHistoryOpen] = useState(false);

  // Approved or hand-edited minutes are worth a second thought before they are
  // replaced (they stay in the history either way).
  const regenerate = () => {
    if (mom && (mom.status === 'approved' || mom.edited)) setConfirmRegenerate(true);
    else onRegenerateMom();
  };

  useEffect(() => {
    setMarkdownText(mom && mom.markdown_content ? mom.markdown_content : '');
  }, [mom]);

  const handleCopyMarkdown = () => {
    if (!markdownText) return;
    navigator.clipboard.writeText(markdownText);
    setCopied(true);
    setTimeout(() => setCopied(false), 2000);
  };

  const handleSave = () => {
    onSaveMarkdown(markdownText);
    setActiveView('preview');
  };

  const hasMom = mom && markdownText;
  const isStreaming = Boolean(streaming);

  return (
    <section className="card">
      <div className="card__head">
        <div>
          <div className="card__title">
            <FileText size={17} />
            Minutes of meeting
            {mom && <span className={`badge-status ${mom.status}`}>{mom.status}</span>}
            {mom && mom.edited && mom.status !== 'approved' && <span className="badge-status edited">edited</span>}
          </div>
          <div className="card__desc">Generated locally with Ollama · click a time to play it</div>
        </div>

        <div className="card__actions">
          {hasMom && !isStreaming && (
            <div className="segmented">
              <button
                className={activeView === 'preview' ? 'is-active' : ''}
                onClick={() => setActiveView('preview')}
              >
                <Eye size={13} />
                Preview
              </button>
              <button
                className={activeView === 'edit' ? 'is-active' : ''}
                onClick={() => setActiveView('edit')}
              >
                <Edit size={13} />
                Edit
              </button>
            </div>
          )}

          {templates.length > 1 && (
            <select className="field" style={{ width: 'auto', padding: '5px 8px', fontSize: '0.8rem' }}
              value={template} onChange={(e) => onTemplateChange(e.target.value)} disabled={isGeneratingMom}
              aria-label="Minutes template" title={templates.find((t) => t.key === template)?.description}>
              {templates.map((t) => <option key={t.key} value={t.key}>{t.label}</option>)}
            </select>
          )}

          <button className="btn btn--ghost btn--sm" onClick={regenerate} disabled={isGeneratingMom}>
            {isGeneratingMom ? <span className="spinner" /> : <Refresh size={14} />}
            {isGeneratingMom ? 'Generating…' : 'Regenerate'}
          </button>

          {mom && !isStreaming && (
            <button className="btn btn--ghost btn--sm btn--icon" onClick={() => setHistoryOpen(true)}
              aria-label="Minutes history" title="History: earlier versions, compare and restore">
              <Clock size={14} />
            </button>
          )}

          {hasMom && !isStreaming && (
            <>
              <button className="btn btn--ghost btn--sm btn--icon" onClick={() => onCompose('email')}
                aria-label="Draft follow-up email" title="Draft follow-up email">
                <Mail size={14} />
              </button>
              <button className="btn btn--ghost btn--sm btn--icon" onClick={() => onCompose('translate')}
                aria-label="Translate minutes" title="Translate minutes">
                <Globe size={14} />
              </button>
              <button className="btn btn--ghost btn--sm btn--icon" onClick={handleCopyMarkdown} aria-label="Copy markdown">
                {copied ? <Check size={14} /> : <Copy size={14} />}
              </button>
              <button className="btn btn--ghost btn--sm btn--icon" onClick={onExport} aria-label="Export">
                <Download size={14} />
              </button>
              {mom.status !== 'approved' && (
                <button className="btn btn--primary btn--sm" onClick={onApprove}>
                  <Check size={14} />
                  Approve
                </button>
              )}
            </>
          )}
        </div>
      </div>

      {isStreaming ? (
        <>
          <div className="progress-strip" style={{ margin: '14px 14px 0' }}>
            <span className="spinner" />
            {streaming.stage || 'Starting…'}
            {streaming.total > 1 && <span className="subtle">· step {streaming.step} of {streaming.total}</span>}
          </div>
          {streaming.text ? (
            <AiMarkdown text={streaming.text} className="markdown-body md-scroll" />
          ) : (
            <div className="card__body subtle" style={{ fontSize: '0.85rem' }}>
              The minutes appear here as they are written. Long meetings are read in parts first,
              which takes a few minutes per part on CPU.
            </div>
          )}
        </>
      ) : !hasMom ? (
        <div className="empty">
          <span className="empty__icon">
            <Sparkles size={22} />
          </span>
          <h3>No minutes generated yet</h3>
          <p>Analyse the transcript with your local Ollama model to draft the minutes.</p>
          <button className="btn btn--primary btn--lg" onClick={onRegenerateMom} disabled={isGeneratingMom}>
            {isGeneratingMom ? <span className="spinner" /> : <Sparkles size={16} />}
            {isGeneratingMom ? 'Analysing transcript…' : 'Generate MOM from transcript'}
          </button>
        </div>
      ) : activeView === 'preview' ? (
        <AiMarkdown text={markdownText} badges onTime={onJumpToTime} className="markdown-body md-scroll" />
      ) : (
        <div className="card__body stack gap-10">
          <textarea
            className="field code"
            value={markdownText}
            onChange={(e) => setMarkdownText(e.target.value)}
            placeholder="Edit the Markdown minutes…"
          />
          <div className="row gap-8" style={{ justifyContent: 'flex-end' }}>
            <button className="btn btn--ghost" onClick={() => setActiveView('preview')}>
              Cancel
            </button>
            <button className="btn btn--primary" onClick={handleSave}>
              <Save size={15} />
              Save changes
            </button>
          </div>
        </div>
      )}
      {confirmRegenerate && (
        <ConfirmDialog
          icon={<Alert size={21} />}
          tone="warning"
          title={mom.status === 'approved' ? 'Replace the approved minutes?' : 'Replace your edited minutes?'}
          confirmLabel="Regenerate"
          confirmClass="btn--primary"
          onCancel={() => setConfirmRegenerate(false)}
          onConfirm={() => {
            setConfirmRegenerate(false);
            onRegenerateMom();
          }}
        >
          {mom.status === 'approved'
            ? 'These minutes were approved. '
            : 'These minutes were changed by hand. '}
          New minutes will replace them. The current version stays in the history (clock button), where you can compare
          and restore it.
        </ConfirmDialog>
      )}

      {historyOpen && (
        <MOMVersions
          meetingId={meeting.id}
          current={mom?.markdown_content}
          onRestored={onRestored}
          onClose={() => setHistoryOpen(false)}
          showToast={showToast}
        />
      )}
    </section>
  );
}
