import React, { useRef, useEffect } from 'react';
import { Volume, Download } from './Icons';

// `seek` is {time, key}: a new key seeks even when the time repeats (e.g.
// clicking the same chapter twice).
export default function AudioPlayer({ audioUrl, downloadUrl, seek, onTimeUpdate }) {
  const audioRef = useRef(null);

  useEffect(() => {
    if (seek && seek.time != null && audioRef.current) {
      audioRef.current.currentTime = seek.time;
      audioRef.current.play().catch(() => {});
    }
  }, [seek]);

  return (
    <div className="player">
      <span className="player__badge">
        <Volume size={16} />
        Playback
      </span>
      <audio
        ref={audioRef}
        src={audioUrl}
        controls
        onTimeUpdate={(e) => {
          if (onTimeUpdate) {
            onTimeUpdate(e.target.currentTime);
          }
        }}
      />
      {downloadUrl && (
        <a className="btn btn--ghost btn--sm" href={downloadUrl} download title="Download as MP3">
          <Download size={15} />
          MP3
        </a>
      )}
    </div>
  );
}
