import { useRef, useState } from 'react';
import { followJob } from './ai';

// Background jobs (transcription, minutes) being followed by this page, per
// meeting: { [meetingId]: { transcribe?: {...}, mom?: {...} } }, each with the
// job id, stage, step/total and, for minutes, the text written so far. The
// jobs run on the server, so leaving the page or reloading loses nothing; a
// page that opens the meeting again re-attaches with follow().
export default function useJobs(onEvent) {
  const [jobs, setJobs] = useState({});
  const following = useRef(new Map()); // jobId -> promise
  const onEventRef = useRef(onEvent);
  onEventRef.current = onEvent;

  const patch = (meetingId, kind, jobId, values) =>
    setJobs((prev) => {
      const cur = prev[meetingId]?.[kind];
      if (cur && cur.jobId !== jobId) return prev; // a newer job took its place
      return { ...prev, [meetingId]: { ...prev[meetingId], [kind]: { ...cur, jobId, ...values } } };
    });

  const clear = (meetingId, kind, jobId) =>
    setJobs((prev) => {
      if (prev[meetingId]?.[kind]?.jobId !== jobId) return prev;
      const rest = { ...prev[meetingId] };
      delete rest[kind];
      return { ...prev, [meetingId]: rest };
    });

  // Resolves when the job is done; rejects with its error.
  const follow = (jobId, meetingId, kind) => {
    if (following.current.has(jobId)) return following.current.get(jobId);
    setJobs((prev) => ({
      ...prev,
      [meetingId]: { ...prev[meetingId], [kind]: { jobId, stage: 'Starting…', text: '' } }
    }));
    let text = '';
    const promise = followJob(jobId, (e) => {
      if (e.type === 'progress') {
        patch(meetingId, kind, jobId, {
          stage: e.stage,
          ...(e.step != null ? { step: e.step } : {}),
          ...(e.total != null ? { total: e.total } : {})
        });
      } else if (e.type === 'token') {
        text += e.text;
        patch(meetingId, kind, jobId, { text });
      } else if (e.type === 'mom') {
        patch(meetingId, kind, jobId, { saved: true });
      }
      if (onEventRef.current) onEventRef.current(meetingId, kind, e);
    }).finally(() => {
      following.current.delete(jobId);
      clear(meetingId, kind, jobId);
    });
    following.current.set(jobId, promise);
    return promise;
  };

  return { jobs, follow, isFollowing: (jobId) => following.current.has(jobId) };
}
