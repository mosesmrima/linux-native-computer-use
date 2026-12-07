// Opt-in Qt Widgets backend. Every socket gets a new, user-approved window.
#include <QtCore/QBuffer>
#include <QtCore/QDir>
#include <QtCore/QJsonDocument>
#include <QtCore/QJsonObject>
#include <QtCore/QPointer>
#include <QtCore/QTimer>
#include <QtCore/QUuid>
#include <QtDBus/QDBusConnection>
#include <QtGui/QAccessible>
#include <QtGui/QAction>
#include <QtGui/QGenericPlugin>
#include <QtGui/QInputMethodEvent>
#include <QtGui/QMouseEvent>
#include <QtNetwork/QLocalServer>
#include <QtNetwork/QLocalSocket>
#include <QtWidgets/QApplication>
#include <QtWidgets/QLineEdit>
#include <QtWidgets/QMainWindow>
#include <QtWidgets/QMenuBar>
#include <QtWidgets/QMessageBox>
#include <QtWidgets/QPlainTextEdit>
#include <QtWidgets/QPushButton>
#include <QtWidgets/QTextEdit>
#include <QtWidgets/QWidget>
#include <sys/socket.h>
#include <sys/stat.h>
#include <unistd.h>

namespace {
constexpr qsizetype MaxRequest = 65536;
constexpr qint64 MaxPixels = 8294400;

QWidget *windowFor(const QString &provider, const QString &path) {
    QDBusConnection bus(QStringLiteral("a11y"));
    if (!bus.isConnected() || !provider.startsWith(':') || provider != bus.baseService())
        return nullptr;
    const QString prefix = QStringLiteral("/org/a11y/atspi/accessible/");
    if (!path.startsWith(prefix))
        return nullptr;
    bool ok = false;
    const uint id = path.mid(prefix.size()).toUInt(&ok);
    if (!ok || path != prefix + QString::number(id))
        return nullptr;
    auto *iface = QAccessible::accessibleInterface(id);
    if (!iface || !iface->isValid())
        return nullptr;
    QWidget *widget = qobject_cast<QWidget *>(iface->object());
    if (!widget || widget->windowType() != Qt::Window || widget->parentWidget() ||
        QAccessible::queryAccessibleInterface(widget) != iface || QAccessible::uniqueId(iface) != id)
        return nullptr;
    return widget;
}

bool drawable(QWidget *widget) {
    if (widget->testAttribute(Qt::WA_PaintOnScreen) || widget->testAttribute(Qt::WA_DontShowOnScreen) ||
        widget->inherits("QOpenGLWidget") || widget->inherits("QQuickWidget") ||
        widget->inherits("QWindowContainer") || widget->inherits("QVideoWidget"))
        return false;
    for (auto *child : widget->findChildren<QWidget *>(Qt::FindDirectChildrenOnly)) {
        if (child->isWindow() || !child->isVisible())
            continue;
        if (child->testAttribute(Qt::WA_NativeWindow) || !drawable(child))
            return false;
    }
    return true;
}

QWidget *editorFor(QWidget *target, QWidget *root) {
    for (auto *w = target; w && w->window() == root; w = w->parentWidget()) {
        if (auto *edit = qobject_cast<QLineEdit *>(w))
            return edit->isEnabled() && !edit->isReadOnly() && edit->echoMode() == QLineEdit::Normal ? edit : nullptr;
        if (auto *edit = qobject_cast<QPlainTextEdit *>(w))
            return edit->isEnabled() && !edit->isReadOnly() ? edit : nullptr;
        if (auto *edit = qobject_cast<QTextEdit *>(w))
            return edit->isEnabled() && !edit->isReadOnly() ? edit : nullptr;
    }
    return nullptr;
}

class Connection final : public QObject {
public:
    Connection(QLocalSocket *client, pid_t pid) : QObject(client), socket(client), peer(pid) {
        client->setReadBufferSize(MaxRequest + 1);
        connect(client, &QLocalSocket::readyRead, this, [this] { read(); });
        connect(client, &QLocalSocket::disconnected, this, [this] {
            retire();
            socket->deleteLater();
        });
        if (client->bytesAvailable())
            read();
    }

private:
    QLocalSocket *socket;
    pid_t peer;
    QPointer<QWidget> window, editor;
    QPointer<QMessageBox> confirmation;
    QPointer<QAction> stop;
    QString provider, path, frame;
    QImage previous;
    bool attempted = false, approved = false, retiring = false;

    void send(const QJsonObject &value) {
        socket->write(QJsonDocument(value).toJson(QJsonDocument::Compact) + '\n');
    }

