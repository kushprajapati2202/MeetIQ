import React from 'react';
import { Mic, Upload, History, Headphones, Trash, Calendar, Layers, Table } from './Icons';

// Sidebar entries that hold several views. Each view is [view, Icon, label, feature?];
// a view whose feature flag is off is left out.
export const VIEW_GROUPS = {
  new: [
    ['recorder', Mic, 'Record'],
    ['import', Upload, 'Import file'],
  ],
  meetings: [
    ['history', History, 'All meetings'],
    ['voices', Headphones, 'Voices', 'voices'],
    ['trash', Trash, 'Trash'],
  ],
  tracker: [
    ['journey', Calendar, 'Feature journey'],
    ['features', Layers, 'AI work'],
    ['sheet', Table, 'AI sheet'],
  ],
};

// Opening a meeting keeps "Meetings" highlighted; it has no tab of its own.
const EXTRA_MEMBERS = { meetings: ['details'] };

export function groupViews(group, features = {}) {
  return (VIEW_GROUPS[group] || []).filter(([, , , feature]) => !feature || features[feature]);
}

export function groupOf(view) {
  return Object.keys(VIEW_GROUPS).find(
    (g) => VIEW_GROUPS[g].some(([v]) => v === view) || (EXTRA_MEMBERS[g] || []).includes(view)
  );
}

/** Tabs across the top of a grouped view; nothing for a view outside a group. */
export default function ViewTabs({ activeView, onSelect, features }) {
  const group = groupOf(activeView);
  const views = group ? groupViews(group, features) : [];
  if (views.length < 2 || !views.some(([v]) => v === activeView)) return null;
  return (
    <div className="segmented view-tabs" role="tablist">
      {views.map(([view, Icon, label]) => (
        <button key={view} role="tab" aria-selected={activeView === view}
          className={activeView === view ? 'is-active' : ''} onClick={() => onSelect(view)}>
          <Icon size={13} />
          {label}
        </button>
      ))}
    </div>
  );
}
