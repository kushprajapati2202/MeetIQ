import React, { useState } from 'react';

export default function MeetingModal({ isOpen, onClose, onSubmit }) {
  const [title, setTitle] = useState('');
  const [clientName, setClientName] = useState('');
  const [projectName, setProjectName] = useState('');
  const [meetingDate, setMeetingDate] = useState(new Date().toISOString().split('T')[0]);
  const [description, setDescription] = useState('');
  const [participantsText, setParticipantsText] = useState('John, Sarah, Kush, Kruti');

  if (!isOpen) return null;

  const handleSubmit = (e) => {
    e.preventDefault();
    if (!title.trim()) return;

    const participants = participantsText
      .split(',')
      .map(p => p.trim())
      .filter(p => p.length > 0)
      .map(name => ({ name }));

    onSubmit({
      title,
      client_name: clientName,
      project_name: projectName,
      meeting_date: meetingDate,
      description,
      participants
    });

    // Reset
    setTitle('');
    setClientName('');
    setProjectName('');
  };

  return (
    <div className="modal-overlay">
      <div className="modal-content">
        <h2 style={{ fontFamily: 'var(--font-heading)', marginBottom: '1.2rem' }}>New Meeting Setup</h2>
        <form onSubmit={handleSubmit} style={{ display: 'flex', flexDirection: 'column', gap: '1rem' }}>
          <div>
            <label style={{ fontSize: '0.85rem', color: 'var(--text-muted)', display: 'block', marginBottom: '4px' }}>
              Meeting Title *
            </label>
            <input 
              type="text" 
              className="input-field"
              placeholder="e.g. Policy AI Mapping Discussion"
              value={title}
              onChange={(e) => setTitle(e.target.value)}
              required
            />
          </div>

          <div style={{ display: 'grid', gridTemplateColumns: '1fr 1fr', gap: '1rem' }}>
            <div>
              <label style={{ fontSize: '0.85rem', color: 'var(--text-muted)', display: 'block', marginBottom: '4px' }}>
                Client / Company
              </label>
              <input 
                type="text" 
                className="input-field"
                placeholder="e.g. ABC Corporation"
                value={clientName}
                onChange={(e) => setClientName(e.target.value)}
              />
            </div>
            <div>
              <label style={{ fontSize: '0.85rem', color: 'var(--text-muted)', display: 'block', marginBottom: '4px' }}>
                Project / Feature ID
              </label>
              <input 
                type="text" 
                className="input-field"
                placeholder="e.g. AI-455"
                value={projectName}
                onChange={(e) => setProjectName(e.target.value)}
              />
            </div>
          </div>

          <div style={{ display: 'grid', gridTemplateColumns: '1fr 1fr', gap: '1rem' }}>
            <div>
              <label style={{ fontSize: '0.85rem', color: 'var(--text-muted)', display: 'block', marginBottom: '4px' }}>
                Meeting Date
              </label>
              <input 
                type="date" 
                className="input-field"
                value={meetingDate}
                onChange={(e) => setMeetingDate(e.target.value)}
              />
            </div>
            <div>
              <label style={{ fontSize: '0.85rem', color: 'var(--text-muted)', display: 'block', marginBottom: '4px' }}>
                Participants (comma separated)
              </label>
              <input 
                type="text" 
                className="input-field"
                placeholder="John, Sarah, Kush"
                value={participantsText}
                onChange={(e) => setParticipantsText(e.target.value)}
              />
            </div>
          </div>

          <div>
            <label style={{ fontSize: '0.85rem', color: 'var(--text-muted)', display: 'block', marginBottom: '4px' }}>
              Description / Notes (Optional)
            </label>
            <textarea 
              className="input-field"
              rows="3"
              placeholder="Brief agenda or objective of the meeting..."
              value={description}
              onChange={(e) => setDescription(e.target.value)}
            />
          </div>

          <div style={{ display: 'flex', justifyContent: 'flex-end', gap: '10px', marginTop: '1rem' }}>
            <button type="button" className="btn-secondary" onClick={onClose}>
              Cancel
            </button>
            <button type="submit" className="btn-primary">
              Create & Proceed to Record
            </button>
          </div>
        </form>
      </div>
    </div>
  );
}
