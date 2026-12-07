// SPDX-License-Identifier: GPL-2.0-or-later
#include "gtkmetadata.h"
#include "gtk-shell-server.h"
#include <wayland/clientconnection.h>
#include <wayland/display.h>
#include <wayland/seat.h>
#include <wayland/surface.h>
#include <wayland_server.h>
#include <window.h>
#include <workspace.h>
#include <options.h>
#include <xdgactivationv1.h>
#include <QApplication>
#include <QDBusConnectionInterface>
#include <QDBusReply>
#include <QPointer>
#include <QRegularExpression>
#include <QSet>
#include <array>

using namespace KWin;
using Target = GtkMetadata::Target;
namespace {
struct Entry;
struct Identity {
    Target value;
    bool conflicted = false;
    void publish(Target next) {
        if (next == value) return;
        if (!value.first.isEmpty()) conflicted = true;
        value = std::move(next);
    }
};
}
struct GtkMetadata::Registry {
    wl_global *global = nullptr;
    QSet<wl_resource *> shells, resources;
    QMultiHash<SurfaceInterface *, Entry *> bySurface;
    const QString connectionName = QStringLiteral("kwin-window-control-atspi");
};
namespace {
struct Entry : QObject {
    GtkMetadata::Registry *registry;
    wl_resource *resource;
    QPointer<SurfaceInterface> surface;
    Identity action, accessible;
    bool modal = false;
    Entry(GtkMetadata::Registry *r, wl_resource *handle, SurfaceInterface *s)
        : registry(r), resource(handle), surface(s) {
        registry->resources.insert(resource);
        registry->bySurface.insert(s, this);
        connect(s, &QObject::destroyed, this, [this,s] {registry->bySurface.remove(s,this);});
    }
    ~Entry() override {
        registry->resources.remove(resource);
        if (surface) registry->bySurface.remove(surface, this);
    }
    Window *window() const { return surface ? waylandServer()->findWindow(surface) : nullptr; }
};
Entry *entry(wl_resource *resource) { return static_cast<Entry *>(wl_resource_get_user_data(resource)); }
void configure(Entry *e, Window *w) {
    // GTK uses these edge hints for client-side resize handles. XDG configures
    // continue to carry maximized, tiled, fullscreen and activation states.
    const auto tile = w->quickTileMode();
    const std::array<QuickTileFlag,4> flags{QuickTileFlag::Top, QuickTileFlag::Right, QuickTileFlag::Bottom, QuickTileFlag::Left};
    uint32_t states[5] = {}, edges[4] = {};
    size_t ns = 0, ne = 0;
    if (tile != QuickTileMode()) states[ns++] = GTK_SURFACE1_STATE_TILED;
    for (size_t i = 0; i < flags.size(); ++i) {
        if (tile.testFlag(flags[i])) {
            if (wl_resource_get_version(e->resource) >= 2) states[ns++] = GTK_SURFACE1_STATE_TILED_TOP + i;
        } else if (w->isResizable() && !w->isFullScreen() && w->maximizeMode() == MaximizeRestore) {
            edges[ne++] = GTK_SURFACE1_EDGE_CONSTRAINT_RESIZABLE_TOP + i;
        }
    }
    wl_array stateArray{ns * sizeof(uint32_t), sizeof(states), states};
    gtk_surface1_send_configure(e->resource, &stateArray);
    if (wl_resource_get_version(e->resource) >= 2) {
        wl_array edgeArray{ne * sizeof(uint32_t), sizeof(edges), edges};
        gtk_surface1_send_configure_edges(e->resource, &edgeArray);
    }
}
void bindWindow(Entry *e, Window *w) {
    if (!e->surface || w->surface() != e->surface) return;
    if (e->modal) w->setModal(true);
    auto update = [e,w] { configure(e,w); };
    QObject::connect(w, &Window::quickTileModeChanged, e, update);
    QObject::connect(w, &Window::frameGeometryChanged, e, update);
    configure(e, w);
}
void properties(wl_client *, wl_resource *r, const char *, const char *, const char *, const char *path, const char *appPath, const char *name) {
    const QString app = QString::fromUtf8(appPath), window = QString::fromUtf8(path);
    const auto prefix = app + QStringLiteral("/window/");
    static const QRegularExpression id(QStringLiteral("\\A[0-9]+\\z"));
    const bool windowPath = !app.isEmpty() && window.startsWith(prefix) && id.match(window.mid(prefix.size())).hasMatch();
    entry(r)->action.publish(windowPath ? Target{QString::fromUtf8(name),window} : Target{});
}
void identity(wl_client *, wl_resource *r, const char *name, const char *path) {
    entry(r)->accessible.publish({QString::fromUtf8(name),QString::fromUtf8(path)});
}
void modal(wl_resource *r, bool value) {
    auto *e = entry(r); e->modal = value;
    if (auto *w = e->window()) w->setModal(value);
}
void present(wl_client *,wl_resource *r,uint32_t) { if (auto *w = entry(r)->window()) w->demandAttention(); }
void focus(wl_client *,wl_resource *r,const char *token) {
    auto *e = entry(r);
    if (!e->surface || !token || !*token) return;
#ifdef KWIN_HAS_WINDOW_INPUT_ROUTING
    if (SeatInterface::windowInputOwnsClient(e->surface->client()->client())) return;
#endif
    waylandServer()->xdgActivationIntegration()->activateSurface(e->surface, QString::fromUtf8(token));
}
void gesture(wl_client *,wl_resource *r,uint32_t serial,wl_resource *seatResource,uint32_t gesture) {
    auto *e = entry(r); auto *w = e->window(); auto *seat = waylandServer()->seat();
    if (!w || SeatInterface::get(seatResource) != seat || seat->focusedPointerSurface() != e->surface || !seat->hasImplicitPointerGrab(serial)) return;
#ifdef KWIN_HAS_WINDOW_INPUT_ROUTING
    if (SeatInterface::rejectsWindowInputSerial(e->surface->client()->client(),serial)) return;
#endif
    switch (gesture) {
    case GTK_SURFACE1_GESTURE_DOUBLE_CLICK: workspace()->performWindowOperation(w,options->operationTitlebarDblClick()); break;
    case GTK_SURFACE1_GESTURE_RIGHT_CLICK: w->performMousePressCommand(w->isActive() ? options->commandActiveTitlebar3() : options->commandInactiveTitlebar3(),seat->pointerPos()); break;
    case GTK_SURFACE1_GESTURE_MIDDLE_CLICK: w->performMousePressCommand(w->isActive() ? options->commandActiveTitlebar2() : options->commandInactiveTitlebar2(),seat->pointerPos()); break;
    default: wl_resource_post_error(r,GTK_SURFACE1_ERROR_INVALID_GESTURE,"Unknown titlebar gesture");
    }
}
const struct gtk_surface1_interface surfaceImplementation = {
    properties, [](wl_client *,wl_resource *r){ modal(r,true); }, [](wl_client *,wl_resource *r){ modal(r,false); },
    present, focus, [](wl_client *,wl_resource *r){wl_resource_destroy(r);}, gesture, identity
};
void getSurface(wl_client *client,wl_resource *shell,uint32_t id,wl_resource *wlSurface) {
    auto *surface = SurfaceInterface::get(wlSurface);
    if (!surface || surface->client()->client() != client) {wl_resource_post_error(shell,WL_DISPLAY_ERROR_INVALID_OBJECT,"Invalid GTK surface"); return;}
    auto *r = wl_resource_create(client,&gtk_surface1_interface,wl_resource_get_version(shell),id);
    if (!r) {wl_client_post_no_memory(client); return;}
    auto *e = new Entry(static_cast<GtkMetadata::Registry *>(wl_resource_get_user_data(shell)),r,surface);
    wl_resource_set_implementation(r,&surfaceImplementation,e,[](wl_resource *r){delete entry(r);});
    if (auto *w = e->window()) bindWindow(e,w);
    else QObject::connect(workspace(), &Workspace::windowAdded, e, [e](Window *w){bindWindow(e,w);});
}
const struct gtk_shell1_interface shellImplementation = {
    getSurface, [](wl_client *,wl_resource *,const char *){},
    [](wl_client *,wl_resource *,wl_resource *){ QApplication::beep(); }, [](wl_client *,wl_resource *,const char *){}
};
void bind(wl_client *client,void *data,uint32_t version,uint32_t id) {
    auto *registry = static_cast<GtkMetadata::Registry *>(data);
    auto *r = wl_resource_create(client,&gtk_shell1_interface,std::min(version,7u),id);
    if (!r) {wl_client_post_no_memory(client); return;}
    registry->shells.insert(r);
    wl_resource_set_implementation(r,&shellImplementation,registry,[](wl_resource *r){static_cast<GtkMetadata::Registry *>(wl_resource_get_user_data(r))->shells.remove(r);});
    gtk_shell1_send_capabilities(r,0);
}
}
namespace {
struct RegistryLifetime : wl_listener {
    GtkMetadata::Registry registry;
};
void displayEnded(wl_listener *listener, void *) {
    auto *life = static_cast<RegistryLifetime *>(listener);
    if (life->registry.global) wl_global_destroy(life->registry.global);
    QDBusConnection::disconnectFromBus(life->registry.connectionName);
    wl_list_remove(&life->link);
    delete life;
}
}
GtkMetadata::GtkMetadata() {
#ifdef KWIN_HAS_WINDOW_INPUT_ROUTING
    // GTK clients retain these Wayland objects until they close. Tie them to
    // the display lifetime so unloading the controller cannot disconnect apps.
    wl_display *display = *waylandServer()->display();
    if (auto *l = wl_display_get_destroy_listener(display,displayEnded)) {
        registry = &static_cast<RegistryLifetime *>(l)->registry;
    } else {
        auto *life = new RegistryLifetime{};
        life->notify = displayEnded;
        wl_display_add_destroy_listener(display,life);
        registry = &life->registry;
        registry->global = wl_global_create(display,&gtk_shell1_interface,7,registry,bind);
    }
#endif
}
GtkMetadata::~GtkMetadata() = default;
Target GtkMetadata::target(SurfaceInterface *surface, bool accessibility) {
    if (!registry || !surface || !surface->isMapped() || registry->bySurface.count(surface) != 1) return {};
    auto *e = registry->bySurface.value(surface);
    const auto &id = accessibility ? e->accessible : e->action;
    if (id.conflicted || !id.value.first.startsWith(u':')) return {};
    static const QRegularExpression path(QStringLiteral("\\A/(?:[A-Za-z0-9_]+/)*[A-Za-z0-9_]+\\z"));
    if (!path.match(id.value.second).hasMatch()) return {};
    for (auto *other : std::as_const(registry->bySurface)) {
        if (other == e || !other->surface || !other->surface->isMapped() ||
            other->surface->client()->processId() != surface->client()->processId()) continue;
        const auto &peerId = accessibility ? other->accessible : other->action;
        if (peerId.value == id.value) return {};
    }
    auto bus = QDBusConnection::sessionBus();
    if (accessibility) {
        bus = QDBusConnection(registry->connectionName);
        if (!bus.isConnected()) {
            auto get = QDBusMessage::createMethodCall("org.a11y.Bus","/org/a11y/bus","org.a11y.Bus","GetAddress");
            QDBusReply<QString> address = QDBusConnection::sessionBus().call(get,QDBus::Block,500);
            if (!address.isValid() || address.value().isEmpty()) return {};
            bus = QDBusConnection::connectToBus(address.value(),registry->connectionName);
        }
    }
    if (!bus.isConnected() || !bus.interface()) return {};
    auto pid = bus.interface()->servicePid(id.value.first);
    return pid.isValid() && pid.value() && pid.value() == uint(surface->client()->processId()) ? id.value : Target{};
}
