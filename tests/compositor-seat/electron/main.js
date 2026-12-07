const { app, BrowserWindow, ipcMain } = require('electron');
const fs = require('node:fs');
const path = require('node:path');

app.whenReady().then(async () => {
  const observations = new Map();
  const output = process.env.ELECTRON_TEST_EVENTS;
  ipcMain.on('editor-observation', (event, state) => {
    const owner = observations.get(event.sender);
    if (owner?.log && event.senderFrame === owner.win.webContents.mainFrame) {
      fs.appendFileSync(owner.log, JSON.stringify(state) + '\n', { mode: 0o600 });
    }
  });
  async function openWindow(title, page, log) {
    const win = new BrowserWindow({
      width: 500, height: 420, title,
      webPreferences: { sandbox: true, contextIsolation: true, preload: path.join(__dirname, 'preload.js') }
    });
    observations.set(win.webContents, { win, log });
    await win.loadFile(path.join(__dirname, page));
  }
  if (process.env.COMPOSITOR_ELECTRON_SIBLING === '1') {
    await openWindow('Private memo', 'sibling.html', output && output + '-sibling');
  }
  await openWindow('Electron window', 'editor.html', output);
}).catch(error => {
  console.error(error);
  app.exit(1);
});
