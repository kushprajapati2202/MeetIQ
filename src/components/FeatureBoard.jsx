import React, { useEffect, useMemo, useState } from 'react';
import { jsonFetch } from '../lib/ai';
import { Layers, Refresh, Search } from './Icons';

const categoryChip = {
  new: '',
  indeterminate: 'chip--warning',
  done: 'chip--success',
};

function shortDate(iso) {
  if (!iso) return '';
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return iso.slice(0, 10);
  return d.toLocaleDateString(undefined, { month: 'short', day: 'numeric' });
}

function haystack(issue, readings) {
  const files = (issue.attachments || []).map((file) => `${file.filename} ${readings[file.id] || file.reading || ''}`).join(' ');
  const comments = (issue.comments || []).map((comment) => comment.body || '').join(' ');
  return `${issue.key} ${issue.summary} ${issue.description} ${issue.assignee} ${issue.status} ${issue.type} ${(issue.tags || []).join(' ')} ${files} ${comments}`.toLowerCase();
}

function keep(issue, needle, openOnly, readings) {
  if (openOnly && issue.status_category === 'done') return false;
  if (!needle) return true;
  return haystack(issue, readings).includes(needle);
}

const caseKeys = () => /\b[A-Z][A-Z0-9]+-\d+\b/g;

function interlinks(doc, readings) {
  const byKey = new Map();
  const parentOf = new Map();
  const place = new Map();
  let sampleUrl = '';

  const walk = (issue, sectionId, topKey, storyKey, parentKey, loose) => {
    if (!sampleUrl && issue.url) sampleUrl = issue.url;
    byKey.set(issue.key, issue);
    if (parentKey) parentOf.set(issue.key, parentKey);
    place.set(issue.key, { sectionId, topKey, storyKey, loose, status: issue.status_category });
    (issue.children || []).forEach((child) => {
      const nextStory = issue.key === topKey ? child.key : storyKey;
      walk(child, sectionId, topKey, nextStory, issue.key, false);
    });
  };
  (doc?.sections || []).forEach((section) => {
    section.epics.forEach((epic) => walk(epic, section.id, epic.key, '', '', false));
    section.loose.forEach((issue) => walk(issue, section.id, issue.key, '', '', true));
  });

  const formalOf = (key) => {
    const skip = new Set();
    let parent = parentOf.get(key);
    while (parent) {
      skip.add(parent);
      parent = parentOf.get(parent);
    }
    const pending = [...(byKey.get(key)?.children || [])];
    while (pending.length) {
      const child = pending.pop();
      skip.add(child.key);
      pending.push(...(child.children || []));
    }
    return skip;
  };

  const corpus = (issue) => [
    issue.summary || '',
    issue.description || '',
    ...(issue.comments || []).map((comment) => comment.body || ''),
    ...(issue.attachments || []).map((file) => `${file.filename || ''} ${readings[file.id] || file.reading || ''}`),
  ].join('\n');

  const related = new Map();
  const add = (from, to) => {
    if (!related.has(from)) related.set(from, new Map());
    const known = byKey.get(to);
    related.get(from).set(to, { summary: known?.summary || '', known: Boolean(known) });
  };

  byKey.forEach((issue, key) => {
    const skip = formalOf(key);
    const seen = new Set();
    for (const match of corpus(issue).matchAll(caseKeys())) {
      const other = match[0];
      if (other === key || skip.has(other) || seen.has(other)) continue;
      seen.add(other);
      add(key, other);
      if (byKey.has(other)) add(other, key);
    }
  });

  return { related, place, sampleUrl, byKey };
}

