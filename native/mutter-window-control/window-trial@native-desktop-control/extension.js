import Gio from 'gi://Gio';
import GLib from 'gi://GLib';
import Meta from 'gi://Meta';
import St from 'gi://St';
import Clutter from 'gi://Clutter';
import Trial from 'gi://WindowTrial';
import {Extension} from 'resource:///org/gnome/shell/extensions/extension.js';
import * as Main from 'resource:///org/gnome/shell/ui/main.js';
import * as ModalDialog from 'resource:///org/gnome/shell/ui/modalDialog.js';
import * as PanelMenu from 'resource:///org/gnome/shell/ui/panelMenu.js';
import * as PopupMenu from 'resource:///org/gnome/shell/ui/popupMenu.js';

const xml = `<node><interface name="org.example.Mutter.WindowControlTrial">
  <method name="Request"><arg type="b" direction="out"/></method>
  <method name="State"><arg type="s" direction="out"/></method>
  <method name="SemanticTarget"><arg type="s" direction="out"/><arg type="s" direction="out"/></method>
  <method name="AccessibleTarget"><arg type="s" direction="out"/><arg type="s" direction="out"/></method>
  <method name="WindowActions"><arg type="as" direction="out"/></method>
  <method name="ActivateWindowAction"><arg type="s" direction="in"/><arg type="b" direction="out"/></method>
  <method name="Capture"><arg type="a{sv}" direction="out"/></method>
  <method name="Click"><arg type="s" direction="in"/><arg type="i" direction="in"/><arg type="i" direction="in"/><arg type="b" direction="out"/></method>
  <method name="Scroll"><arg type="s" direction="in"/><arg type="i" direction="in"/><arg type="i" direction="in"/><arg type="d" direction="in"/><arg type="d" direction="in"/><arg type="b" direction="out"/></method>
  <method name="Drag"><arg type="s" direction="in"/><arg type="i" direction="in"/><arg type="i" direction="in"/><arg type="i" direction="in"/><arg type="i" direction="in"/><arg type="b" direction="out"/></method>
  <method name="Type"><arg type="s" direction="in"/><arg type="b" direction="out"/></method>
  <method name="UnicodeType"><arg type="s" direction="in"/><arg type="b" direction="out"/></method>
  <method name="Key"><arg type="s" direction="in"/><arg type="b" direction="out"/></method>
  <method name="Stop"/>
</interface></node>`;
function reply(invocation, type, ...values) {
    invocation.return_value(new GLib.Variant(type, values));
}
function request(bus, owner, path, iface, method, parameters, replyType, cancellable = null) {
    return new Promise((resolve, reject) => {
        bus.call(owner, path, iface, method, parameters, new GLib.VariantType(replyType),
            Gio.DBusCallFlags.NO_AUTO_START, 1200, cancellable, (connection, result) => {
                try {
                    resolve(connection.call_finish(result));
                } catch (error) {
                    reject(error);
                }
            });
    });
}
function windowActionCall([owner, path], method, parameters, replyType) {
    return request(Gio.DBus.session, owner, path, 'org.gtk.Actions', method, parameters, replyType);
}
async function openAccessibilityBus(cancellable) {
    const addressReply = await request(Gio.DBus.session, 'org.a11y.Bus', '/org/a11y/bus', 'org.a11y.Bus',
        'GetAddress', null, '(s)', cancellable);
    const [address] = addressReply.deepUnpack();
    if (!address.startsWith('unix:') || address.includes(';'))
        throw new Error('A local accessibility bus is required');
    const timer = GLib.timeout_add(GLib.PRIORITY_DEFAULT, 2000, () => {
        cancellable.cancel();
        return GLib.SOURCE_REMOVE;
    });
    try {
        return await new Promise((resolve, reject) => {
            const flags = Gio.DBusConnectionFlags.AUTHENTICATION_CLIENT | Gio.DBusConnectionFlags.MESSAGE_BUS_CONNECTION;
            Gio.DBusConnection.new_for_address(address, flags, null, cancellable, (_source, result) => {
                try {
                    const bus = Gio.DBusConnection.new_for_address_finish(result);
                    bus.set_exit_on_close(false);
                    resolve(bus);
                } catch (error) {
                    reject(error);
                }
            });
        });
    } finally {
        if (GLib.MainContext.default().find_source_by_id(timer))
            GLib.Source.remove(timer);
    }
}
const closedReplies = {
    State: ['(s)', 'closed'],
    SemanticTarget: ['(ss)', '', ''],
    AccessibleTarget: ['(ss)', '', ''],
    WindowActions: ['(as)', []],
    ActivateWindowAction: ['(b)', false],
    Capture: ['(a{sv})', {}],
    Click: ['(b)', false],
    Scroll: ['(b)', false],
    Drag: ['(b)', false],
    Type: ['(b)', false],
    Key: ['(b)', false],
    UnicodeType: ['(b)', false],
    Stop: ['()'],
};

