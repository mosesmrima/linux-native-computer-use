// Native trial for KWin 6.3.6's virtual test desktop. The grant is selected in KWin.
#include <plugin.h>
#include <wayland_server.h>
#include <workspace.h>
#include <window.h>
#include <main.h>
#include <screenlockerwatcher.h>
#include <wayland/seat.h>
#if !defined(KWIN_HAS_WINDOW_INPUT_ROUTING) && !defined(ALLOW_LEGACY_KWIN_SEAT)
#error "Window control requires patched KWin 6.3.6 headers. For the stock-seat regression only, configure -DALLOW_LEGACY_KWIN_SEAT=ON."
#endif
#include <wayland/keyboard.h>
#include <wayland/surface.h>
#include <wayland/xdgshell.h>
#include <wayland/clientconnection.h>
#include <wayland/pointer.h>
#include <wayland-server-core.h>
#include <algorithm>
#include <array>
#include <cmath>
#include <functional>
#include <optional>
#include "gtkmetadata.h"
#include "unicodeinput.h"
#include <QDBusArgument>
#include <QDBusPendingCallWatcher>
#include <QDBusSignature>
#include <cstring>
#include "capture.h"
#include <QBuffer>
#include <QGuiApplication>
#include <QIcon>
#include <QPixmap>
#include <QScreen>
#include <QDBusConnection>
#include <QDBusContext>
#include <QDBusConnectionInterface>
#include <QDBusReply>
#include <QDBusMessage>
#include <QDBusServiceWatcher>
#include <QMessageBox>
#include <QPushButton>
#include <QPointer>
#include <QUuid>
#include <linux/input-event-codes.h>
#include <xkbcommon/xkbcommon.h>

#ifdef KWIN_HAS_WINDOW_INPUT_ROUTING
namespace KWin { KWIN_EXPORT void releaseWindowInputView(SeatInterface *view); }
#endif
using namespace KWin;
class Grant final : public QObject {
    Q_OBJECT
    std::function<bool(ClientConnection *)> available;
#ifdef KWIN_HAS_WINDOW_INPUT_ROUTING
    QPointer<SeatInterface> view;
#else
    SeatInterface &legacySeat;
#endif
    QByteArray agentKeymap;
    QDBusServiceWatcher watcher;
    QPointer<Window> target;
    QPointer<SurfaceInterface> selectedSurface;
    QList<QMetaObject::Connection> targetConnections;
    QPointer<QMessageBox> picker;
    QString owner, token;
    QImage last;
    struct Stroke {
        quint32 key = 0;
        bool shift = false;
    };
    std::array<Stroke, 127> printableKeys{};
    xkb_mod_mask_t shiftMask = 0, controlMask = 0;
    bool clicked = false;
    quint64 generation = 0;

    SeatInterface *inputSeat() const
    {
#ifdef KWIN_HAS_WINDOW_INPUT_ROUTING
        return view;
#else
        return const_cast<SeatInterface *>(&legacySeat);
#endif
    }

    bool acquireInput()
    {
#ifdef KWIN_HAS_WINDOW_INPUT_ROUTING
        if (!view && selectedSurface && !agentKeymap.isEmpty()) {
            view = waylandServer()->seat()->claimWindowInput(selectedSurface);
            if (view) {
                view->keyboard()->setKeymap(agentKeymap);
                connect(view, &SeatInterface::windowInputEnded, this, [this] {
                    if (view) { view = nullptr; stop(); }
                });
            }
        }
        return view;
#else
        return true;
#endif
    }

