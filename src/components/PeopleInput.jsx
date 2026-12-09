import React, { useEffect, useRef, useState } from 'react';
import { jsonFetch } from '../lib/ai';

let namesCache = null;

// Names from the Voices library and earlier meetings, fetched once per page load.
export function useKnownNames() {
  const [names, setNames] = useState(namesCache || []);
  useEffect(() => {
    if (namesCache) return;
    jsonFetch('/api/people/names')
      .then((list) => {
        namesCache = list;
        setNames(list);
      })
      .catch(() => {});
  }, []);
  return names;
}

// A comma-separated list of names that suggests known people for the name
// being typed. The value stays a plain string, as the API expects.
export default function PeopleInput({ value, onChange, placeholder, className = 'field', autoFocus, onKeyDown, id }) {
  const names = useKnownNames();
  const [open, setOpen] = useState(false);
  const [active, setActive] = useState(0);
  const inputRef = useRef(null);

  const parts = (value || '').split(',');
  const current = parts[parts.length - 1].trim().toLowerCase();
  const chosen = parts.slice(0, -1).map((p) => p.trim().toLowerCase());
  const suggestions = current
    ? names.filter((n) => n.toLowerCase().includes(current) && !chosen.includes(n.toLowerCase())
        && n.toLowerCase() !== current).slice(0, 6)
    : [];

  const pick = (name) => {
    const head = parts.slice(0, -1).map((p) => p.trim()).filter(Boolean);
    onChange([...head, name].join(', ') + ', ');
    setOpen(false);
    inputRef.current?.focus();
  };

  return (
    <div className="people-input">
      <input
        id={id}
        ref={inputRef}
        className={className}
        value={value}
        placeholder={placeholder}
        autoFocus={autoFocus}
        autoComplete="off"
        role="combobox"
        aria-expanded={open && suggestions.length > 0}
        onChange={(e) => {
          onChange(e.target.value);
          setOpen(true);
          setActive(0);
        }}
        onBlur={() => setTimeout(() => setOpen(false), 120)}
        onKeyDown={(e) => {
          if (open && suggestions.length) {
            if (e.key === 'ArrowDown') {
              e.preventDefault();
              setActive((a) => (a + 1) % suggestions.length);
              return;
            }
            if (e.key === 'ArrowUp') {
              e.preventDefault();
              setActive((a) => (a - 1 + suggestions.length) % suggestions.length);
              return;
            }
            if (e.key === 'Enter' || e.key === 'Tab') {
              e.preventDefault();
              pick(suggestions[active]);
              return;
            }
            if (e.key === 'Escape') {
              setOpen(false);
              return;
            }
          }
          onKeyDown && onKeyDown(e);
        }}
      />
      {open && suggestions.length > 0 && (
        <ul className="people-input__menu" role="listbox">
          {suggestions.map((n, i) => (
            <li key={n} role="option" aria-selected={i === active}>
              <button type="button" className={i === active ? 'is-active' : ''}
                onMouseDown={(e) => e.preventDefault()} onClick={() => pick(n)}>
                {n}
              </button>
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}