export default class WindowTrial extends Extension {
    enable() {
        const privateTrial = GLib.getenv('NATIVE_WINDOW_CONTROL_TRIAL') === '1' &&
            GLib.getenv('WAYLAND_DISPLAY') === 'wayland-desktop-control';
        if (GLib.getenv('NATIVE_WINDOW_CONTROL') !== '1' && !privateTrial)
            return;
        this.sessions = new Map();
        this.nextSession = 0;
        const methods = {RequestAsync: (_args, inv) => this.requestSession(inv)};
        for (const [method, closed] of Object.entries(closedReplies)) {
            methods[method + 'Async'] = (args, inv) => {
                const session = this.sessions.get(inv.get_sender());
                if (!session)
                    return reply(inv, ...closed);
                return session[method + 'Async'](args, inv);
            };
        }
        this.api = Gio.DBusExportedObject.wrapJSObject(xml, methods);
        this.api.export(Gio.DBus.session, '/WindowControlTrial');
        this.lockChanged = Main.sessionMode.connect('updated', () => {
            if (Main.sessionMode.isLocked || Main.sessionMode.isGreeter)
                this.closeAll();
        });
    }
    requestSession(inv) {
        const requester = inv.get_sender();
        if (this.sessions.has(requester) || this.sessions.size >= 2 ||
            [...this.sessions.values()].some(s => s.dialog))
            return reply(inv, '(b)', false);
        const session = new WindowSession(++this.nextSession, () => {
            if (this.sessions.get(requester) === session)
                this.sessions.delete(requester);
        });
        this.sessions.set(requester, session);
        try {
            session.RequestAsync([], inv);
        } finally {
            if (!session.owner)
                session.retire();
        }
    }
    closeAll() {
        for (const session of [...this.sessions.values()])
            session.closeGrant();
    }
    disable() {
        if (!this.api)
            return;
        this.closeAll();
        Main.sessionMode.disconnect(this.lockChanged);
        this.api.unexport();
        this.api = null;
    }
}