    void indexPrintableKeys(xkb_keymap *keymap)
    {
        const auto control = xkb_keymap_mod_get_index(keymap, XKB_MOD_NAME_CTRL);
        if (control < sizeof(controlMask)*8) controlMask = xkb_mod_mask_t(1) << control;
        const auto shift = xkb_keymap_mod_get_index(keymap, XKB_MOD_NAME_SHIFT);
        if (shift >= sizeof(shiftMask) * 8) return;
        auto *state = xkb_state_new(keymap);
        if (!state) return;
        shiftMask = xkb_mod_mask_t(1) << shift;
        for (bool shifted : {false, true}) {
            xkb_state_update_mask(state, shifted ? shiftMask : 0, 0, 0, 0, 0, 0);
            for (quint32 key = KEY_ESC; key <= KEY_SPACE; ++key) {
                if (key == KEY_KPASTERISK) continue;
                // XKB evdev keycodes have a fixed offset from Linux input codes.
                const auto ch = xkb_state_key_get_utf32(state, key + 8);
                if (ch >= 32 && ch < printableKeys.size() && !printableKeys[ch].key) {
                    printableKeys[ch] = {key, shifted};
                }
            }
        }
        xkb_state_unref(state);
    }

public:
    void stop() {
        ++generation;
        for (const auto &connection : std::as_const(targetConnections)) disconnect(connection);
        targetConnections.clear();
        target.clear();
        selectedSurface.clear();
        auto dialog = picker;
        picker.clear();
        if (dialog) dialog->reject();
#ifdef KWIN_HAS_WINDOW_INPUT_ROUTING
        if (view) {
            auto *ending = view.data();
            view = nullptr;
            releaseWindowInputView(ending);
        }
#else
        legacySeat.setFocusedKeyboardSurface(nullptr);
        legacySeat.notifyPointerLeave();
#endif
        watcher.setWatchedServices({});
        owner.clear(); token.clear(); last = {}; clicked = false;
        Q_EMIT ended();
    }
    bool allowed() {
        return !owner.isEmpty() && target && selectedSurface &&
               !kwinApp()->screenLockerWatcher()->isLocked() && !target->isDeleted() &&
               target->surface() == selectedSurface && selectedSurface->isMapped() &&
               !target->findModal() && std::none_of(target->transients().cbegin(), target->transients().cend(),
                   [](Window *child) { return !child->isDeleted() && child->isShown(); });
    }
    QImage capture()
    {
        return allowed() ? readWindowSurface(target, selectedSurface) : QImage();
    }