    void error(const QString &reason) { send({{"ok", false}, {"error", reason}}); }

    void retire() {
        if (retiring)
            return;
        retiring = true;
        approved = false;
        frame.clear();
        previous = {};
        editor.clear();
        if (window) {
            window->removeEventFilter(this);
            if (window->property("_nativeWindowBridgeOwner").value<QObject *>() == this)
                window->setProperty("_nativeWindowBridgeOwner", QVariant());
        }
        if (stop)
            stop->deleteLater();
        if (confirmation)
            confirmation->reject();
    }

    void end() {
        retire();
        socket->disconnectFromServer();
    }

    bool eventFilter(QObject *object, QEvent *event) override {
        if (object == window && (event->type() == QEvent::Hide || event->type() == QEvent::Destroy ||
                                 event->type() == QEvent::ParentChange))
            end();
        return QObject::eventFilter(object, event);
    }

    void bind(const QJsonObject &req) {
        attempted = true;
        provider = req.value("provider").toString();
        path = req.value("path").toString();
        window = windowFor(provider, path);
        if (!window || !window->isVisible() || window->isMinimized() ||
            window->property("_nativeWindowBridgeOwner").isValid() ||
            QApplication::activePopupWidget() || QApplication::activeModalWidget()) {
            error("Target unavailable or already in use");
            end();
            return;
        }
        window->setProperty("_nativeWindowBridgeOwner", QVariant::fromValue<QObject *>(this));
        window->installEventFilter(this);
        connect(window, &QObject::destroyed, this, [this] { end(); });
        auto *box = new QMessageBox(QMessageBox::Question, "Allow window control?", QString(),
                                    QMessageBox::NoButton, window);
        confirmation = box;
        box->setTextFormat(Qt::PlainText);
        box->setText(QStringLiteral("Allow the configured Codex model to see screenshots and accessible controls, click, and enter text in this window? Local controller PID %1.\n\n%2")
                         .arg(peer).arg(window->windowTitle().left(180)));
        auto *allow = box->addButton("Allow window control", QMessageBox::AcceptRole);
        auto *cancel = box->addButton(QMessageBox::Cancel);
        box->setDefaultButton(cancel);
        box->setEscapeButton(cancel);
        box->setAttribute(Qt::WA_DeleteOnClose);
        connect(box, &QDialog::finished, this, [this, box, allow] {
            confirmation.clear();
            if (retiring)
                return;
            if (box->clickedButton() != allow || !window || windowFor(provider, path) != window) {
                error("Window control was declined");
                end();
                return;
            }
            approved = true;
            if (auto *main = qobject_cast<QMainWindow *>(window.data())) {
                if (auto *bar = qobject_cast<QMenuBar *>(main->menuWidget())) {
                    stop = bar->addAction("Stop window control");
                    connect(stop, &QAction::triggered, this, [this] { end(); });
                }
            }
            send({{"ok", true}});
        });
        box->open();
    }

    bool ready() const {
        return approved && window && window->isVisible() && !window->isMinimized() &&
               windowFor(provider, path) == window && !QApplication::activeModalWidget() &&
               !QApplication::activePopupWidget();
    }

    QImage pixels() const {
        if (!ready() || qint64(window->width()) * window->height() > MaxPixels || !drawable(window))
            return {};
        // Render only this widget subtree. Occluding windows and compositor
        // decorations cannot enter the image. Normalize to logical widget pixels.
        const qreal scale = window->devicePixelRatioF();
        if (window->width() * scale * window->height() * scale > MaxPixels)
            return {};
        const QSize logical = window->size();
        auto image = window->grab().toImage().convertToFormat(QImage::Format_RGBA8888);
        image.setDevicePixelRatio(1);
        return image.size() == logical ? image : image.scaled(logical, Qt::IgnoreAspectRatio, Qt::SmoothTransformation);
    }

    void capture() {
        frame.clear();
        previous = pixels();
        QByteArray png;
        QBuffer buffer(&png);
        if (previous.isNull() || !buffer.open(QIODevice::WriteOnly) || !previous.save(&buffer, "PNG") || !ready()) {
            error("Window cannot be captured as a Qt Widgets surface");
            return;
        }
        frame = QUuid::createUuid().toString(QUuid::WithoutBraces);
        send({{"ok", true}, {"width", previous.width()}, {"height", previous.height()},
              {"frame", frame}, {"png", QString::fromLatin1(png.toBase64())}});
    }