class WindowSession {
    constructor(id, retire) {
        this.id = id;
        this.retire = retire;
    }
    closeGrant() {
        if (this.statusTimer) GLib.Source.remove(this.statusTimer);
        this.statusTimer = 0;
        if (this.watch) Gio.bus_unwatch_name(this.watch);
        this.watch = 0;
        if (this.target) {
            if (this.closedId) this.target.disconnect(this.closedId);
            Trial.stop(this.target);
        }
        this.closedId = 0;
        this.target = null;
        this.semanticRef = null;
        this.a11yRef = null;
        this.a11yCancellation?.cancel();
        this.a11yCancellation = null;
        this.a11yBus?.then(bus => {
            if (!bus.is_closed()) bus.close(null, null);
        }, () => {});
        this.a11yBus = null;
        this.owner = null;
        this.frame = null;
        this.clicked = false;
        this.dialog?.close();
        this.dialog = null;
        this.indicator?.destroy();
        this.indicator = null;
        this.retire();
    }
    approved(inv) {
        if (this.target && !Trial.active(this.target))
            this.closeGrant();
        return this.owner === inv.get_sender() && this.target &&
               !Main.sessionMode.isLocked && !Main.sessionMode.isGreeter;
    }
    RequestAsync(_args, inv) {
        if (this.owner || Main.sessionMode.isLocked || Main.sessionMode.isGreeter)
            return reply(inv, '(b)', false);
        const requester = inv.get_sender();
        let pid;
        try {
            [pid] = inv.get_connection().call_sync(
                'org.freedesktop.DBus', '/org/freedesktop/DBus', 'org.freedesktop.DBus',
                'GetConnectionUnixProcessID', new GLib.Variant('(s)', [requester]),
                new GLib.VariantType('(u)'), Gio.DBusCallFlags.NONE, 2000, null).deepUnpack();
        } catch {
            return reply(inv, '(b)', false);
        }
        this.owner = requester;
        this.watch = Gio.bus_watch_name_on_connection(Gio.DBus.session, this.owner,
            Gio.BusNameWatcherFlags.NONE, null, () => this.closeGrant());
        this.dialog = new ModalDialog.ModalDialog();
        this.dialog.contentLayout.add_child(new St.Label({text: 'Allow window control'}));
        this.dialog.contentLayout.add_child(new St.Label({
            text: `Local process ${pid} is requesting screenshots, accessibility information, window actions, clicking, dragging, scrolling, typing and editing keys in one window.`,
        }));
        const candidates = global.get_window_actors().filter(actor => {
            const w = actor.meta_window;
            return w.get_window_type() === Meta.WindowType.NORMAL &&
                w.get_client_type() === Meta.WindowClientType.WAYLAND && !w.skip_taskbar;
        });
        const titleOf = actor => actor.meta_window.get_title() || 'Untitled';
        const titleCounts = new Map();
        for (const actor of candidates) {
            const title = titleOf(actor);
            titleCounts.set(title, (titleCounts.get(title) || 0) + 1);
        }
        for (const actor of candidates) {
            const window = actor.meta_window;
            const title = titleOf(actor);
            const button = new St.Button({style_class: 'button', can_focus: true, accessible_name: title});
            if (titleCounts.get(title) === 1) {
                button.label = title;
            } else {
                const workspace = window.get_workspace()?.index();
                const app = window.get_wm_class() || 'Application';
                const detail = workspace >= 0 ? `${app} · Workspace ${workspace + 1}` : app;
                button.accessible_name = `${title}, ${detail}, window ${window.get_stable_sequence()}`;
                const content = new St.BoxLayout({vertical: true});
                const scale = Math.min(180 / Math.max(1, actor.width), 90 / Math.max(1, actor.height));
                const preview = new Clutter.Clone({source: actor, reactive: false,
                    width: Math.max(1, Math.round(actor.width * scale)),
                    height: Math.max(1, Math.round(actor.height * scale))});
                content.add_child(preview);
                content.add_child(new St.Label({text: title}));
                content.add_child(new St.Label({text: detail}));
                button.set_child(content);
            }
            const gone = window.connect('unmanaged', () => button.destroy());
            button.connect('destroy', () => {
                window.disconnect(gone);
            });
            button.connect('clicked', () => {
                if (!this.owner) return;
                if (!window.get_compositor_private() || !Trial.begin(window)) {
                    this.closeGrant();
                    Main.notify('Window control', 'This window is unavailable for another session.');
                    return;
                }
                this.target = window;
                this.semanticRef = this.readSemanticTarget();
                this.a11yRef = this.surfaceAccessibleTarget();
                this.closedId = window.connect('unmanaged', () => this.closeGrant());
                this.dialog.close();
                this.dialog = null;
                this.indicator = new PanelMenu.Button(0, `Window control ${this.id}`);
                this.indicator.add_child(new St.Label({text: `Window control ${this.id}`, y_align: Clutter.ActorAlign.CENTER}));
                this.indicator.menu.addMenuItem(new PopupMenu.PopupSeparatorMenuItem(`${window.get_title()} · PID ${pid}`));
                this.indicator.menu.addAction('Stop window control', () => this.closeGrant());
                Main.panel.addToStatusArea(`native-window-control-${this.id}`, this.indicator);
                this.statusTimer = GLib.timeout_add(GLib.PRIORITY_DEFAULT, 200, () => {
                    if (this.target && Trial.active(this.target))
                        return GLib.SOURCE_CONTINUE;
                    this.statusTimer = 0;
                    this.closeGrant();
                    return GLib.SOURCE_REMOVE;
                });
            });
            this.dialog.contentLayout.add_child(button);
        }
        this.dialog.setButtons([{label:'Cancel',key:Clutter.KEY_Escape,action:() => this.closeGrant()}]);
        const opened = this.dialog.open();
        if (!opened) this.closeGrant();
        reply(inv, '(b)', Boolean(opened));
    }
    StateAsync(_args, inv) {
        reply(inv, '(s)', this.approved(inv) ? 'approved' :
            (this.owner === inv.get_sender() && this.dialog ? 'pending' : 'closed'));
    }
    readSemanticTarget() {
        const owner = this.target.get_gtk_unique_bus_name();
        const path = this.target.get_gtk_window_object_path();
        const application = this.target.get_gtk_application_object_path();
        if (!owner || !Gio.dbus_is_unique_name(owner) || !path || !application ||
            !GLib.Variant.is_object_path(path) || !path.startsWith(application + '/window/') ||
            !/^[1-9][0-9]*$/.test(path.slice(application.length + '/window/'.length)))
            return null;
        // gtk-shell properties come from the application. Verify the connection
        // against the PID Mutter read from the selected Wayland peer's credentials.
        try {
            const [pid] = Gio.DBus.session.call_sync(
                'org.freedesktop.DBus', '/org/freedesktop/DBus', 'org.freedesktop.DBus',
                'GetConnectionUnixProcessID', new GLib.Variant('(s)', [owner]),
                new GLib.VariantType('(u)'), Gio.DBusCallFlags.NONE, 1000, null).deepUnpack();
            if (pid !== this.target.get_pid())
                return null;
        } catch {
            return null;
        }
        const duplicate = global.get_window_actors().some(({meta_window: w}) =>
            w !== this.target && w.get_gtk_unique_bus_name() === owner &&
            w.get_gtk_window_object_path() === path);
        return duplicate ? null : [owner, path];
    }
    semanticTarget(inv) {
        if (this.approved(inv) && this.semanticRef) {
            const live = this.readSemanticTarget();
            if (live && live[0] === this.semanticRef[0] && live[1] === this.semanticRef[1])
                return this.semanticRef;
            this.semanticRef = null;
        }
        return null;
    }
    SemanticTargetAsync(_args, inv) {
        reply(inv, '(ss)', ...(this.semanticTarget(inv) ?? ['', '']));
    }
    surfaceAccessibleTarget() {
        const ref = Trial.accessible_ref(this.target)?.deepUnpack();
        if (!ref)
            return null;
        const duplicate = global.get_window_actors().some(({meta_window: w}) => {
            if (w === this.target || w.get_client_type() !== Meta.WindowClientType.WAYLAND)
                return false;
            const other = Trial.accessible_ref(w)?.deepUnpack();
            return other && other[0] === ref[0] && other[1] === ref[1];
        });
        return duplicate ? null : ref;
    }
    async AccessibleTargetAsync(_args, inv) {
        const ref = this.a11yRef;
        let tuple = ['', ''];
        if (ref && this.approved(inv)) {
            try {
                if (!this.a11yBus) {
                    this.a11yCancellation = new Gio.Cancellable();
                    this.a11yBus = openAccessibilityBus(this.a11yCancellation);
                }
                const bus = await this.a11yBus;
                if (this.a11yRef === ref && this.approved(inv)) {
                    const result = await request(bus, 'org.freedesktop.DBus', '/org/freedesktop/DBus',
                        'org.freedesktop.DBus', 'GetConnectionUnixProcessID',
                        new GLib.Variant('(s)', [ref[0]]), '(u)', this.a11yCancellation);
                    if (this.a11yRef === ref && this.approved(inv)) {
                        const live = this.surfaceAccessibleTarget();
                        if (live && live[0] === ref[0] && live[1] === ref[1] &&
                            result.deepUnpack()[0] === this.target.get_pid())
                            tuple = ref;
                        else
                            this.a11yRef = null;
                    }
                }
            } catch {}
        }
        reply(inv, '(ss)', ...tuple);
    }
    async enabledActions(inv, ref) {
        const description = await windowActionCall(ref, 'DescribeAll', null, '(a{s(bgav)})');
        if (this.semanticTarget(inv) !== ref)
            return [];
        const dictionary = description.get_child_value(0);
        if (dictionary.n_children() > 512)
            return [];
        const actions = [];
        for (let i = 0; i < dictionary.n_children(); i++) {
            const entry = dictionary.get_child_value(i);
            const name = entry.get_child_value(0).deepUnpack();
            const details = entry.get_child_value(1);
            if (details.get_child_value(0).get_boolean() && details.get_child_value(1).deepUnpack() === '' &&
                name.length <= 256 && Gio.action_name_is_valid(name))
                actions.push(name);
        }
        return actions;
    }
    async WindowActionsAsync(_args, inv) {
        let actions = [];
        try {
            const ref = this.semanticTarget(inv);
            if (ref)
                actions = await this.enabledActions(inv, ref);
        } catch {}
        reply(inv, '(as)', actions);
    }
    async ActivateWindowActionAsync([name], inv) {
        let delivered = false;
        try {
            const ref = this.semanticTarget(inv);
            if (ref && name.length <= 256 && Gio.action_name_is_valid(name) &&
                (await this.enabledActions(inv, ref)).includes(name) && this.semanticTarget(inv) === ref &&
                Trial.can_input(this.target)) {
                await windowActionCall(ref, 'Activate', new GLib.Variant('(sava{sv})', [name, [], {}]), '()');
                delivered = true;
            }
        } catch {}
        reply(inv, '(b)', delivered);
    }
    CaptureAsync(_args, inv) {
        if (!this.approved(inv)) return reply(inv,'(a{sv})',{});
        this.frame = null;
        const encoded = Trial.capture(this.target);
        if (!encoded) return reply(inv,'(a{sv})',{});
        const bytes = GLib.base64_decode(encoded);
        const view = new DataView(bytes.buffer, bytes.byteOffset, bytes.byteLength);
        this.frame = {token:GLib.uuid_string_random(), encoded};
        const buffer = this.target.get_buffer_rect();
        const client = this.target.get_frame_rect();
        reply(inv,'(a{sv})',{frame:new GLib.Variant('s',this.frame.token),
            client:new GLib.Variant('(iiii)', [client.x-buffer.x, client.y-buffer.y, client.width, client.height]),
            png:new GLib.Variant('ay',bytes),width:new GLib.Variant('u',view.getUint32(16)),
            height:new GLib.Variant('u',view.getUint32(20))});
    }
    takeFrame(token) {
        const frame = this.frame;
        this.frame = null;
        this.clicked = false;
        if (!frame || frame.token !== token)
            console.info('Window control refused a consumed frame token');
        else if (Trial.capture(this.target) !== frame.encoded)
            console.info('Window control requires a fresh frame after visible content changed');
        else
            return true;
        return false;
    }
    ClickAsync([token,x,y], inv) {
        if (!this.approved(inv)) return reply(inv,'(b)',false);
        if (this.takeFrame(token)) {
            this.clicked = Trial.click(this.target, x, y);
            if (!this.clicked)
                console.info('Window control could not bind both input devices at the requested point');
        }
        reply(inv,'(b)',this.clicked);
    }
    ScrollAsync([token, x, y, dx, dy], inv) {
        if (!this.approved(inv))
            return reply(inv, '(b)', false);
        const steps = Number.isInteger(dx) && Number.isInteger(dy) &&
            Math.abs(dx) <= 10 && Math.abs(dy) <= 10 && (dx !== 0 || dy !== 0);
        return reply(inv, '(b)', this.takeFrame(token) && steps &&
            Trial.scroll(this.target, x, y, dx, dy));
    }
    DragAsync([token, x1, y1, x2, y2], inv) {
        if (!this.approved(inv))
            return reply(inv, '(b)', false);
        reply(inv, '(b)', this.takeFrame(token) && Trial.drag(this.target, x1, y1, x2, y2));
    }
    TypeAsync([text], inv) {
        if (!this.approved(inv)) return reply(inv, '(b)', false);
        if (!this.clicked) {
            console.info('Window control requires an accepted click before typing');
            return reply(inv, '(b)', false);
        }
        const accepted = Trial.type_text(this.target, text);
        if (!accepted)
            console.info('Window control refused text on the selected surface');
        reply(inv, '(b)', accepted);
    }
    UnicodeTypeAsync([text], inv) {
        const needsIdentity = [...text].some(ch => ch.codePointAt(0) > 0xffff);
        const live = needsIdentity && this.a11yRef ? this.surfaceAccessibleTarget() : null;
        const bound = live && live[0] === this.a11yRef[0] && live[1] === this.a11yRef[1];
        reply(inv, '(b)', Boolean(this.approved(inv) && this.clicked && (!needsIdentity || bound) &&
            Trial.unicode(this.target, text)));
    }
    KeyAsync([name], inv) {
        reply(inv, '(b)', Boolean(this.approved(inv) && this.clicked && Trial.key(this.target, name)));
    }
    StopAsync(_args, inv) {
        if (this.owner === inv.get_sender()) this.closeGrant();
        reply(inv,'()');
    }
}
