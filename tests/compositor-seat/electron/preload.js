// Read-only evidence from this fixture. No renderer API receives test input.
const { ipcRenderer } = require('electron');

window.addEventListener('DOMContentLoaded', () => {
  const draft = document.getElementById('draft');
  const confirmation = document.getElementById('confirmation');
  function record(kind, field, trusted, position = {}) {
    ipcRenderer.send('editor-observation', {
      kind, field, trusted, ...position, time: Date.now(), draft: draft.value, confirmation: confirmation.value
    });
  }
  for (const kind of ['pointerdown', 'input']) {
    document.addEventListener(kind, event => {
      const position = kind === 'pointerdown' ? { x: event.clientX, y: event.clientY } : {};
      record(kind, event.target.id, event.isTrusted, position);
    });
  }
  // Wait for autofocus after the browser's first layout.
  function ready() {
    if (document.title !== 'Private memo' && document.activeElement !== draft) {
      requestAnimationFrame(ready);
      return;
    }
    record('ready', document.activeElement?.id || '', true);
  }
  ready();
});
