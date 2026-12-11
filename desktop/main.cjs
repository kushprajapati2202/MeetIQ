'use strict';

const { app, BrowserWindow, session, desktopCapturer, screen, shell, globalShortcut, Tray, Menu, ipcMain, nativeImage } = require('electron');
const path = require('path');

/**
 * MeetIQ desktop shell.
 *
 * The whole reason this exists: a page running in a normal browser can never
 * skip the "Choose what to share" dialog or hide the sharing indicator — the
 * browser enforces both. Electron lets the main process answer the capture
 * request itself, so getDisplayMedia() in the renderer resolves straight to the
 * primary screen with system audio, with no dialog and no indicator.
 *
 * The renderer is the unmodified MeetIQ frontend, loaded over HTTP from the
 * Vite dev server (which proxies /api and /archive_meetings to FastAPI).
 */

// Where the frontend is being served. Override with MEETIQ_URL when the dev
// server runs on another host/port (e.g. a WSL IP instead of localhost).
// SMARTMOM_* are the names from before the app was called MeetIQ.
const APP_URL = process.env.MEETIQ_URL || process.env.SMARTMOM_URL || 'http://localhost:5173';

// 'loopback' captures the system audio render stream. Windows supports it;
// elsewhere we fall back to no system audio and let the microphone path carry.
const LOOPBACK_PLATFORMS = new Set(['win32']);
const canLoopback = LOOPBACK_PLATFORMS.has(process.platform);

let mainWindow = null;
let tray = null;
// Closing the window only hides it, so Rio keeps listening for "Hey Rio" from
// the tray whatever else is open. Quit from the tray menu.
let quitting = false;
// Started by Windows at login: stay in the tray instead of popping up.
const startHidden = process.argv.includes('--hidden');

function pickPrimaryScreen(sources) {
  if (sources.length === 0) return null;
  try {
    const primaryId = String(screen.getPrimaryDisplay().id);
    const match = sources.find((s) => String(s.display_id) === primaryId);
    if (match) return match;
  } catch (err) {
    console.warn('[meetiq] could not resolve the primary display:', err.message);
  }
  return sources[0];
}

function installCaptureHandlers(ses) {
  // Answer getDisplayMedia() without ever showing a picker.
  ses.setDisplayMediaRequestHandler(
    (request, callback) => {
      desktopCapturer
        // thumbnailSize 0x0 skips grabbing a bitmap of every display — we only
        // need the source id, so there is no reason to pay for the screenshots.
        .getSources({ types: ['screen'], thumbnailSize: { width: 0, height: 0 } })
        .then((sources) => {
          const source = pickPrimaryScreen(sources);
          if (!source) {
            console.error('[meetiq] no screen sources available');
            callback({});
            return;
          }
          console.log(
            `[meetiq] capturing "${source.name}"` +
              (canLoopback ? ' with system audio (loopback)' : ' (no system audio on this platform)')
          );
          callback(canLoopback ? { video: source, audio: 'loopback' } : { video: source });
        })
        .catch((err) => {
          console.error('[meetiq] desktopCapturer failed:', err);
          callback({});
        });
    },
    // Never hand off to the OS picker — that is the dialog we are removing.
    { useSystemPicker: false }
  );

  // Auto-grant only what MeetIQ actually uses, and deny the rest (geolocation,
  // USB, serial, notifications, …). The two handlers accept different permission
  // vocabularies, so they get their own sets — 'display-capture' is only ever
  // passed to the request handler, and clipboard access has to be allowed here or
  // the Copy transcript / Copy markdown buttons silently stop working.
  const REQUEST_ALLOWED = new Set([
    'media',
    'display-capture',
    'fullscreen',
    'clipboard-read',
    'clipboard-sanitized-write',
    'notifications' // Rio's timers
  ]);

  const CHECK_ALLOWED = new Set([
    'media',
    'fullscreen',
    'clipboard-read',
    'clipboard-sanitized-write',
    'notifications'
  ]);

  ses.setPermissionRequestHandler((webContents, permission, callback) => {
    callback(REQUEST_ALLOWED.has(permission));
  });

  ses.setPermissionCheckHandler((webContents, permission) => CHECK_ALLOWED.has(permission));
}

