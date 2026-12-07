// SPDX-License-Identifier: GPL-2.0-or-later
#include "capture.h"

#include <compositor.h>
#include <core/graphicsbufferview.h>
#include <core/rendertarget.h>
#include <core/renderviewport.h>
#include <effect/effect.h>
#include <effect/effecthandler.h>
#include <opengl/glframebuffer.h>
#include <opengl/gltexture.h>
#include <opengl/openglcontext.h>
#include <scene/itemrenderer.h>
#include <scene/surfaceitem_wayland.h>
#include <scene/workspacescene.h>
#include <wayland/surface.h>
#include <window.h>

#include <QScopeGuard>
#include <algorithm>
#include <iterator>

using namespace KWin;

// Render only the granted Wayland root item into a private framebuffer. The
// renderer imports and samples the client buffer using KWin's normal backend.
static QImage renderRoot(KWin::Window *window, KWin::SurfaceInterface *surface)
{
    if (!effects || !effects->isOpenGLCompositing()) {
        return {};
    }
    auto *item = qobject_cast<SurfaceItemWayland *>(window->surfaceItem());
    if (!item || item->surface() != surface || !item->sortedChildItems().isEmpty() ||
        !item->transform().isIdentity() || item->destinationSize() != surface->size()) {
        return {};
    }
    auto *scene = Compositor::self()->scene();
    auto *context = effects->openglContext();
    auto *previous = OpenGlContext::currentContext();
    if (!scene || !scene->renderer() || !context || !context->hasVersion(Version(3, 0)) ||
        (previous && previous != context) || !effects->makeOpenGLContextCurrent()) {
        return {};
    }
    auto restoreContext = qScopeGuard([previous] {
        if (!previous) effects->doneOpenGLContextCurrent();
    });
    if (context->currentFramebuffer()) return {};
    // Require a contiguous, unbound readback destination. Some drivers fall
    // back from glReadnPixels to glReadPixels, which has no length argument.
    GLint alignment;
    glGetIntegerv(GL_PACK_ALIGNMENT, &alignment);
    if (alignment != 1 && alignment != 2 && alignment != 4) return {};
    for (GLenum state : {GL_PACK_ROW_LENGTH, GL_PACK_SKIP_ROWS, GL_PACK_SKIP_PIXELS,
                         GL_PIXEL_PACK_BUFFER_BINDING}) {
        GLint value;
        glGetIntegerv(state, &value);
        if (value != 0) return {};
    }
    if (context->supportsPackInvert()) {
        GLboolean invert;
        glGetBooleanv(GL_PACK_INVERT_MESA, &invert);
        if (invert) return {};
    }
    GLboolean colorMask[4];
    glGetBooleanv(GL_COLOR_WRITEMASK, colorMask);
    if (glIsEnabled(GL_SCISSOR_TEST) ||
        !std::all_of(std::begin(colorMask), std::end(colorMask), [](GLboolean b) { return b == GL_TRUE; })) {
        return {};
    }
    auto texture = GLTexture::allocate(GL_RGBA8, surface->size().toSize());
    if (!texture) {
        return {};
    }
    texture->setContentTransform(OutputTransform::FlipY);
    GLFramebuffer framebuffer(texture.get());
    if (!framebuffer.valid()) {
        return {};
    }
    QImage pixels(texture->size(), QImage::Format_RGBA8888_Premultiplied);
    if (pixels.isNull()) {
        return {};
    }
    pixels.fill(Qt::transparent);
    RenderTarget target(&framebuffer);
    // The scene renderer applies the root item's own position. Its ancestors
    // are excluded because desktop contents outside this surface are private.
    RenderViewport viewport(QRectF(item->position(), item->destinationSize()), 1., target);
    auto *renderer = scene->renderer();
    renderer->beginFrame(target, viewport);
    GLfloat clearColor[4];
    glGetFloatv(GL_COLOR_CLEAR_VALUE, clearColor);
    glClearColor(0, 0, 0, 0);
    glClear(GL_COLOR_BUFFER_BIT);
    renderer->renderItem(target, viewport, item, Scene::PAINT_WINDOW_TRANSFORMED, infiniteRegion(), WindowPaintData{});
    glClearColor(clearColor[0], clearColor[1], clearColor[2], clearColor[3]);
    context->glReadnPixels(0, 0, pixels.width(), pixels.height(), GL_RGBA, GL_UNSIGNED_BYTE, pixels.sizeInBytes(), pixels.bits());
    const auto *pixmap = item->pixmap();
    const bool success = glGetError() == GL_NO_ERROR && pixmap && !pixmap->isDiscarded() &&
        pixmap->buffer() == surface->buffer() && pixmap->texture()->isValid();
    renderer->endFrame();
    return success ? pixels : QImage();
}

QImage readWindowSurface(Window *window, SurfaceInterface *surface)
{
    if (!window || !surface || window->surface() != surface || !surface->isMapped() ||
        !surface->above().isEmpty() || !surface->below().isEmpty()) {
        return {};
    }
    auto *buffer = surface->buffer();
    if (!buffer || buffer->size() != surface->size() ||
        buffer->size().width() <= 0 || buffer->size().height() <= 0 ||
        qint64(buffer->size().width()) * buffer->size().height() > 4194304 ||
        surface->bufferSourceBox() != QRectF(QPointF(), buffer->size()) ||
        surface->bufferTransform() != OutputTransform::Normal) {
        return {};
    }
    if (buffer->dmabufAttributes()) return renderRoot(window, surface);
    if (!buffer->shmAttributes()) return {};
    GraphicsBufferView view(buffer);
    return view.isNull() ? QImage() : view.image()->copy();
}
