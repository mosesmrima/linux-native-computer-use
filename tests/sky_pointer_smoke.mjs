import { access, readFile, writeFile } from 'node:fs/promises';
import { fileURLToPath } from 'node:url';
import assert from 'node:assert/strict';

const pkg = process.env.DESKTOP_CONTROL_SKY_PACKAGE
  ?? '/usr/lib/chatgpt/resources/cua_node/lib/node_modules/@oai/sky';
const { create_client } = await import(`${pkg}/dist/project/cua/sky_js/src/create_client.js`);
process.env.OAI_SKY_LINUX_BIN = fileURLToPath(new URL('../integrations/sky-wayland', import.meta.url));
const sky = create_client({ target: 'linux', mouse_size_px: 0 });
await sky.get_screenshot();
const start = { x: 260, y: 270 }, end = { x: 740, y: 540 };
// Wait until the compositor has returned pointer focus from its consent dialog.
const deadline = Date.now() + 4000;
for (;;) {
  await sky.move({ x: 255, y: 265 });
  const events = await readFile(process.argv[3], 'utf8').catch(() => '');
  if (events.split('\n').filter(Boolean).some(line => {
    const e = JSON.parse(line);
    return e.kind === 'motion' && e.x === 255 && e.y === 265;
  })) break;
  if (Date.now() >= deadline) throw new Error('Pointer focus did not reach the fixture');
  await sky.move({ x: 250, y: 260 });
}
// A monitor grant acts on the foreground seat. Explicitly focus the blank canvas
// before pressing Shift so the compositor delivers key-down to this application.
await sky.click({ x: 120, y: 180 });
const focusDeadline = Date.now() + 4000;
for (;;) {
  await sky.move({ x: 255, y: 265 });
  const events = (await readFile(process.argv[3], 'utf8')).trim().split('\n').map(JSON.parse);
  if (events.at(-1)?.active) break;
  if (Date.now() >= focusDeadline) throw new Error('Keyboard focus did not reach the fixture: ' + JSON.stringify(events.slice(-8)));
  await sky.move({ x: 250, y: 260 });
}
await sky.move({ x: 150, y: 200 });
const [frame] = await sky.get_screenshot();
await writeFile(process.argv[2], frame.bytes);
await assert.rejects(sky.drag({ path: [start, { x: -1, y: 300 }] }), /outside/);
await sky.drag({ path: [start, { x: 470, y: 350 }, end], key: 'Shift' });
await sky.click({ ...start, click_count: 2, duration: 25 });
for (const direction of ['down', 'left', 'up', 'right']) {
  await sky.scroll({ ...end, direction, pixels: 60 });
  const deadline = Date.now() + 2000;
  const count = ['down', 'left', 'up', 'right'].indexOf(direction) + 1;
  for (;;) {
    const events = (await readFile(process.argv[3], 'utf8')).trim().split('\n').map(JSON.parse);
    if (events.filter(e => e.kind === 'scroll' && (e.x || e.y)).length >= count) break;
    if (Date.now() >= deadline) throw new Error('Fixture did not acknowledge scrolling');
    await new Promise(resolve => setTimeout(resolve, 10));
  }
}

const barrier = process.env.DESKTOP_CONTROL_TEST_PARALLEL_LAB;
const marker = process.env.DESKTOP_CONTROL_TEST_MARKER;
if (barrier) {
  await writeFile(`${barrier}/${marker}.chord-ready`, '');
  const peer = marker === 'F8' ? 'F9' : 'F8';
  const deadline = Date.now() + 16000;
  while (!(await access(`${barrier}/${peer}.chord-ready`).then(() => true, () => false))) {
    if (Date.now() >= deadline) throw new Error('Peer did not reach the chord barrier');
    await new Promise(resolve => setTimeout(resolve, 10));
  }
}
await sky.press_key({ key: marker === 'F9' ? 'j+k+l' : 'a+s+d', duration: barrier ? 350 : 90 });
await sky.press_key({ key: 'plus' });
