import { fileURLToPath } from 'node:url';

const pkg = process.env.DESKTOP_CONTROL_SKY_PACKAGE
  ?? '/usr/lib/chatgpt/resources/cua_node/lib/node_modules/@oai/sky';
const { create_client } = await import(`${pkg}/dist/project/cua/sky_js/src/create_client.js`);
process.env.OAI_SKY_LINUX_BIN ??= fileURLToPath(new URL('../integrations/sky-wayland', import.meta.url));
const sky = create_client({ target: 'linux', mouse_size_px: 0 });
const apps = await sky.list_apps();
if (!apps.some(app => app.id === 'org.gnome.Calculator.desktop')) {
  throw new Error('The bundled Sky client did not receive the installed Calculator');
}

const [frame] = await sky.get_screenshot();
if (frame.bytes[0] !== 0xff || frame.bytes[1] !== 0xd8 || frame.bytes.length < 1024) {
  throw new Error('The bundled Sky client did not receive a JPEG');
}
console.log(`PASS: bundled Sky client received ${apps.length} app entries and a live PipeWire JPEG`);

if (process.env.DESKTOP_CONTROL_TEST_FOCUS_PID !== undefined) {
  for (const key of ['7', 'plus', '5', 'Return']) {
    await sky.press_key({ key });
  }
  console.log('PASS: bundled Sky client sent four keys through the retained native grant');
}
