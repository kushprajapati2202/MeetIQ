import React, { useState } from 'react';
import { Lock } from './Icons';

// Shown when the server runs with SMARTMOM_TOKEN and this browser hasn't signed in.
export default function SignIn({ onSignedIn }) {
  const [token, setToken] = useState('');
  const [error, setError] = useState('');
  const [busy, setBusy] = useState(false);

  const submit = async (e) => {
    e.preventDefault();
    setBusy(true);
    setError('');
    try {
      const res = await fetch('/api/auth/login', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ token })
      });
      if (!res.ok) throw new Error((await res.json().catch(() => ({}))).detail || 'Sign-in failed');
      onSignedIn();
    } catch (err) {
      setError(err.message);
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="signin">
      <form className="dialog" onSubmit={submit}>
        <div className="dialog__icon" style={{ background: 'var(--accent-soft)', color: 'var(--accent)' }}>
          <Lock size={21} />
        </div>
        <h3>Sign in to SmartMOM</h3>
        <p>This server is protected. Enter the access token it was started with (SMARTMOM_TOKEN).</p>
        <input className="field" type="password" autoFocus value={token} placeholder="Access token"
          onChange={(e) => setToken(e.target.value)} style={{ marginTop: 16 }} aria-label="Access token" />
        {error && <p style={{ color: 'var(--danger)', marginTop: 8 }}>{error}</p>}
        <div className="dialog__actions">
          <button className="btn btn--primary" type="submit" disabled={!token.trim() || busy}>
            {busy ? <span className="spinner" /> : null}
            Sign in
          </button>
        </div>
      </form>
    </div>
  );
}
