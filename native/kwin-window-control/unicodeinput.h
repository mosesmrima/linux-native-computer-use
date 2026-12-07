// SPDX-License-Identifier: GPL-2.0-or-later
#pragma once

#include <QByteArray>
#include <QList>
#include <QString>
#include <optional>

struct UnicodeKeyChunk {
    QByteArray map;
    QList<quint32> keys;
};

// Prepare every map and key before changing the selected client's keyboard.
std::optional<QList<UnicodeKeyChunk>> prepareUnicode(const QString &text);
