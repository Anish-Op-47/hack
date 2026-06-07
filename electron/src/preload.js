const { contextBridge, ipcRenderer } = require('electron');

contextBridge.exposeInMainWorld('electron', {
  toggleOverlay: () => ipcRenderer.send('toggle-overlay'),
  setClickThrough: (enabled) => ipcRenderer.send('set-click-through', enabled),
  onServerStatus: (callback) => {
    ipcRenderer.on('server-status', (_event, status) => callback(status));
  },
});
