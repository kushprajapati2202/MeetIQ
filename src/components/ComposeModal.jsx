import React, { useState, useRef, useEffect } from 'react';
import AiMarkdown from './AiMarkdown';
import { streamText } from '../lib/ai';
import { Mail, Globe, X, Copy, Check, Download, Sparkles, Stop } from './Icons';

const LANGUAGES = ['Hindi', 'Gujarati', 'Marathi', 'Spanish', 'French', 'German', 'Arabic', 'Japanese', 'Portuguese'];

export default function ComposeModal({ kind, onClose, meetingId, meetingTitle, models, defaultModel, showToast }) {
  const isEmail = kind === 'email';
  // Translation quality depends heavily on the model; prefer gemma when installed.
  const preferred = !isEmail && models.find((m) => m.startsWith('gemma'));
  const [model, setModel] = useState(preferred || defaultModel);
  const [language, setLanguage] = useState('Hindi');
  const [recipients, setRecipients] = useState('');
  const [text, setText] = useState('');
  const [busy, setBusy] = useState(false);
  const [copied, setCopied] = useState(false);
  const abortRef = useRef(null);

  useEffect(() => () => abortRef.current?.abort(), []);

  const run = async () => {
    setBusy(true);
    setText('');
    const controller = new AbortController();
    abortRef.current = controller;
    try {
      await streamText(
        `/api/meetings/${meetingId}/mom/compose`,
        { kind, language, recipients, model_name: model },
        setText,
        controller.signal
      );
    } catch (err) {
      if (err.name !== 'AbortError') showToast && showToast(err.message, 'error');
    } finally {
      setBusy(false);
    }
  };

  const copy = () => {
    navigator.clipboard.writeText(text);
    setCopied(true);
    setTimeout(() => setCopied(false), 2000);
  };

  const download = () => {
    const blob = new Blob([text], { type: isEmail ? 'text/plain' : 'text/markdown' });
    const a = document.createElement('a');
    a.href = URL.createObjectURL(blob);
    const safe = (meetingTitle || 'meeting').replace(/[^\w.-]+/g, '_');
    a.download = isEmail ? `${safe}_follow-up.txt` : `${safe}_MOM_${language}.md`;
    a.click();
    URL.revokeObjectURL(a.href);
  };

  return (
    <div className="overlay" onClick={onClose}>
      <div className="dialog dialog--wide" onClick={(e) => e.stopPropagation()}>
        <div className="row" style={{ marginBottom: 16 }}>
          <div className="grow">
            <h3 className="row gap-8">
              {isEmail ? <Mail size={18} /> : <Globe size={18} />}
              {isEmail ? 'Follow-up email' : 'Translate minutes'}
            </h3>
            <p style={{ fontSize: '0.82rem' }}>
              {isEmail
                ? 'Drafted from the minutes. Review it before sending.'
                : 'Keeps the structure, names and timestamps. Review before sharing.'}
            </p>
          </div>
          <button className="icon-btn" onClick={onClose} aria-label="Close">
            <X size={16} />
          </button>
        </div>

        <div className="row wrap gap-10" style={{ marginBottom: 14 }}>
          {isEmail ? (
            <input
              className="field grow"
              placeholder="Recipients (optional), e.g. Priya, Rahul and the QA team"
              value={recipients}
              onChange={(e) => setRecipients(e.target.value)}
            />
          ) : (
            <select className="field" style={{ width: 'auto' }} value={language} onChange={(e) => setLanguage(e.target.value)}>
              {LANGUAGES.map((l) => <option key={l}>{l}</option>)}
            </select>
          )}
          <select className="field" style={{ width: 'auto' }} value={model} onChange={(e) => setModel(e.target.value)} aria-label="Model">
            {models.map((m) => <option key={m}>{m}</option>)}
          </select>
          {busy ? (
            <button className="btn btn--ghost" onClick={() => abortRef.current?.abort()}>
              <Stop size={14} />
              Stop
            </button>
          ) : (
            <button className="btn btn--primary" onClick={run}>
              <Sparkles size={15} />
              {text ? 'Regenerate' : isEmail ? 'Draft email' : 'Translate'}
            </button>
          )}
        </div>

        <div className="compose-out inset">
          {!text && !busy && <p className="subtle">The result appears here as it is written.</p>}
          {!text && busy && <p className="row gap-8 subtle"><span className="spinner" /> Writing…</p>}
          {text && (isEmail ? <pre className="compose-out__plain">{text}</pre> : <AiMarkdown text={text} />)}
        </div>

        {text && !busy && (
          <div className="dialog__actions">
            <button className="btn btn--ghost" onClick={download}>
              <Download size={15} />
              Download
            </button>
            <button className="btn btn--primary" onClick={copy}>
              {copied ? <Check size={15} /> : <Copy size={15} />}
              {copied ? 'Copied' : 'Copy'}
            </button>
          </div>
        )}
      </div>
    </div>
  );
}
