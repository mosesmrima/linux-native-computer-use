// SPDX-License-Identifier: GPL-2.0-or-later
#pragma once

#include <QPair>
#include <QString>

namespace KWin { class SurfaceInterface; }
class GtkMetadata {
public:
    using Target = QPair<QString, QString>;
    GtkMetadata();
    ~GtkMetadata();
    Target target(KWin::SurfaceInterface *surface, bool accessibility);
    struct Registry;
private:
    Registry *registry = nullptr;
};
