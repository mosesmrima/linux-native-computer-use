// Two independent documents deliberately have the same top-level title.
#include <QtCore/QFile>
#include <QtCore/QJsonDocument>
#include <QtCore/QJsonObject>
#include <QtCore/QSocketNotifier>
#include <QtWidgets/QApplication>
#include <QtWidgets/QLineEdit>
#include <QtWidgets/QMainWindow>
#include <QtWidgets/QWidget>
#include <cstdio>

namespace {
void report(QFile &log, const QString &slot, const QString &text) {
    log.write(QJsonDocument(QJsonObject{{"slot", slot}, {"text", text}}).toJson(QJsonDocument::Compact) + '\n');
    log.flush();
}

QMainWindow *openDocument(const QString &slot, const QString &color, QFile &log) {
    auto *window = new QMainWindow;
    window->setAttribute(Qt::WA_DeleteOnClose);
    window->setWindowTitle("Quarterly report");
    window->setFixedSize(400, 200);
    auto *panel = new QWidget(window);
    window->setCentralWidget(panel);
    auto *marker = new QWidget(panel);
    marker->setGeometry(0, 0, 400, 100);
    marker->setStyleSheet("background-color: " + color);
    auto *field = new QLineEdit(slot, panel);
    field->setGeometry(10, 110, 380, 76);
    QObject::connect(field, &QLineEdit::textChanged, field, [&log, slot](const QString &s) { report(log, slot, s); });
    window->show();
    report(log, slot, field->text());
    return window;
}
}

int main(int argc, char **argv) {
    QApplication app(argc, argv);
    if (argc != 2)
        return 2;
    QFile log(QString::fromLocal8Bit(argv[1]));
    if (!log.open(QIODevice::WriteOnly | QIODevice::NewOnly))
        return 3;
    auto *target = openDocument("approved", "#00bb44", log);
    openDocument("sibling", "#cc22aa", log);
    QSocketNotifier input(fileno(stdin), QSocketNotifier::Read);
    QObject::connect(&input, &QSocketNotifier::activated, &app, [&] {
        char command[32];
        if (!std::fgets(command, sizeof(command), stdin)) {
            app.quit();
            return;
        }
        if (QByteArray(command) == "replace\n" && target) {
            target->close();
            target = nullptr;
            openDocument("replacement", "#3355ee", log);
        }
    });
    return app.exec();
}
