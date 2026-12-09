import React, { useState } from 'react';
import TranscriptViewer from './TranscriptViewer';
import MOMEditor from './MOMEditor';
import AudioPlayer from './AudioPlayer';
import InsightsBar from './InsightsBar';
import ActionItemsPanel from './ActionItems';
import MeetingChat from './MeetingChat';
import SlidesPanel from './SlidesPanel';
import PeopleInput from './PeopleInput';
import { jsonFetch } from '../lib/ai';
import { FileText, ListChecks, MessageSquare, Image, Alert, Edit, Save } from './Icons';

// Who took part: host, participants and people recognised by voice, with the
// participants editable (names from the Voices library are suggested).
function PeopleRow({ meeting, onUpdated, showToast }) {
  const [editing, setEditing] = useState(false);
  const [draft, setDraft] = useState('');

  const save = async () => {
    try {
      const updated = await jsonFetch(`/api/meetings/${meeting.id}`, {
        method: 'PATCH',
        body: JSON.stringify({ participants: draft.replace(/,\s*$/, '') })
      });
      onUpdated(updated);
      setEditing(false);
    } catch (err) {
      showToast(err.message, 'error');
    }
  };

  const people = meeting.people || [];
  return (
    <div className="people-row">
      <span className="subtle">People</span>
      {editing ? (
        <>
          <PeopleInput value={draft} onChange={setDraft} autoFocus placeholder="Priya, Manny, …"
            onKeyDown={(e) => {
              if (e.key === 'Enter') save();
              if (e.key === 'Escape') setEditing(false);
            }} />
          <button className="btn btn--primary btn--sm" onClick={save}><Save size={13} /> Save</button>
          <button className="btn btn--ghost btn--sm" onClick={() => setEditing(false)}>Cancel</button>
        </>
      ) : (
        <>
          {people.length === 0
            ? <span className="subtle">Nobody named yet</span>
            : people.map((p) => (
              <span key={p} className="chip" title={p === meeting.host_name ? 'Recorded the meeting' : undefined}>
                {p}{p === meeting.host_name ? ' (host)' : ''}
              </span>
            ))}
          <button className="btn btn--quiet btn--sm btn--icon" aria-label="Edit participants" title="Edit participants"
            onClick={() => {
              setDraft(meeting.participants ? `${meeting.participants}, ` : '');
              setEditing(true);
            }}>
            <Edit size={13} />
          </button>
        </>
      )}
    </div>
  );
}

