import React, { useEffect, useMemo, useState } from 'react';
import { jsonFetch } from '../lib/ai';
import { Download, Layers, Refresh, Search } from './Icons';

const HEADERS = [
  ['chapter', 'Chapter'],
  ['epic', 'Epic'],
  ['epic_title', 'Epic title'],
  ['case', 'Case'],
  ['type', 'Type'],
  ['status', 'Status'],
  ['assignee', 'Assignee'],
  ['title', 'Title'],
  ['documentation', 'Documentation'],
  ['mentioned', 'Mentioned together'],
  ['updated', 'Updated'],
];

const CHAPTER_CLASS = {
  'AI Assistant': 'sheet-ch--assistant',
  APIs: 'sheet-ch--api',
  Integrations: 'sheet-ch--integration',
  'AI in the product': 'sheet-ch--product',
};

export default function AiSheet({ showToast }) {
  const [payload, setPayload] = useState(null);
  const [error, setError] = useState('');
  const [loading, setLoading] = useState(true);
  const [chapter, setChapter] = useState('');
  const [query, setQuery] = useState('');
  const [saving, setSaving] = useState(false);

  const load = (refresh = false) => {
    setLoading(true);
    setError('');
    const params = new URLSearchParams();
    if (refresh) params.set('refresh', 'true');
    jsonFetch(`/api/jira/sheet${params.toString() ? `?${params}` : ''}`)
      .then((data) => {
        setPayload(data);
        setLoading(false);
      })
      .catch((err) => {
        setError(err.message);
        setLoading(false);
        if (showToast) showToast(err.message, 'error');
      });
  };

  useEffect(() => {
    load(false);
  }, []);

  const rows = payload?.rows || [];
  const chapters = useMemo(() => {
    const names = [];
    rows.forEach((row) => {
      if (row.chapter && !names.includes(row.chapter)) names.push(row.chapter);
    });
    return names;
  }, [rows]);

  const needle = query.trim().toLowerCase();
  const visible = rows.filter((row) => {
    if (chapter && row.chapter !== chapter) return false;
    if (!needle) return true;
    return [
      row.chapter, row.epic, row.epic_title, row.case, row.type, row.status,
      row.assignee, row.title, row.documentation, row.mentioned,
    ].join(' ').toLowerCase().includes(needle);
  });

  const download = async () => {
    setSaving(true);
    try {
      const res = await fetch('/api/jira/sheet.xlsx');
      if (!res.ok) throw new Error('The Excel file could not be prepared');
      const blob = await res.blob();
      const url = URL.createObjectURL(blob);
      const link = document.createElement('a');
      link.href = url;
      link.download = 'ai-work.xlsx';
      link.click();
      URL.revokeObjectURL(url);
    } catch (err) {
      if (showToast) showToast(err.message, 'error');
    } finally {
      setSaving(false);
    }
  };

  return (
    <div className="sheet-page rise">
      <div className="ai-docbar">
        <div className="segmented" aria-label="Chapter">
          <button type="button" className={!chapter ? 'is-active' : ''} onClick={() => setChapter('')}>All</button>
          {chapters.map((name) => (
            <button key={name} type="button" className={chapter === name ? 'is-active' : ''} onClick={() => setChapter(name)}>
              {name}
            </button>
          ))}
        </div>
        <div className="row gap-8 ai-docbar__search">
          <Search size={15} className="subtle" />
          <input
            className="field"
            style={{ padding: '6px 10px' }}
            placeholder="Search the sheet…"
            value={query}
            onChange={(e) => setQuery(e.target.value)}
          />
        </div>
        <span className="sheet-count">{visible.length} of {rows.length}</span>
        <button className="btn btn--ghost btn--sm" onClick={() => load(true)} disabled={loading}>
          <Refresh size={14} /> Refresh
        </button>
        <button className="btn btn--primary btn--sm" onClick={download} disabled={loading || saving || !rows.length}>
          <Download size={14} /> {saving ? 'Preparing…' : 'Download Excel'}
        </button>
      </div>

      {loading && !payload ? (
        <div className="progress-strip"><span className="spinner" /> Reading the AI cases from Jira…</div>
      ) : error && !payload ? (
        <div className="card">
          <div className="empty">
            <span className="empty__icon"><Layers size={22} /></span>
            <h3>Jira could not be read</h3>
            <p>{error}</p>
          </div>
        </div>
      ) : (
        <>
        {payload?.note && <p className="sheet-note">{payload.note}</p>}
        <div className="sheet-scroll">
          <table className="sheet-grid">
            <colgroup>
              <col className="c-gutter" />
              <col className="c-chapter" />
              <col className="c-epic" />
              <col className="c-epic-title" />
              <col className="c-case" />
              <col className="c-type" />
              <col className="c-status" />
              <col className="c-assignee" />
              <col className="c-title" />
              <col className="c-doc" />
              <col className="c-mentioned" />
              <col className="c-updated" />
            </colgroup>
            <thead>
              <tr>
                <th className="sheet-gutter" />
                {HEADERS.map(([, label]) => <th key={label}>{label}</th>)}
              </tr>
            </thead>
            <tbody>
              {visible.length === 0 ? (
                <tr>
                  <td className="sheet-gutter" />
                  <td colSpan={HEADERS.length} className="sheet-empty">Nothing in this sheet matches.</td>
                </tr>
              ) : visible.map((row, index) => (
                <tr key={row.case} className={row.type === 'Epic' ? 'is-epic' : ''}>
                  <td className="sheet-gutter">{index + 1}</td>
                  <td className={CHAPTER_CLASS[row.chapter] || ''}>{row.chapter}</td>
                  <td className="sheet-key">{row.epic}</td>
                  <td>{row.epic_title}</td>
                  <td className="sheet-key">
                    {row.url ? <a href={row.url} target="_blank" rel="noreferrer">{row.case}</a> : row.case}
                  </td>
                  <td>{row.type}</td>
                  <td>{row.status}</td>
                  <td>{row.assignee}</td>
                  <td style={{ paddingLeft: 8 + (row.depth || 0) * 14 }}>{row.title}</td>
                  <td className="sheet-doc"><div>{row.documentation || '—'}</div></td>
                  <td className="sheet-mention">{row.mentioned}</td>
                  <td>{row.updated}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
        </>
      )}
    </div>
  );
}