function browseUrl(sample, key) {
  if (!sample) return '';
  return sample.replace(/\/browse\/[^/?#]+/, `/browse/${key}`);
}

function filterTree(issue, needle, openOnly, force, readings) {
  const nested = (issue.children || []).map((child) => filterTree(child, needle, openOnly, force, readings)).filter(Boolean);
  const textOk = force || !needle || haystack(issue, readings).includes(needle);
  const statusOk = !openOnly || issue.status_category !== 'done';
  if ((textOk && statusOk) || nested.length) return { ...issue, children: nested };
  return null;
}

export default function FeatureBoard({ showToast }) {
  const [doc, setDoc] = useState(null);
  const [error, setError] = useState('');
  const [loading, setLoading] = useState(true);
  const [view, setView] = useState('guide');
  const [guideKey, setGuideKey] = useState('');
  const [chapter, setChapter] = useState('assistant');
  const [openOnly, setOpenOnly] = useState(false);
  const [query, setQuery] = useState('');
  const [openKey, setOpenKey] = useState('');
  const [focusChild, setFocusChild] = useState('');
  const [looseOpen, setLooseOpen] = useState(false);
  const [readings, setReadings] = useState({});
  const rememberReading = (id, text) => setReadings((prev) => ({ ...prev, [id]: text }));

  const load = (refresh = false) => {
    setLoading(true);
    setError('');
    const params = new URLSearchParams();
    if (refresh) params.set('refresh', 'true');
    jsonFetch(`/api/jira/ai${params.toString() ? `?${params}` : ''}`)
      .then((data) => {
        setDoc(data);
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

  const needle = query.trim().toLowerCase();
  const sections = useMemo(() => {
    if (!doc) return [];
    return doc.sections.map((section) => {
      const epics = section.epics.map((epic) => {
        const epicHit = !needle || haystack(epic, readings).includes(needle);
        const children = (epic.children || []).map((child) => filterTree(child, needle, openOnly, epicHit, readings)).filter(Boolean);
        if (openOnly && epic.status_category === 'done' && children.length === 0) return null;
        if (needle && !epicHit && children.length === 0) return null;
        return { ...epic, children };
      }).filter(Boolean);
      const loose = section.loose.filter((issue) => keep(issue, needle, openOnly, readings));
      return { ...section, epics, loose };
    });
  }, [doc, openOnly, needle, readings]);

  const current = sections.find((section) => section.id === chapter) || sections[0];
  const links = useMemo(() => interlinks(doc, readings), [doc, readings]);

  const chooseChapter = (id) => {
    setChapter(id);
    setOpenKey('');
    setFocusChild('');
    setLooseOpen(false);
  };

  const toggleCase = (key) => {
    setOpenKey((prev) => (prev === key ? '' : key));
    setFocusChild('');
  };

  const openMention = (key) => {
    const where = links.place.get(key);
    if (!where) {
      const url = browseUrl(links.sampleUrl, key);
      if (url) window.open(url, '_blank', 'noopener');
      return;
    }
    if (where.status === 'done') setOpenOnly(false);
    setQuery('');
    if (view === 'guide') {
      setGuideKey(key);
      return;
    }
    setChapter(where.sectionId);
    setLooseOpen(where.loose);
    setOpenKey(where.topKey);
    setFocusChild(where.storyKey || '');
  };

  return (
    <div className="stack gap-14 rise">
      <div className="ai-docbar">
        <div className="segmented" aria-label="How to read this">
          <button className={view === 'guide' ? 'is-active' : ''} onClick={() => setView('guide')}>Guide</button>
          <button className={view === 'browse' ? 'is-active' : ''} onClick={() => setView('browse')}>Browse</button>
        </div>
        <div className="segmented" aria-label="What to show">
          <button className={!openOnly ? 'is-active' : ''} onClick={() => setOpenOnly(false)}>Everything</button>
          <button className={openOnly ? 'is-active' : ''} onClick={() => setOpenOnly(true)}>Open work</button>
        </div>
        <div className="row gap-8 ai-docbar__search">
          <Search size={15} className="subtle" />
          <input className="field" style={{ padding: '6px 10px' }} placeholder="Search this work…"
            value={query} onChange={(e) => setQuery(e.target.value)} />
        </div>
        <button className="btn btn--ghost btn--sm" onClick={() => load(true)} disabled={loading}>
          <Refresh size={14} /> Refresh
        </button>
      </div>

      {loading && !doc ? (
        <div className="progress-strip"><span className="spinner" /> Reading the AI cases from Jira…</div>
      ) : error && !doc ? (
        <div className="card">
          <div className="empty">
            <span className="empty__icon"><Layers size={22} /></span>
            <h3>Jira could not be read</h3>
            <p>{error}</p>
          </div>
        </div>
      ) : view === 'guide' ? (
        <GuideSheet
          sections={sections.filter((section) => section.epics.length || section.loose.length)}
          links={links}
          readings={readings}
          selectedKey={guideKey}
          onOpen={openMention}
        />
      ) : (
        <>
          <div className="ai-chapters" role="tablist">
            {sections.map((section) => (
              <button
                key={section.id}
                type="button"
                role="tab"
                aria-selected={current?.id === section.id}
                className={current?.id === section.id ? 'is-active' : ''}
                onClick={() => chooseChapter(section.id)}
              >
                <span>{section.name}</span>
                <small>{section.epics.length} epics{section.loose.length ? ` · ${section.loose.length} other` : ''}</small>
              </button>
            ))}
          </div>

          {current && (
            <section>
              <p className="ai-chapter-blurb">{current.blurb}</p>
              {current.epics.length === 0 && current.loose.length === 0 ? (
                <div className="card"><div className="empty"><h3>Nothing matches</h3><p>Try another chapter or a shorter search.</p></div></div>
              ) : (
                <div className="ai-outline">
                  {current.epics.map((epic) => (
                    <EpicBlock
                      key={epic.key}
                      issue={epic}
                      open={openKey === epic.key}
                      onToggle={() => toggleCase(epic.key)}
                      readings={readings}
                      onReading={rememberReading}
                      mentions={links.related.get(epic.key)}
                      related={links.related}
                      focusChild={openKey === epic.key ? focusChild : ''}
                      onFocusChild={setFocusChild}
                      onOpen={openMention}
                      sampleUrl={links.sampleUrl}
                    />
                  ))}
                  {current.loose.length > 0 && (
                    <div className="ai-loose-block">
                      <button type="button" className="ai-epic ai-epic--group" onClick={() => setLooseOpen((open) => !open)} aria-expanded={looseOpen}>
                        <span className="ai-epic__title">Cases with no epic</span>
                        <span className="chip">{current.loose.length}</span>
                      </button>
                      {looseOpen && current.loose.map((issue) => (
                        <EpicBlock
                          key={issue.key}
                          issue={issue}
                          open={openKey === issue.key}
                          onToggle={() => toggleCase(issue.key)}
                          readings={readings}
                          onReading={rememberReading}
                          mentions={links.related.get(issue.key)}
                          related={links.related}
                          focusChild={openKey === issue.key ? focusChild : ''}
                          onFocusChild={setFocusChild}
                          onOpen={openMention}
                          sampleUrl={links.sampleUrl}
                          plain
                        />
                      ))}
                    </div>
                  )}
                </div>
              )}
            </section>
          )}
          {doc?.truncated && (
            <div className="job-banner">Showing the most recently updated cases. Older ones are still in Jira.</div>
          )}
        </>
      )}
    </div>
  );
}

function GuideSheet({ sections, links, readings, selectedKey, onOpen }) {
  const issue = links.byKey.get(selectedKey);
  return (
    <div className="guide">
      <nav className="guide__toc" aria-label="Guide contents">
        {sections.map((section) => (
          <div key={section.id}>
            <div className="guide__toc-chapter">{section.name}</div>
            {section.epics.map((epic) => (
              <GuideOutline key={epic.key} issue={epic} depth={0} selectedKey={selectedKey} onOpen={onOpen} />
            ))}
            {section.loose.length > 0 && (
              <>
                <div className="guide__toc-note">No epic</div>
                {section.loose.map((item) => (
                  <GuideOutline key={item.key} issue={item} depth={0} selectedKey={selectedKey} onOpen={onOpen} />
                ))}
              </>
            )}
          </div>
        ))}
      </nav>
      <article className="guide__sheet">
        {issue
          ? <GuideDocument issue={issue} links={links} readings={readings} onOpen={onOpen} />
          : (
            <div className="guide-empty">
              <h2>AI work guide</h2>
              <p>The epics and the cases linked under them are listed on the left. Click one to open its document, written as it is in Jira.</p>
            </div>
          )}
      </article>
    </div>
  );
}

function GuideOutline({ issue, depth, selectedKey, onOpen }) {
  return (
    <>
      <button
        type="button"
        className={`guide__item ${selectedKey === issue.key ? 'is-active' : ''}`}
        style={{ paddingLeft: 8 + depth * 12 }}
        onClick={() => onOpen(issue.key)}
      >
        <span>{issue.key}</span>
        {issue.summary}
      </button>
      {(issue.children || []).map((child) => (
        <GuideOutline key={child.key} issue={child} depth={depth + 1} selectedKey={selectedKey} onOpen={onOpen} />
      ))}
    </>
  );
}

function GuideDocument({ issue, links, readings, onOpen }) {
  const mentions = links.related.get(issue.key);
  const children = issue.children || [];
  return (
    <div className="guide-doc">
      <header className="guide-epic__head">
        <a href={issue.url} target="_blank" rel="noreferrer">{issue.key}</a>
        <h2>{issue.summary}</h2>
        <span className={`chip ${categoryChip[issue.status_category] || ''}`}>{issue.status}</span>
        {issue.type && <span className="chip">{issue.type}</span>}
        {issue.assignee && <span>{issue.assignee}</span>}
      </header>
      {issue.description
        ? <p className="ai-doc"><LinkedText text={issue.description} mentions={mentions} onOpen={onOpen} /></p>
        : <p className="ai-detail__empty">This case has no write-up in Jira.</p>}
      <GuideReadings issue={issue} readings={readings} />
      {children.length > 0 && (
        <div className="guide-linked">
          <h3>Linked cases</h3>
          {children.map((child) => (
            <button key={child.key} type="button" className="guide-open" onClick={() => onOpen(child.key)}>
              <span>{child.key}</span>
              {child.summary}
            </button>
          ))}
        </div>
      )}
      <Mentioned mentions={mentions} onOpen={onOpen} sampleUrl={links.sampleUrl} />
    </div>
  );
}

function GuideReadings({ issue, readings }) {
  const files = (issue.attachments || []).filter((file) => (readings[file.id] || file.reading || '').trim());
  if (!files.length) return null;
  return files.map((file) => (
    <p key={file.id} className="guide-reading"><span>{file.filename}.</span> {readings[file.id] || file.reading}</p>
  ));
}

function EpicBlock({ issue, open, onToggle, readings, onReading, mentions, related, focusChild, onFocusChild, onOpen, sampleUrl, plain = false }) {
  const [casesOpen, setCasesOpen] = useState(false);
  const files = (issue.attachments || []).length;
  const notes = issue.comment_total || (issue.comments || []).length;
  const children = issue.children || [];
  const activeChild = children.some((child) => child.key === focusChild) ? focusChild : '';
  const casesVisible = casesOpen || Boolean(activeChild);
  const mentionCount = mentions?.size || 0;

  return (
    <article className={`ai-epic-card ${open ? 'is-open' : ''} ${plain ? 'ai-epic-card--plain' : ''}`}>
      <button type="button" className="ai-epic" onClick={onToggle} aria-expanded={open}>
        <span className="ai-epic__key">{issue.key}</span>
        <span className="ai-epic__title">{issue.summary}</span>
        <span className="ai-epic__meta">
          <span className={`chip ${categoryChip[issue.status_category] || ''}`}>{issue.status}</span>
          {children.length > 0 && <span>{children.length} cases</span>}
          {mentionCount > 0 && <span>{mentionCount} mentioned</span>}
          {files > 0 && <span>{files} files</span>}
          {notes > 0 && <span>{notes} comments</span>}
        </span>
      </button>
      {open && (
        <div className="ai-epic__body">
          <div className="ai-epic__by">
            <a href={issue.url} target="_blank" rel="noreferrer">Open {issue.key} in Jira</a>
            <span>{issue.assignee || 'Unassigned'}</span>
            <span>{shortDate(issue.updated)}</span>
          </div>
          {issue.description ? <WriteUp text={issue.description} mentions={mentions} onOpen={onOpen} /> : <p className="ai-detail__empty">This case has no write-up in Jira.</p>}
          <Mentioned mentions={mentions} onOpen={onOpen} sampleUrl={sampleUrl} />
          <CaseNotes issue={issue} readings={readings} onReading={onReading} mentions={mentions} onOpen={onOpen} />
          {children.length > 0 && (
            <div className="ai-children">
              <button type="button" className="ai-children__label" onClick={() => { setCasesOpen(!casesVisible); if (casesVisible) onFocusChild(''); }} aria-expanded={casesVisible}>
                {casesVisible ? 'Hide' : 'Show'} {children.length} linked case{children.length === 1 ? '' : 's'}
              </button>
              {casesVisible && <ul>
                {children.map((child) => (
                  <li key={child.key}>
                    <button type="button" onClick={() => onFocusChild(activeChild === child.key ? '' : child.key)} aria-expanded={activeChild === child.key}>
                      <span className="feature-row__key">{child.key}</span>
                      <span>{child.summary}</span>
                      {(related.get(child.key)?.size || 0) > 0 && <span className="ai-mention-mark">mentioned</span>}
                      <span className={`chip ${categoryChip[child.status_category] || ''}`}>{child.status}</span>
                    </button>
                    {activeChild === child.key && (
                      <div className="ai-child">
                        {child.description ? <WriteUp text={child.description} mentions={related.get(child.key)} onOpen={onOpen} /> : <p className="ai-detail__empty">No write-up on this case.</p>}
                        <Mentioned mentions={related.get(child.key)} onOpen={onOpen} sampleUrl={sampleUrl} />
                        <CaseNotes issue={child} readings={readings} onReading={onReading} mentions={related.get(child.key)} onOpen={onOpen} />
                        {(child.children || []).length > 0 && (
                          <ul className="ai-subtasks">
                            {child.children.map((sub) => (
                              <li key={sub.key}><span className="feature-row__key">{sub.key}</span> {sub.summary}</li>
                            ))}
                          </ul>
                        )}
                      </div>
                    )}
                  </li>
                ))}
              </ul>}
            </div>
          )}
        </div>
      )}
    </article>
  );
}

function Mentioned({ mentions, onOpen, sampleUrl }) {
  if (!mentions || mentions.size === 0) return null;
  const rows = [...mentions.entries()].sort((a, b) => a[0].localeCompare(b[0]));
  return (
    <div className="ai-mentions">
      <div className="ai-mentions__label">Mentioned together</div>
      <div className="ai-mentions__list">
        {rows.map(([key, info]) => (
          info.known ? (
            <button key={key} type="button" onClick={() => onOpen(key)}>
              <span className="feature-row__key">{key}</span>
              {info.summary && <span>{info.summary}</span>}
            </button>
          ) : (
            <a key={key} href={browseUrl(sampleUrl, key)} target="_blank" rel="noreferrer">{key}</a>
          )
        ))}
      </div>
    </div>
  );
}

function LinkedText({ text, mentions, onOpen }) {
  if (!text) return null;
  if (!mentions || mentions.size === 0) return text;
  const parts = [];
  let last = 0;
  let index = 0;
  for (const match of text.matchAll(caseKeys())) {
    const key = match[0];
    if (!mentions.has(key)) continue;
    if (match.index > last) parts.push(text.slice(last, match.index));
    parts.push(
      <button key={`${key}-${index}`} type="button" className="ai-keylink" onClick={() => onOpen(key)}>{key}</button>
    );
    index += 1;
    last = match.index + key.length;
  }
  if (!parts.length) return text;
  if (last < text.length) parts.push(text.slice(last));
  return parts;
}

function WriteUp({ text, mentions, onOpen }) {
  const [more, setMore] = useState(false);
  const clipped = text.length > 520 && !more;
  const shown = clipped ? `${text.slice(0, 520).replace(/\s+\S*$/, '')}…` : text;
  return (
    <div className="ai-detail__body">
      <p className="ai-doc"><LinkedText text={shown} mentions={mentions} onOpen={onOpen} /></p>
      {text.length > 520 && (
        <button type="button" className="btn btn--quiet btn--sm" onClick={() => setMore((open) => !open)}>
          {more ? 'Show less' : 'Show the full write-up'}
        </button>
      )}
    </div>
  );
}

function formatSize(bytes) {
  if (!bytes) return '';
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${Math.round(bytes / 1024)} KB`;
  return `${(bytes / (1024 * 1024)).toFixed(1)} MB`;
}

function CaseNotes({ issue, readings = {}, onReading, mentions, onOpen }) {
  const [comments, setComments] = useState(issue.comments || []);
  const [total, setTotal] = useState(issue.comment_total || (issue.comments || []).length);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState('');
  const [busy, setBusy] = useState('');
  const [filesOpen, setFilesOpen] = useState(false);
  const [commentsOpen, setCommentsOpen] = useState(false);
  const [seenKey, setSeenKey] = useState(issue.key);
  const files = issue.attachments || [];

  if (seenKey !== issue.key) {
    setSeenKey(issue.key);
    setComments(issue.comments || []);
    setTotal(issue.comment_total || (issue.comments || []).length);
    setFilesOpen(false);
    setCommentsOpen(false);
    setError('');
    setLoading(false);
  }

  const shown = (file) => readings[file.id] || file.reading || '';

  const readOne = (file) => {
    setBusy(file.id);
    setError('');
    return jsonFetch(`/api/jira/attachments/${encodeURIComponent(file.id)}/reading`)
      .then((data) => {
        if (onReading) onReading(file.id, data.text || '');
        setBusy('');
      })
      .catch((err) => {
        setError(`${file.filename}: ${err.message}`);
        setBusy('');
      });
  };

  const readUnread = async () => {
    setFilesOpen(true);
    for (const file of files) {
      if (shown(file)) continue;
      await readOne(file);
    }
  };

  const loadAll = () => {
    setLoading(true);
    setError('');
    jsonFetch(`/api/jira/issues/${encodeURIComponent(issue.key)}/comments`)
      .then((data) => {
        setComments(data.comments || []);
        setTotal(data.total || (data.comments || []).length);
        setLoading(false);
      })
      .catch((err) => {
        setError(err.message);
        setLoading(false);
      });
  };

  if (!files.length && !comments.length && !total) return null;
  return (
    <div className="case-notes">
      <div className="case-notes__tabs">
        {files.length > 0 && (
          <button type="button" className={filesOpen ? 'is-active' : ''} onClick={() => setFilesOpen((open) => !open)}>
            Files · {files.length}
          </button>
        )}
        {(comments.length > 0 || total > 0) && (
          <button type="button" className={commentsOpen ? 'is-active' : ''} onClick={() => setCommentsOpen((open) => !open)}>
            Comments · {total || comments.length}
          </button>
        )}
      </div>

      {filesOpen && (
        <>
          <div className="case-files__bar">
            <button type="button" className="btn btn--quiet btn--sm" onClick={readUnread} disabled={!!busy}>
              {busy ? 'Reading…' : 'Read files'}
            </button>
          </div>
          <div className="case-files">
            {files.map((file) => {
              const image = (file.mime || '').startsWith('image/');
              const text = shown(file);
              return (
                <div key={file.id} className="case-file">
                  <a href={`/api/jira/attachments/${file.id}`} target="_blank" rel="noreferrer">
                    {image && <img src={`/api/jira/attachments/${file.id}`} alt="" loading="lazy" />}
                    <span className="case-file__name">{file.filename}</span>
                    <span className="case-file__meta">
                      {formatSize(file.size)}{file.author ? ` · ${file.author}` : ''}
                    </span>
                  </a>
                  {!text && (
                    <button type="button" className="btn btn--quiet btn--sm" onClick={() => readOne(file)} disabled={busy === file.id}>
                      {busy === file.id ? 'Reading…' : 'Read'}
                    </button>
                  )}
                </div>
              );
            })}
          </div>
          {files.some((file) => shown(file)) && (
            <div className="case-readings">
              {files.filter((file) => shown(file)).map((file) => (
                <div key={file.id} className="case-reading">
                  <div className="case-comments__by">{file.filename}</div>
                  <p>{shown(file)}</p>
                </div>
              ))}
            </div>
          )}
        </>
      )}

      {commentsOpen && comments.length > 0 && (
        <ol className="case-comments">
          {comments.map((comment) => (
            <li key={comment.id || `${comment.author}-${comment.created}`}>
              <div className="case-comments__by">{comment.author || 'Someone'} · {shortDate(comment.created)}</div>
              {comment.body && <p><LinkedText text={comment.body} mentions={mentions} onOpen={onOpen} /></p>}
            </li>
          ))}
        </ol>
      )}
      {commentsOpen && total > comments.length && (
        <button type="button" className="btn btn--quiet btn--sm" onClick={loadAll} disabled={loading}>
          {loading ? 'Loading comments…' : `Show all ${total} comments`}
        </button>
      )}
      {error && <p className="case-notes__error">{error}</p>}
    </div>
  );
}