    bool hasBoundPointer() const {
        struct Match { const SeatInterface *wanted; bool bound; } match{inputSeat(),false};
        wl_client_for_each_resource(selectedSurface->client()->client(),[](wl_resource *r,void *data) {
            auto &m=*static_cast<Match *>(data);
            if (std::strcmp(wl_resource_get_class(r),"wl_pointer")==0) {
                auto *p=PointerInterface::get(r);
                if (p && p->seat()==m.wanted) m.bound=true;
            }
            return m.bound ? WL_ITERATOR_STOP : WL_ITERATOR_CONTINUE;
        },&match);
        return match.bound;
    }
    bool differentForegroundClient() const {
        auto *active = workspace()->activeWindow();
        return active && active->surface() && selectedSurface &&
               active->surface()->client() != selectedSurface->client();
    }

public:
    Grant(QObject *parent, const QString &sender, std::function<bool(ClientConnection *)> canSelect
#ifndef KWIN_HAS_WINDOW_INPUT_ROUTING
          , SeatInterface &legacy
#endif
    ) :
                QObject(parent), available(std::move(canSelect)),
#ifndef KWIN_HAS_WINDOW_INPUT_ROUTING
                legacySeat(legacy),
#endif
                watcher(sender,QDBusConnection::sessionBus(),QDBusServiceWatcher::WatchForUnregistration), owner(sender) {
        auto *ctx = xkb_context_new(XKB_CONTEXT_NO_FLAGS);
        xkb_rule_names names{};
        names.layout = "us";
        auto *map = ctx ? xkb_keymap_new_from_names(ctx,&names,XKB_KEYMAP_COMPILE_NO_FLAGS) : nullptr;
        if (map) {
            char *s = xkb_keymap_get_as_string(map,XKB_KEYMAP_FORMAT_TEXT_V1);
            if (s) {
                indexPrintableKeys(map);
                agentKeymap = QByteArray(s);
#ifndef KWIN_HAS_WINDOW_INPUT_ROUTING
                legacySeat.keyboard()->setKeymap(agentKeymap);
#endif
                free(s);
            }
            xkb_keymap_unref(map);
        }
        if (ctx) xkb_context_unref(ctx);
        connect(&watcher, &QDBusServiceWatcher::serviceUnregistered, this, [this](const QString &service) {
            if (service == owner) stop();
        });
        connect(kwinApp()->screenLockerWatcher(),&ScreenLockerWatcher::aboutToLock,this,[this](){stop();});
    }
    bool pending() const { return picker && !target; }
    ClientConnection *client() const { return selectedSurface ? selectedSurface->client() : nullptr; }
    SurfaceInterface *surface() {
#ifdef KWIN_HAS_WINDOW_INPUT_ROUTING
        return allowed() && acquireInput() ? selectedSurface.data() : nullptr;
#else
        return nullptr;
#endif
    }
Q_SIGNALS:
    void ended();
    void approved();
public:
    bool request(uint pid) {
        const auto request = ++generation;
        auto *box = new QMessageBox(QMessageBox::Question,
            QStringLiteral("Allow window control for process %1").arg(pid),
            "Share one window’s pixels, accessible controls, actions and input. Escape cancels.",QMessageBox::Cancel);
        picker=box;
        box->setAttribute(Qt::WA_DeleteOnClose);
        box->setDefaultButton(QMessageBox::Cancel);
        QList<Window *> eligible;
        QHash<QString, int> titleCount;
        for (auto *win : workspace()->windows()) {
            if (!win->isNormalWindow() || win->isDeleted() || win->isInternal() || win->isLockScreen() ||
                !win->surface() || !win->surface()->isMapped() ||
                win->surface()->role() != XdgToplevelInterface::role() || !available(win->surface()->client())) continue;
            eligible.append(win);
            ++titleCount[win->captionNormal()];
        }
        struct Preview {
            QPushButton *button;
            QString label;
            QImage image;
        };
        QList<Preview> previews;
        for (auto *win : eligible) {
            const auto name = win->captionNormal();
            const auto title = name.isEmpty() ? QStringLiteral("Untitled window") : name;
            auto *btn = box->addButton(title, QMessageBox::AcceptRole);
            if (titleCount.value(name) > 1) {
                const auto geometry = win->frameGeometry().toAlignedRect();
                const QString label = QStringLiteral("%1 · %2 · (%3, %4) %5×%6")
                    .arg(title, win->resourceClass()).arg(geometry.x()).arg(geometry.y())
                    .arg(geometry.width()).arg(geometry.height());
                const auto image = readWindowSurface(win, win->surface()).scaled(144, 90, Qt::KeepAspectRatio,
                                                                       Qt::SmoothTransformation);
                btn->setText(label);
                if (!image.isNull()) {
                    btn->setIcon(QIcon(QPixmap::fromImage(image)));
                    btn->setIconSize(image.size());
                }
                for (const auto &other : std::as_const(previews)) {
                    if (other.label == label && other.image == image) {
                        for (auto *ambiguous : {btn, other.button}) {
                            ambiguous->setEnabled(false);
                            ambiguous->setToolTip(QStringLiteral("Move or rename one of these windows, then open the picker again."));
                        }
                    }
                }
                previews.append({btn, label, image});
            }
            QPointer<Window> w(win);
            connect(btn,&QPushButton::clicked,this,[this,w,request](){
                if (request != generation || !w || w->isDeleted() || !w->surface() || !w->surface()->isMapped() ||
                    !available(w->surface()->client()) || kwinApp()->screenLockerWatcher()->isLocked()) return;
                target=w; selectedSurface=w->surface();
                targetConnections.append(connect(selectedSurface, &SurfaceInterface::unmapped, this, [this] { stop(); }));
                QTimer::singleShot(0, this, [this,request] { if (generation == request) Q_EMIT approved(); });
                targetConnections.append(connect(w, &Window::closed, this, [this] { stop(); }));
                targetConnections.append(connect(w, &Window::surfaceChanged, this, [this] { stop(); }));
            });
        }
        connect(box, &QMessageBox::finished, this, [this,request] {
            QTimer::singleShot(0, this, [this,request] {
                if (request == generation && !target) stop();
            });
        });
        box->open();
        return true;
    }
    QString State() {
        return allowed() ? "approved" : (picker ? "pending" : "closed");
    }
    QVariantList WindowSize() {
        if (!allowed()) return {};
        const auto size = selectedSurface->size();
        if (size.isEmpty() || QSizeF(size.toSize()) != size) return {};
        return {size.toSize().width(), size.toSize().height()};
    }
    QVariantMap Capture() {
        if (!allowed()) return {};
#ifdef KWIN_HAS_WINDOW_INPUT_ROUTING
        if (!acquireInput()) return {};
#endif
        last=capture(); token.clear();
        if (last.isNull()) return {};
        QByteArray png; QBuffer sink(&png); sink.open(QIODevice::WriteOnly);
        if (!last.save(&sink,"PNG")) return {};
        token=QUuid::createUuid().toString(QUuid::WithoutBraces);
        const auto client = target->clientGeometry().translated(-target->bufferGeometry().topLeft());
        QVariantMap frame{{"frame",token},{"width",last.width()},{"height",last.height()},{"png",png}};
        if (QRectF(client.toRect()) == client) {
            frame.insert("client", QVariantList{int(client.x()), int(client.y()), int(client.width()), int(client.height())});
        }
        return frame;
    }
    bool pointAt(const QString &frame,int x,int y, std::optional<QPoint> dragEnd = std::nullopt) {
        if (!allowed() || !inputSeat() || !hasBoundPointer() || !differentForegroundClient() || token.isEmpty() || frame!=token) return false;
        token.clear();
        if (!last.rect().contains(x,y) || last!=capture() ||
            selectedSurface->inputSurfaceAt(QPointF(x,y))!=selectedSurface) return false;
        if (dragEnd) {
            const QPoint start(x, y);
            if (*dragEnd == start || !last.rect().contains(*dragEnd)) return false;
            // Reject shaped windows with any input hole in the drag rectangle.
            // The capture already requires an unscaled root with no children.
            const QRegion bounds(QRect(start, *dragEnd).normalized());
            if (!bounds.subtracted(selectedSurface->input()).isEmpty()) return false;
        }
        auto *seat = inputSeat();
        const QPointF position(x, y);
        seat->setTimestamp(std::chrono::duration_cast<std::chrono::microseconds>(
            std::chrono::steady_clock::now().time_since_epoch()));
        if (seat->focusedPointerSurface() == selectedSurface) {
            seat->notifyPointerMotion(position);
        } else {
            seat->notifyPointerEnter(selectedSurface, position, QPointF());
        }
        return true;
    }
    bool Click(const QString &frame,int x,int y) {
        clicked = false;
        if (!pointAt(frame,x,y)) return false;
        auto *seat = inputSeat();
        seat->notifyPointerButton(BTN_LEFT, PointerButtonState::Pressed);
        seat->notifyPointerFrame();
        seat->notifyPointerButton(BTN_LEFT, PointerButtonState::Released);
        seat->notifyPointerFrame();
        seat->setFocusedKeyboardSurface(selectedSurface);
        clicked=true;
        return true;
    }
    bool Drag(const QString &frame, int x1, int y1, int x2, int y2) {
        clicked = false;
        if (!pointAt(frame,x1,y1,QPoint(x2,y2))) return false;
        auto *seat = inputSeat();
        seat->notifyPointerButton(BTN_LEFT,PointerButtonState::Pressed);
        seat->notifyPointerFrame();
        const QPointF start(x1,y1), delta(x2-x1,y2-y1);
        const int steps = std::clamp(qCeil(std::max(std::abs(delta.x()),std::abs(delta.y())) / 8),1,32);
        for (int step = 1; step <= steps; ++step) {
            seat->notifyPointerMotion(start + delta * (double(step) / steps));
            seat->notifyPointerFrame();
        }
        seat->notifyPointerButton(BTN_LEFT,PointerButtonState::Released);
        seat->notifyPointerFrame();
        return true;
    }
    bool Scroll(const QString &frame, int x, int y, double dx, double dy) {
        clicked = false;
        const auto valid = [](double steps) { return std::isfinite(steps) && std::trunc(steps) == steps && std::abs(steps) <= 10; };
        if (!valid(dx) || !valid(dy) || (dx == 0 && dy == 0) || !pointAt(frame, x, y)) return false;
        auto *seat = inputSeat();
        seat->notifyPointerFrame();
        if (dx) seat->notifyPointerAxis(Qt::Horizontal, 15 * dx, 120 * int(dx), PointerAxisSource::Wheel);
        if (dy) seat->notifyPointerAxis(Qt::Vertical, 15 * dy, 120 * int(dy), PointerAxisSource::Wheel);
        seat->notifyPointerFrame();
        return true;
    }
    bool acceptsKeys() {
        return allowed() && clicked && inputSeat() && inputSeat()->focusedKeyboardSurface() == selectedSurface &&
               selectedSurface->above().isEmpty() && selectedSurface->below().isEmpty() &&
               hasBoundPointer() && differentForegroundClient();
    }
    struct NamedKey { const char *name; quint32 key; quint32 modifier = 0; };
    bool Key(const QString &chord) {
        static constexpr NamedKey keys[] = {
            {"Return",KEY_ENTER}, {"BackSpace",KEY_BACKSPACE}, {"Tab",KEY_TAB}, {"Escape",KEY_ESC},
            {"Left",KEY_LEFT}, {"Right",KEY_RIGHT}, {"Up",KEY_UP}, {"Down",KEY_DOWN},
            {"Home",KEY_HOME}, {"End",KEY_END}, {"Delete",KEY_DELETE},
            {"Ctrl+a",KEY_A,KEY_LEFTCTRL}, {"Ctrl+z",KEY_Z,KEY_LEFTCTRL},
            {"Shift+Left",KEY_LEFT,KEY_LEFTSHIFT}, {"Shift+Right",KEY_RIGHT,KEY_LEFTSHIFT}
        };
        if (!acceptsKeys()) return false;
        const auto *key = std::find_if(std::begin(keys),std::end(keys),[&chord](const NamedKey &k){return chord == QLatin1String(k.name);});
        if (key == std::end(keys)) return false;
        auto *seat = inputSeat();
        if (key->modifier) {
            const auto mask = key->modifier == KEY_LEFTCTRL ? controlMask : shiftMask;
            if (!mask) return false;
            seat->notifyKeyboardKey(key->modifier,KeyboardKeyState::Pressed);
            seat->notifyKeyboardModifiers(mask,0,0,0);
        }
        seat->notifyKeyboardKey(key->key,KeyboardKeyState::Pressed);
        seat->notifyKeyboardKey(key->key,KeyboardKeyState::Released);
        if (key->modifier) {
            seat->notifyKeyboardKey(key->modifier,KeyboardKeyState::Released);
            seat->notifyKeyboardModifiers(0,0,0,0);
        }
        return true;
    }
    bool UnicodeType(const QString &text) {
        if (!acceptsKeys() || agentKeymap.isEmpty()) return false;
        const auto chunks = prepareUnicode(text);
        if (!chunks) return false;
        // This seat owns only the selected client's keyboard bindings. The
        // compositor processes the switch, key events and restore in order.
        auto *seat = inputSeat();
        for (const auto &chunk : *chunks) {
            seat->keyboard()->setKeymap(chunk.map);
            for (quint32 key : chunk.keys) {
                seat->notifyKeyboardKey(key,KeyboardKeyState::Pressed);
                seat->notifyKeyboardKey(key,KeyboardKeyState::Released);
            }
        }
        seat->keyboard()->setKeymap(agentKeymap);
        return true;
    }
    bool Type(const QString &text) {
        if (!acceptsKeys() || text.isEmpty() || text.size()>256) return false;
        QList<Stroke> sequence;
        for (QChar ch : text) {
            const auto value = ch.unicode();
            if (value >= printableKeys.size() || !printableKeys[value].key) return false;
            sequence.append(printableKeys[value]);
        }
        auto *seat = inputSeat();
        auto setShift = [this, seat](bool pressed) {
            seat->notifyKeyboardKey(KEY_LEFTSHIFT, pressed ? KeyboardKeyState::Pressed : KeyboardKeyState::Released);
            seat->notifyKeyboardModifiers(pressed ? shiftMask : 0, 0, 0, 0);
        };
        bool shifted = false;
        for (const auto stroke : sequence) {
            if (stroke.shift != shifted) {
                shifted = stroke.shift;
                setShift(shifted);
            }
            seat->notifyKeyboardKey(stroke.key, KeyboardKeyState::Pressed);
            seat->notifyKeyboardKey(stroke.key, KeyboardKeyState::Released);
        }
        if (shifted) setShift(false);
        return true;
    }
};

