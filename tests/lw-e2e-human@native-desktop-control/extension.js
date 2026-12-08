// The human's hands in tests/e2e_wayland.sh: switch windows, find a window's frame and click a point.
// A headless GNOME Shell has no input devices, so a person's click in the portal's Share Screen dialog
// (which exposes no usable accessibility action) and a window switch can only be simulated here.
// It refuses to load anywhere but that private, disposable test desktop.
import Clutter from 'gi://Clutter';
import Gio from 'gi://Gio';
import GLib from 'gi://GLib';
import {Extension} from 'resource:///org/gnome/shell/extensions/extension.js';
import * as Main from 'resource:///org/gnome/shell/ui/main.js';

const interfaceXml = `<node>
  <interface name="org.example.NativeDesktopControl.E2eHuman">
    <method name="FocusedProcess">
      <arg name="pid" type="u" direction="out"/>
    </method>
    <method name="FocusWindowOfProcess">
      <arg name="pid" type="u" direction="in"/>
      <arg name="title" type="s" direction="in"/>
    </method>
    <method name="FocusNothing"/>
    <method name="FrameRect">
      <arg name="pid" type="u" direction="in"/>
      <arg name="title" type="s" direction="in"/>
      <arg name="x" type="i" direction="out"/>
      <arg name="y" type="i" direction="out"/>
      <arg name="width" type="i" direction="out"/>
      <arg name="height" type="i" direction="out"/>
    </method>
    <method name="Key">
      <arg name="keyval" type="u" direction="in"/>
    </method>
    <method name="Click">
      <arg name="x" type="d" direction="in"/>
      <arg name="y" type="d" direction="in"/>
    </method>
  </interface>
</node>`;

export default class E2eHuman extends Extension {
    enable() {
        if (GLib.getenv('LW_WAYLAND_INNER') !== '1' ||
            GLib.getenv('WAYLAND_DISPLAY') !== 'wayland-desktop-control')
            throw new Error('lw-e2e-human runs only in the private tests/e2e_wayland.sh desktop');
        const seat = Clutter.get_default_backend().get_default_seat();
        this._pointer = seat.create_virtual_device(Clutter.InputDeviceType.POINTER_DEVICE);
        // A keyboard on the seat, as on any real desktop: GTK marks a window active only with keyboard focus.
        this._keyboard = seat.create_virtual_device(Clutter.InputDeviceType.KEYBOARD_DEVICE);
        this._dbus = Gio.DBusExportedObject.wrapJSObject(interfaceXml, this);
        this._dbus.export(Gio.DBus.session, '/org/example/NativeDesktopControl/E2eHuman');
    }

    disable() {
        this._dbus?.unexport();
        this._dbus = null;
        this._pointer = null;
        this._keyboard = null;
    }

    _window(pid, title) {
        const every = global.get_window_actors().map(actor => actor.meta_window);
        const owned = every.filter(window => window.get_pid() === pid);
        // GNOME 48 connects xdg-desktop-portal-gnome through the compositor itself, so its dialogs
        // report gnome-shell's process ID; pid 0 asks for the uniquely titled window of any process.
        const pool = pid === 0 ? every : owned;
        const titled = pool.filter(window => window.get_title() === title);
        const windows = title ? titled : pool;
        if (windows.length !== 1) {
            const all = global.get_window_actors().map(actor => actor.meta_window)
                .map(window => `${window.get_pid()}:${window.get_title()}`);
            throw new Error(`Expected one window of process ${pid} titled "${title}"; windows: ${all}`);
        }
        return windows[0];
    }

    FocusedProcess() {
        return Math.max(0, global.display.focus_window?.get_pid() ?? 0);
    }

    FocusWindowOfProcess(pid, title) {
        Main.overview.hide();
        Main.activateWindow(this._window(pid, title));
    }

    FocusNothing() {
        // As when the person clicks the empty desktop: no window keeps the keyboard focus.
        global.display.unset_input_focus(global.get_current_time());
    }

    FrameRect(pid, title) {
        const {x, y, width, height} = this._window(pid, title).get_frame_rect();
        return [x, y, width, height];
    }

    Key(keyval) {
        const now = GLib.get_monotonic_time();
        this._keyboard.notify_keyval(now, keyval, Clutter.KeyState.PRESSED);
        this._keyboard.notify_keyval(now + 20000, keyval, Clutter.KeyState.RELEASED);
    }

    Click(x, y) {
        // Move, press and release in separate main-loop turns, as a real pointer would.
        const pointer = this._pointer;
        pointer.notify_absolute_motion(GLib.get_monotonic_time(), x, y);
        GLib.timeout_add(GLib.PRIORITY_DEFAULT, 50, () => {
            pointer.notify_button(GLib.get_monotonic_time(), Clutter.BUTTON_PRIMARY, Clutter.ButtonState.PRESSED);
            GLib.timeout_add(GLib.PRIORITY_DEFAULT, 80, () => {
                pointer.notify_button(GLib.get_monotonic_time(), Clutter.BUTTON_PRIMARY,
                    Clutter.ButtonState.RELEASED);
                return GLib.SOURCE_REMOVE;
            });
            return GLib.SOURCE_REMOVE;
        });
    }
}
