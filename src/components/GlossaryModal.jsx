import React, { useState, useEffect } from 'react';
import { jsonFetch } from '../lib/ai';
import { Book, X, Save } from './Icons';

export default function GlossaryModal({ onClose, showToast }) {
  const [text, setText] = useState('');
  const [loading, setLoading] = useState(true);

  useEffect(() => {
    jsonFetch('/api/glossary')
      .then((d) => setText(d.terms.join('\n')))
      .catch(() => {})
      .finally(() => setLoading(false));
  }, []);

  const save = async () => {
    try {
      const d = await jsonFetch('/api/glossary', {
        method: 'PUT',
        body: JSON.stringify({ terms: text.split('\n') })
      });
      showToast && showToast(`Glossary saved (${d.terms.length} terms).`, 'success');
      onClose();
    } catch (err) {
      showToast && showToast(err.message, 'error');
    }
  };

  return (
    <div className="overlay" onClick={onClose}>
      <div className="dialog" onClick={(e) => e.stopPropagation()}>
        <div className="row" style={{ marginBottom: 12 }}>
          <div className="grow">
            <h3 className="row gap-8"><Book size={18} /> Glossary</h3>
            <p style={{ fontSize: '0.82rem' }}>
              Names, products and technical terms, one per line. Whisper uses them when
              transcribing, and the AI clean-up corrects misheard spellings to match.
            </p>
          </div>
          <button className="icon-btn" onClick={onClose} aria-label="Close">
            <X size={16} />
          </button>
        </div>
        <textarea
          className="field code"
          style={{ minHeight: 220 }}
          value={text}
          disabled={loading}
          onChange={(e) => setText(e.target.value)}
          placeholder={'ACL Digital\nKubernetes\nPriya Sharma\nSmartMOM'}
        />
        <div className="dialog__actions">
          <button className="btn btn--ghost" onClick={onClose}>Cancel</button>
          <button className="btn btn--primary" onClick={save} disabled={loading}>
            <Save size={15} />
            Save glossary
          </button>
        </div>
      </div>
    </div>
  );
}