function createWindow() {
  mainWindow = new BrowserWindow({
    width: 1440,
    height: 940,
    minWidth: 960,
    minHeight: 640,
    backgroundColor: '#08080b',
    show: false,
    autoHideMenuBar: true,
    title: 'MeetIQ',
    webPreferences: {
      preload: path.join(__dirname, 'preload.cjs'),
      contextIsolation: true,
      nodeIntegration: false,
      // Rio listens while the window is hidden or behind other apps.
      backgroundThrottling: false,
      // Rio's microphone audio starts on launch, before anyone clicks.
      autoplayPolicy: 'no-user-gesture-required'
    }
  });

  // Keep MeetIQ out of every screen share and screenshot (Windows 10 2004+
  // and macOS): when you share your screen in Teams / Meet / Zoom, others
  // never see the recorder. MEETIQ_SHOW_IN_SHARE=1 turns this off.
  if ((process.env.MEETIQ_SHOW_IN_SHARE || process.env.SMARTMOM_SHOW_IN_SHARE) !== '1') mainWindow.setContentProtection(true);

  mainWindow.once('ready-to-show', () => {
    if (!startHidden) mainWindow.show();
  });

  mainWindow.on('close', (e) => {
    if (!quitting) {
      e.preventDefault();
      mainWindow.hide();
    }
  });

  mainWindow.webContents.on('did-fail-load', (_e, code, description) => {
    console.error(
      `[meetiq] could not load ${APP_URL} (${code} ${description}).\n` +
        '           Start the backend and `npm run dev` first, or set MEETIQ_URL.'
    );
  });

  // External links open in the real browser, not inside the app shell.
  mainWindow.webContents.setWindowOpenHandler(({ url }) => {
    if (!url.startsWith(APP_URL)) {
      shell.openExternal(url);
      return { action: 'deny' };
    }
    return { action: 'allow' };
  });

  mainWindow.loadURL(APP_URL);
  mainWindow.on('closed', () => {
    mainWindow = null;
  });
}

// Talk to Rio from anywhere, even while another app has focus.
const RIO_SHORTCUT = 'CommandOrControl+Shift+Space';

function registerRioShortcut() {
  const ok = globalShortcut.register(RIO_SHORTCUT, () => {
    if (!mainWindow) createWindow();
    if (mainWindow.isMinimized()) mainWindow.restore();
    mainWindow.show();
    mainWindow.focus();
    mainWindow.webContents.send('rio:push-to-talk');
  });
  if (!ok) console.warn(`[meetiq] ${RIO_SHORTCUT} is taken by another app; Rio's global shortcut is off.`);
}

function showWindow() {
  if (!mainWindow) createWindow();
  if (mainWindow.isMinimized()) mainWindow.restore();
  mainWindow.show();
  mainWindow.focus();
}

function createTray() {
  const icon = nativeImage.createFromPath(path.join(__dirname, 'tray.png'));
  tray = new Tray(icon);
  tray.setToolTip('MeetIQ · Rio');
  const menu = () => Menu.buildFromTemplate([
    { label: 'Open MeetIQ', click: showWindow },
    { label: 'Talk to Rio (Ctrl+Shift+Space)', click: () => { showWindow(); mainWindow.webContents.send('rio:push-to-talk'); } },
    { type: 'separator' },
    {
      label: 'Start with Windows',
      type: 'checkbox',
      checked: app.getLoginItemSettings().openAtLogin,
      click: (item) => app.setLoginItemSettings({ openAtLogin: item.checked, args: ['--hidden'] })
    },
    { type: 'separator' },
    { label: 'Quit', click: () => { quitting = true; app.quit(); } }
  ]);
  tray.setContextMenu(menu());
  tray.on('click', showWindow);
}

// The renderer reports Rio's state: shown in the tray tooltip, and when the
// wake word is heard with the window hidden, the window appears without
// taking focus from whatever you are typing in.
ipcMain.on('rio:state', (_e, state) => {
  const labels = { off: 'off', wake: 'waiting for “Hey Rio”', listening: 'listening', thinking: 'thinking', speaking: 'speaking' };
  tray?.setToolTip(`MeetIQ · Rio ${labels[state] || ''}`);
  if (state === 'listening' && mainWindow && !mainWindow.isVisible()) mainWindow.showInactive();
});

app.whenReady().then(() => {
  installCaptureHandlers(session.defaultSession);
  createWindow();
  createTray();
  registerRioShortcut();

  app.on('activate', () => {
    if (BrowserWindow.getAllWindows().length === 0) createWindow();
  });
});

app.on('before-quit', () => { quitting = true; });
app.on('will-quit', () => globalShortcut.unregisterAll());

// The window is hidden, not closed, so this only runs when quitting from the tray.
app.on('window-all-closed', () => {
  if (process.platform !== 'darwin') app.quit();
});
