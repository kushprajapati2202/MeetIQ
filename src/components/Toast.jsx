import React from 'react';
import { CheckCircle, Alert, Info, Bell, X } from './Icons';

const ICONS = {
  success: CheckCircle,
  error: Alert,
  warning: Bell,
  info: Info
};

export default function Toast({ toast, onClose }) {
  if (!toast || !toast.message) return null;

  const type = toast.type || 'info';
  const Icon = ICONS[type] || Info;

  return (
    <div className={`toast toast--${type}`} role="status" aria-live="polite">
      <span className="toast__icon">
        <Icon size={14} />
      </span>
      <span className="toast__msg">{toast.message}</span>
      {toast.action && (
        <button className="btn btn--ghost btn--sm" onClick={() => {
          toast.action.onClick();
          onClose();
        }}>
          {toast.action.label}
        </button>
      )}
      <button className="icon-btn" style={{ width: 24, height: 24 }} onClick={onClose} aria-label="Dismiss">
        <X size={14} />
      </button>
    </div>
  );
}
