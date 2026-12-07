// SPDX-License-Identifier: GPL-2.0-or-later
#pragma once

class QImage;
namespace KWin {
class SurfaceInterface;
class Window;
}

QImage readWindowSurface(KWin::Window *window, KWin::SurfaceInterface *surface);