export default function MeetingDetails({
  meeting, recordingInfo, transcript, mom, setMom, actionItems, setActionItems, insights, notes,
  playbackTime, setPlaybackTime, audioSeek, seekTo, sidePanel, setSidePanel,
  momJob, transcribeJob, interruptedJob, templates, template, setTemplate, selectedModel,
  features = { ai: true },
  onGenerateTranscript, onRegenerateMom, onRename, onRegenerateInsights, isRegeneratingInsights,
  onCleanup, onRevertCleanup, cleanup, onOpenGlossary, onApprove, onSaveMarkdown, onExport, onCompose,
  onMeetingUpdated, onOpenMeeting, onActionCountChanged, showToast
}) {
  const meetingId = meeting.id;
  const momSaved = momJob && momJob.saved;

  return (
    <div className="rise">
      {recordingInfo && (
        <AudioPlayer
          audioUrl={`/archive_meetings/${meetingId}/audio_extracted.wav`}
          downloadUrl={`/api/meetings/${meetingId}/recording/mp3`}
          seek={audioSeek}
          onTimeUpdate={(t) => setPlaybackTime(t)}
        />
      )}

      {features.ai && <InsightsBar
        insights={insights}
        meetingTitle={meeting.title}
        playbackTime={playbackTime}
        onJumpToTime={seekTo}
        onRename={onRename}
        onRegenerate={onRegenerateInsights}
        isRegenerating={isRegeneratingInsights}
      />}

      <PeopleRow meeting={meeting} onUpdated={onMeetingUpdated} showToast={showToast} />

      {interruptedJob && !momJob && !transcribeJob && (
        <div className="job-banner" role="status">
          <Alert size={15} />
          <span className="grow">
            {interruptedJob.kind === 'mom' ? 'Writing the minutes' : 'Transcription'} was interrupted
            ({interruptedJob.error || 'it stopped before finishing'}).
          </span>
          <button className="btn btn--ghost btn--sm"
            onClick={interruptedJob.kind === 'mom' ? onRegenerateMom : onGenerateTranscript}>
            Run it again
          </button>
        </div>
      )}

      {transcribeJob && (
        <div className="progress-strip" style={{ marginBottom: 14 }}>
          <span className="spinner" />
          {transcribeJob.stage || 'Transcribing'}…
          <span className="subtle">· runs on the server, you can leave this page</span>
        </div>
      )}

      {momSaved && (
        <div className="progress-strip" style={{ marginBottom: 14 }}>
          <span className="spinner" />
          Minutes saved · {momJob.stage}…
        </div>
      )}

      <div className={features.ai ? 'split' : ''}>
        <TranscriptViewer
          transcript={transcript}
          onGenerateTranscript={onGenerateTranscript}
          isGenerating={Boolean(transcribeJob)}
          playbackTime={playbackTime}
          onJumpToTime={seekTo}
          showToast={showToast}
          onCleanup={features.ai ? onCleanup : null}
          onRevertCleanup={onRevertCleanup}
          cleanup={cleanup}
          onOpenGlossary={onOpenGlossary}
          notes={notes}
          hostName={meeting.host_name}
        />

        {features.ai && <div className="stack gap-10">
          <div className="segmented panel-tabs" role="tablist">
            {[
              ['minutes', FileText, 'Minutes'],
              ['actions', ListChecks, `Actions${actionItems.length ? ` · ${actionItems.filter((i) => i.status !== 'done').length}` : ''}`],
              ['chat', MessageSquare, 'Ask'],
              ['screens', Image, 'Screens']
            ].map(([key, Icon, label]) => (
              <button key={key} role="tab" aria-selected={sidePanel === key}
                className={sidePanel === key ? 'is-active' : ''} onClick={() => setSidePanel(key)}>
                <Icon size={13} />
                {label}
              </button>
            ))}
          </div>

          {sidePanel === 'minutes' && (
            <MOMEditor
              mom={mom}
              meeting={meeting}
              onApprove={onApprove}
              onSaveMarkdown={onSaveMarkdown}
              onExport={onExport}
              onJumpToTime={seekTo}
              onRegenerateMom={onRegenerateMom}
              isGeneratingMom={Boolean(momJob || transcribeJob)}
              streaming={momJob && !momJob.saved ? momJob : null}
              onCompose={onCompose}
              templates={templates}
              template={template}
              onTemplateChange={setTemplate}
              onRestored={(restored) => {
                setMom(restored);
                jsonFetch(`/api/meetings/${meetingId}/action-items`).then(setActionItems).catch(() => {});
              }}
              showToast={showToast}
            />
          )}
          {sidePanel === 'actions' && (
            <ActionItemsPanel
              meetingId={meetingId}
              items={actionItems}
              setItems={(update) => {
                setActionItems(update);
                onActionCountChanged();
              }}
              hasMom={Boolean(mom)}
              model={selectedModel}
              onJumpToTime={seekTo}
              onOpenMeeting={onOpenMeeting}
              showToast={showToast}
            />
          )}
          {sidePanel === 'chat' && (
            <MeetingChat
              meetingId={meetingId}
              model={selectedModel}
              hasTranscript={transcript.length > 0}
              onJumpToTime={seekTo}
              showToast={showToast}
            />
          )}
          {sidePanel === 'screens' && (
            <SlidesPanel meetingId={meetingId} onJumpToTime={seekTo} showToast={showToast} />
          )}
        </div>}
      </div>
    </div>
  );
}
