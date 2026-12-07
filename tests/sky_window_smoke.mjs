import assert from 'node:assert/strict';
import { execFileSync } from 'node:child_process';
import { access, readFile, stat } from 'node:fs/promises';
import { fileURLToPath } from 'node:url';
import path from 'node:path';

const lab = process.argv[2];
assert.equal(path.resolve(process.env.XDG_RUNTIME_DIR), path.join(lab, 'runtime'));
assert.ok(['wayland-desktop-control', 'wayland-kde-lab'].includes(process.env.WAYLAND_DISPLAY));
const pkg = process.env.DESKTOP_CONTROL_SKY_PACKAGE ?? '/usr/lib/chatgpt/resources/cua_node/lib/node_modules/@oai/sky';
const { create_client } = await import(`${pkg}/dist/project/cua/sky_js/src/create_client.js`);
process.env.OAI_SKY_LINUX_BIN ??= fileURLToPath(new URL('../integrations/sky-wayland', import.meta.url));
process.env.DESKTOP_CONTROL_SKY_CONSENT = 'window';
const sdk = create_client({ target: 'linux', mouse_size_px: 0 });
const windows = await sdk.list_windows();
assert.equal(windows.length, 1);
const [window] = windows;
const delay = ms => new Promise(resolve => setTimeout(resolve, ms));
const start = Date.now();
while (!(await access(path.join(lab, 'go')).then(() => true, () => false))) {
    if (Date.now() - start > 40000) throw new Error('Foreground operator missing');
    await delay(100);
}
const point = { x: Math.floor(window.width / 2), y: Math.floor(window.height / 2) };
await assert.rejects(sdk.click({ ...point, window }), /fresh screenshot/);
await assert.rejects(sdk.type_text({ text: 'bad', window }), /successful click/);
await assert.rejects(sdk.click({ ...point, window: { ...window, id: window.id + 1 } }), /handle/);
await assert.rejects(sdk.click({ ...point, window, click_count: 2 }), /arguments/);
await assert.rejects(sdk.type_text({ text: 'unscoped' }), /arguments/);
await assert.rejects(sdk.move({ ...point }), /Unsupported operation/);
const paths = [];
async function getFrame() {
    const [frame] = await sdk.get_screenshot();
    assert.equal(frame.data_url.startsWith('data:image/jpeg;'), true);
    assert.equal(frame.bytes[0], 0xff);
    assert.equal(frame.bytes[1], 0xd8);
    for (const p of [frame.filepath, path.dirname(frame.filepath)]) {
        assert.equal((await stat(p)).mode & 0o077, 0);
    }
    paths.push(frame.filepath);
}
for (let attempt = 0; ; attempt++) {
    await getFrame();
    try {
        await sdk.click({ ...point, window });
        break;
    } catch (e) {
        if (attempt >= 3 || !String(e).includes('frame changed')) throw e;
    }
}
await sdk.type_text({ window, text: 'venue confirmed for fridaz' });
await sdk.press_key({ window, key: 'BackSpace' });
await sdk.type_text({ window, text: 'y' });
await getFrame();
assert.equal(await readFile(path.join(lab, 'target-text'), 'utf8'), 'venue confirmed for friday');
execFileSync('/usr/bin/python3', ['-c', 'from desktop_control.window_access import stop_window; stop_window()']);
await assert.rejects(sdk.get_screenshot(), /ended/);
await assert.rejects(sdk.type_text({ window, text: 'after stop' }), /ended/);
for (const p of paths) await assert.rejects(access(p), { code: 'ENOENT' });
console.log('PASS: installed Sky SDK selected-window JPEG, click, type, editing key, wrong handle, Stop and cached file cleanup');