class Control final : public Plugin, protected QDBusContext {
    Q_OBJECT
    Q_CLASSINFO("D-Bus Interface", "org.example.KWin.WindowControlTrial")
    QHash<QString, Grant *> grants;
    QPointer<QPushButton> stopControl;
    GtkMetadata metadata;
#ifndef KWIN_HAS_WINDOW_INPUT_ROUTING
    SeatInterface legacy{waylandServer()->display(),QStringLiteral("window-control-trial")};
#endif

    Grant *current() const { return calledFromDBus() ? grants.value(message().service()) : nullptr; }
    void stopAll() { const auto copy = grants.values(); for (auto *grant : copy) grant->stop(); }
    void showStop()
    {
        if (stopControl) return;
        auto *button = new QPushButton(QStringLiteral("Stop window control"));
        stopControl = button;
        button->setWindowFlags(Qt::Tool | Qt::FramelessWindowHint |
                               Qt::WindowStaysOnTopHint | Qt::WindowDoesNotAcceptFocus);
        button->setAttribute(Qt::WA_ShowWithoutActivating);
        button->setFocusPolicy(Qt::NoFocus);
        button->adjustSize();
        if (auto *screen = QGuiApplication::primaryScreen()) {
            const auto area = screen->availableGeometry();
            button->move(area.right() - button->width() - 12, area.bottom() - button->height() - 12);
        }
        connect(button, &QPushButton::clicked, this, [this] { stopAll(); });
        button->show();
    }