    void click(const QJsonObject &req) {
        editor.clear();
        const QPoint point(req.value("x").toInt(-1), req.value("y").toInt(-1));
        if (frame.isEmpty() || req.value("frame").toString() != frame || !previous.rect().contains(point)) {
            error("A current window frame and valid point are required");
            return;
        }
        frame.clear();
        if (previous != pixels() || !ready()) {
            error("Window changed since capture");
            return;
        }
        QPointer<QWidget> target = window->childAt(point);
        if (!target)
            target = window;
        if (!target || target->window() != window || !target->isEnabled()) {
            error("No enabled widget at this point");
            return;
        }
        // Never allow the agent to activate our UI or app-global menu actions.
        for (QWidget *w = target; w; w = w->parentWidget()) {
            if (qobject_cast<QMenuBar *>(w) || w->inherits("QMenu")) {
                error("Menu input requires the user");
                return;
            }
        }
        const QPoint local = target->mapFrom(window, point);
        const QPoint global = target->mapToGlobal(local);
        QMouseEvent press(QEvent::MouseButtonPress, local, point, global, Qt::LeftButton, Qt::LeftButton, Qt::NoModifier);
        QApplication::sendEvent(target, &press);
        if (!target || !ready() || target->window() != window) {
            error("Target changed during click");
            return;
        }
        QMouseEvent release(QEvent::MouseButtonRelease, local, point, global, Qt::LeftButton, Qt::NoButton, Qt::NoModifier);
        QApplication::sendEvent(target, &release);
        if (target && ready())
            editor = editorFor(target, window);
        send({{"ok", true}});
    }

    void type(const QJsonObject &req) {
        const auto text = req.value("text");
        if (!text.isString() || text.toString().size() > 8192 || text.toString().contains(QChar::Null) ||
            !editor || !editor->isVisibleTo(window) || editor->window() != window || editorFor(editor, window) != editor) {
            error("Click an editable, non-password field first");
            return;
        }
        frame.clear();
        QInputMethodEvent event;
        event.setCommitString(text.toString());
        QApplication::sendEvent(editor, &event);
        send({{"ok", event.isAccepted()}});
    }

    void read() {
        while (!retiring && socket->canReadLine()) {
            if (socket->bytesToWrite() > 32768) {
                socket->abort();
                return;
            }
            auto raw = socket->readLine(MaxRequest + 1);
            if (raw.size() > MaxRequest || !raw.endsWith('\n')) {
                end();
                return;
            }
            const auto req = QJsonDocument::fromJson(raw).object();
            const QString op = req.value("op").toString();
            if (!attempted && op == "bind")
                bind(req);
            else if (!ready()) {
                error("Window permission is unavailable");
                end();
            } else if (op == "capture")
                capture();
            else if (op == "click")
                click(req);
            else if (op == "type")
                type(req);
            else
                error("Unknown window operation");
        }
        if (socket->bytesAvailable() >= MaxRequest)
            end();
    }
};

class Server final : public QObject {
public:
    void start() {
        if (!qobject_cast<QApplication *>(QCoreApplication::instance()) ||
            QGuiApplication::platformName() != "wayland")
            return;
        const QByteArray runtime = qgetenv("XDG_RUNTIME_DIR");
        struct stat dir;
        if (!runtime.startsWith('/') || lstat(runtime.constData(), &dir) != 0 || !S_ISDIR(dir.st_mode) ||
            dir.st_uid != getuid() || (dir.st_mode & 0077))
            return;
        server.setSocketOptions(QLocalServer::UserAccessOption);
        connect(&server, &QLocalServer::newConnection, this, [this] {
            while (auto *client = server.nextPendingConnection()) {
                ucred creds{};
                socklen_t length = sizeof(creds);
                if (getsockopt(client->socketDescriptor(), SOL_SOCKET, SO_PEERCRED, &creds, &length) != 0 ||
                    creds.uid != getuid()) {
                    client->deleteLater();
                    continue;
                }
                new Connection(client, creds.pid);
            }
        });
        server.listen(QString::fromLocal8Bit(runtime) + "/native-window-bridge-" +
                      QString::number(QCoreApplication::applicationPid()) + ".sock");
    }
private:
    QLocalServer server;
};
}

class WindowBridgePlugin final : public QGenericPlugin {
    Q_OBJECT
    Q_PLUGIN_METADATA(IID QGenericPluginFactoryInterface_iid FILE "metadata.json")
public:
    QObject *create(const QString &key, const QString &) override {
        if (key.compare("native-window-bridge", Qt::CaseInsensitive))
            return nullptr;
        auto *service = new Server;
        QTimer::singleShot(0, service, [service] { service->start(); });
        return service;
    }
};
#include "bridge.moc"
