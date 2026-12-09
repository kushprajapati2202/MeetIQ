import React from 'react';

// A modal question with a cancel and a confirm button.
export default function ConfirmDialog({
  icon, tone = 'danger', title, children, confirmLabel, confirmClass = 'btn--danger-solid', onConfirm, onCancel
}) {
  return (
    <div className="overlay" onClick={onCancel}>
      <div className="dialog" role="dialog" aria-modal="true" onClick={(e) => e.stopPropagation()}>
        {icon && (
          <div className="dialog__icon" style={{ background: `var(--${tone}-soft)`, color: `var(--${tone})` }}>
            {icon}
          </div>
        )}
        <h3>{title}</h3>
        <p>{children}</p>
        <div className="dialog__actions">
          <button className="btn btn--ghost" onClick={onCancel}>Cancel</button>
          <button className={`btn ${confirmClass}`} onClick={onConfirm} autoFocus>{confirmLabel}</button>
        </div>
      </div>
    </div>
  );
}