    static QStringList enabledActions(const QDBusMessage &reply) {
        if (reply.type() != QDBusMessage::ReplyMessage || reply.signature() != "a{s(bgav)}") return {};
        const auto map = reply.arguments().at(0).value<QDBusArgument>();
        QStringList names;
        map.beginMap();
        while (!map.atEnd()) {
            QString name;
            bool enabled = false;
            QDBusSignature parameter;
            QVariantList state;
            map.beginMapEntry();
            map >> name;
            map.beginStructure(); map >> enabled >> parameter >> state; map.endStructure();
            map.endMapEntry();
            if (enabled && parameter.signature().isEmpty() && !name.startsWith("app.")) names.append(name);
        }
        map.endMap();
        names.sort();
        return names;
    }
    void queryActions(const QString &name, bool activate) {
        QPointer<Grant> grant = current();
        const auto target = metadata.target(grant ? grant->surface() : nullptr, false);
        if (target.first.isEmpty()) return;
        const auto request = message();
        const auto bus = connection();
        setDelayedReply(true);
        auto describe = QDBusMessage::createMethodCall(target.first,target.second,"org.gtk.Actions","DescribeAll");
        describe.setAutoStartService(false);
        auto *pending = new QDBusPendingCallWatcher(bus.asyncCall(describe, 1500),this);
        connect(pending, &QDBusPendingCallWatcher::finished, this, [this,grant,target,bus,request,name,activate,pending] {
            pending->deleteLater();
            const bool valid = grant && metadata.target(grant->surface(),false) == target;
            const auto names = valid ? enabledActions(pending->reply()) : QStringList();
            if (!activate) { bus.send(request.createReply(QVariant(names))); return; }
            if (!names.contains(name)) { bus.send(request.createReply(false)); return; }
            // Queue the call during this event, after rechecking the grant. A
            // Stop processed first cancels it; previously submitted calls may finish.
            auto invoke = QDBusMessage::createMethodCall(target.first,target.second,"org.gtk.Actions","Activate");
            invoke.setAutoStartService(false);
            invoke << name << QVariantList{} << QVariantMap{};
            auto *result = new QDBusPendingCallWatcher(bus.asyncCall(invoke,1500),this);
            connect(result,&QDBusPendingCallWatcher::finished,this,[result,bus,request] {
                bus.send(request.createReply(!result->isError())); result->deleteLater();
            });
        });
    }
public:
    Control() {
#ifdef KWIN_HAS_WINDOW_INPUT_ROUTING
        waylandServer()->seat()->enableWindowInputRouting();
#else
        legacy.setHasPointer(true); legacy.setHasKeyboard(true);
#endif
        QDBusConnection::sessionBus().registerObject("/WindowControlTrial", this, QDBusConnection::ExportAllSlots);
    }
    ~Control() override {
        QDBusConnection::sessionBus().unregisterObject("/WindowControlTrial");
        stopAll();
    }
public Q_SLOTS:
    bool Request() {
        if (!calledFromDBus() || kwinApp()->screenLockerWatcher()->isLocked()) return false;
        const auto sender = message().service();
        if (grants.contains(sender)) return false;
#ifndef KWIN_HAS_WINDOW_INPUT_ROUTING
        if (!grants.isEmpty()) return false;
#endif
        for (auto *grant : std::as_const(grants)) if (grant->pending()) return false;
        const auto pid = connection().interface()->servicePid(sender);
        if (!pid.isValid() || !pid.value()) return false;
        auto *grant = new Grant(this, sender, [this](ClientConnection *client) {
            for (auto *other : std::as_const(grants)) if (other->client() == client) return false;
            return true;
        }
#ifndef KWIN_HAS_WINDOW_INPUT_ROUTING
        ,legacy
#endif
        );
        grants.insert(sender, grant);
        connect(grant, &Grant::approved, this, [this] { showStop(); });
        connect(grant, &Grant::ended, this, [this, sender, grant] {
            if (grants.value(sender) != grant) return;
            grants.remove(sender);
            grant->deleteLater();
            for (auto *other : std::as_const(grants)) if (other->client()) return;
            if (stopControl) {stopControl->hide(); stopControl->deleteLater(); stopControl = nullptr;}
        });
        return grant->request(pid.value());
    }
    QString State() { auto *g = current(); return g ? g->State() : QStringLiteral("closed"); }
    QVariantList WindowSize() { auto *g = current(); return g ? g->WindowSize() : QVariantList{}; }
    QVariantMap Capture() { auto *g = current(); return g ? g->Capture() : QVariantMap{}; }
    bool Click(const QString &frame, int x, int y) { auto *g = current(); return g && g->Click(frame,x,y); }
    bool Drag(const QString &frame,int x1,int y1,int x2,int y2) { auto *g = current(); return g && g->Drag(frame,x1,y1,x2,y2); }
    bool Scroll(const QString &frame,int x,int y,double dx,double dy) { auto *g = current(); return g && g->Scroll(frame,x,y,dx,dy); }
    bool Key(const QString &chord) { auto *g = current(); return g && g->Key(chord); }
    bool UnicodeType(const QString &text) {
        auto *grant = current();
        if (!grant || text.size() > 512) return false;
        const bool supplementary = std::any_of(text.cbegin(), text.cend(), [](QChar c){ return c.isHighSurrogate(); });
        if (supplementary && metadata.target(grant->surface(), true).first.isEmpty()) return false;
        return grant->UnicodeType(text);
    }
    bool Type(const QString &text) { auto *g = current(); return g && g->Type(text); }
    void Stop() { if (auto *g = current()) g->stop(); }
    QStringList WindowActions() { if (current()) queryActions({},false); return {}; }
    bool ActivateWindowAction(const QString &name) { if (current() && !name.isEmpty()) queryActions(name,true); return false; }
    QString SemanticTarget(QString &path) { auto *g = current(); auto id = metadata.target(g ? g->surface() : nullptr, false); path = id.second; return id.first; }
    QString AccessibleTarget(QString &path) { auto *g = current(); auto id = metadata.target(g ? g->surface() : nullptr, true); path = id.second; return id.first; }
};
class Factory final : public PluginFactory {
    Q_OBJECT
    Q_PLUGIN_METADATA(IID PluginFactory_iid FILE "metadata.json")
    Q_INTERFACES(KWin::PluginFactory)
public:
    std::unique_ptr<Plugin> create() const override {
        if (!waylandServer() || !waylandServer()->seat() || !workspace()) return nullptr;
#ifdef KWIN_HAS_WINDOW_INPUT_ROUTING
        if (qEnvironmentVariable("NATIVE_WINDOW_CONTROL") == "1") {
            return std::make_unique<Control>();
        }
#endif
        const auto args = QCoreApplication::arguments();
        const bool privateTrial = qEnvironmentVariable("NATIVE_WINDOW_CONTROL_TRIAL") == "1" &&
            qEnvironmentVariable("WAYLAND_DISPLAY") == "wayland-kde-lab" &&
            (args.contains("--virtual") || args.contains("--x11-display"));
        if (!privateTrial) return nullptr;
        return std::make_unique<Control>();
    }
};
#include "control.moc"
