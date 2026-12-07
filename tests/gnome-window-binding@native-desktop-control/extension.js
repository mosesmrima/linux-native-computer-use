import Gio from 'gi://Gio';
import GLib from 'gi://GLib';
import Meta from 'gi://Meta';
import {Extension} from 'resource:///org/gnome/shell/extensions/extension.js';
import * as Main from 'resource:///org/gnome/shell/ui/main.js';

const interfaceXml = `<node>
  <interface name="org.example.NativeDesktopControl.WindowBindingLab">
    <method name="FocusedProcess">
      <arg name="pid" type="u" direction="out"/>
    </method>
    <method name="FocusOnlyWindowOfProcess">
      <arg name="pid" type="u" direction="in"/>
    </method>
    <method name="PlaceOnlyWindowOfProcess">
      <arg name="pid" type="u" direction="in"/>
      <arg name="x" type="i" direction="in"/>
      <arg name="y" type="i" direction="in"/>
      <arg name="width" type="i" direction="in"/>
      <arg name="height" type="i" direction="in"/>
    </method>
    <method name="PlaceNamedWindowOfProcess">
      <arg name="pid" type="u" direction="in"/>
      <arg name="title" type="s" direction="in"/>
      <arg name="x" type="i" direction="in"/>
      <arg name="y" type="i" direction="in"/>
      <arg name="width" type="i" direction="in"/>
      <arg name="height" type="i" direction="in"/>
    </method>
    <method name="GetProcessWindowGeometry">
      <arg name="pid" type="u" direction="in"/>
      <arg name="title" type="s" direction="in"/>
      <arg name="x" type="i" direction="out"/>
      <arg name="y" type="i" direction="out"/>
      <arg name="width" type="i" direction="out"/>
      <arg name="height" type="i" direction="out"/>
    </method>
    <method name="LookupGtkWindow">
      <arg name="gtk_owner" type="s" direction="in"/>
      <arg name="gtk_path" type="o" direction="in"/>
      <arg name="compositor_id" type="t" direction="out"/>
      <arg name="process_id" type="u" direction="out"/>
      <arg name="focused" type="b" direction="out"/>
    </method>
    <method name="FocusGtkWindow">
      <arg name="gtk_owner" type="s" direction="in"/>
      <arg name="gtk_path" type="o" direction="in"/>
    </method>
  </interface>
</node>`;

export default class WindowBindingLab extends Extension {
    enable() {
        if ((GLib.getenv('DESKTOP_CONTROL_TEST_WINDOW_BINDING') !== '1' &&
             GLib.getenv('DESKTOP_CONTROL_TEST_CODEX_WINDOW') !== '1' &&
             !GLib.getenv('DESKTOP_CONTROL_TEST_FEATHERPAD')) ||
            GLib.getenv('WAYLAND_DISPLAY') !== 'wayland-desktop-control')
            throw new Error('Window binding requires the private compositor test');
        this._dbus = Gio.DBusExportedObject.wrapJSObject(interfaceXml, this);
        this._dbus.export(Gio.DBus.session, '/org/example/NativeDesktopControl/WindowBindingLab');
    }

    disable() {
        this._dbus?.unexport();
        this._dbus = null;
    }

    _window(owner, path) {
        const windows = global.get_window_actors()
            .map(actor => actor.meta_window)
            .filter(window => window.get_gtk_unique_bus_name() === owner &&
                window.get_gtk_window_object_path() === path);
        if (windows.length !== 1)
            throw new Error('No unique compositor window for the GTK reference');
        return windows[0];
    }

    LookupGtkWindow(owner, path) {
        const window = this._window(owner, path);
        return [window.get_id(), window.get_pid(), global.display.focus_window === window];
    }

    FocusedProcess() {
        return Math.max(0, global.display.focus_window?.get_pid() ?? 0);
    }

    FocusOnlyWindowOfProcess(pid) {
        const windows = global.get_window_actors().map(actor => actor.meta_window)
            .filter(window => window.get_pid() === pid && !window.skip_taskbar);
        if (windows.length !== 1)
            throw new Error('Expected a single mapped lab application window');
        Main.overview.hide();
        if (GLib.getenv('DESKTOP_CONTROL_RECORD_TURN'))
            windows[0].maximize(Meta.MaximizeFlags.BOTH);
        Main.activateWindow(windows[0]);
    }

    PlaceOnlyWindowOfProcess(pid, x, y, width, height) {
        this.PlaceNamedWindowOfProcess(pid, '', x, y, width, height);
    }

    _processWindow(pid, title) {
        const windows = global.get_window_actors().map(actor => actor.meta_window)
            .filter(window => window.get_pid() === pid && !window.skip_taskbar &&
                (!title || window.get_title() === title));
        if (windows.length !== 1)
            throw new Error('Expected a single mapped lab window for placement');
        return windows[0];
    }

    GetProcessWindowGeometry(pid, title) {
        const {x, y, width, height} = this._processWindow(pid, title).get_frame_rect();
        return [x, y, width, height];
    }

    PlaceNamedWindowOfProcess(pid, title, x, y, width, height) {
        const window = this._processWindow(pid, title);
        Main.overview.hide();
        window.unmaximize(Meta.MaximizeFlags.BOTH);
        window.move_resize_frame(true, x, y, width, height);
        if (title)
            window.raise();
    }

    FocusGtkWindow(owner, path) {
        Main.activateWindow(this._window(owner, path));
    }
}
