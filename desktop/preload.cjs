'use strict';

const { contextBridge, ipcRenderer } = require('electron');

// Lets the frontend tell it is running in the desktop shell, so it can drop the
// "turn on Share system audio" instructions that only apply in a browser.
contextBridge.exposeInMainWorld('smartmom', {
  isDesktop: true,
  platform: process.platform,
  // System audio is captured via loopback, which is Windows-only for now.
  hasSystemAudio: process.platform === 'win32',
  // The system-wide Rio shortcut (Ctrl+Shift+Space). Returns an unsubscribe function.
  // Rio's state for the tray tooltip (and to show the window when it wakes).
  rioState: (state) => ipcRenderer.send('rio:state', state),
  onRioShortcut: (callback) => {
    const listener = () => callback();
    ipcRenderer.on('rio:push-to-talk', listener);
    return () => ipcRenderer.removeListener('rio:push-to-talk', listener);
  }
});
