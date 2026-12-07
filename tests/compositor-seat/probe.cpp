// KWin 6.3 compatibility probe. This plugin never sends an input event.
#include <plugin.h>
#include <wayland/seat.h>
#include <wayland_server.h>

#include <QCoreApplication>

class SeatProbe final : public KWin::PluginFactory {
    Q_OBJECT
    Q_PLUGIN_METADATA(IID PluginFactory_iid FILE "metadata.json")
    Q_INTERFACES(KWin::PluginFactory)
public:
    std::unique_ptr<KWin::Plugin> create() const override
    {
        if (!QCoreApplication::arguments().contains("--virtual") ||
            qEnvironmentVariable("WAYLAND_DISPLAY") != "wayland-kde-lab")
            return nullptr;
        auto probe = std::make_unique<KWin::Plugin>();
        auto *seat = new KWin::SeatInterface(KWin::waylandServer()->display(),
                                              QStringLiteral("window-control-probe"), probe.get());
        seat->setHasPointer(true);
        seat->setHasKeyboard(true);
        return probe;
    }
};
#include "probe.moc"
