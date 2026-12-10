#include "player/gl_widget.h"

#include "logging.h"
#include "perf_trace.h"

#include <QMetaObject>
#include <QOpenGLContext>

namespace {

void *getProcAddress(void *, const char *name)
{
    QOpenGLContext *gl = QOpenGLContext::currentContext();
    return gl ? reinterpret_cast<void *>(gl->getProcAddress(name)) : nullptr;
}

}  // namespace

MpvGlWidget::MpvGlWidget(const MpvOptions &options, QWidget *parent) : QOpenGLWidget(parent), m_mpv(new MpvClient(options, this)) {}

MpvGlWidget::~MpvGlWidget()
{
    shutdown();
}

void MpvGlWidget::initializeGL()
{
    perf_trace::mark("gl_init_start");
    // Called again if the GL context is re-created, when the top-level window is rebuilt for
    // Picture-in-Picture. The old render context went with the old GL context's aboutToBeDestroyed.
    if (m_ctx) {
        qCWarning(lcGlWidget) << "initializeGL: stale render context present; dropping it.";
        m_ctx = nullptr;
    }
    if (!m_mpv->valid())
        return;
    mpv_opengl_init_params glInit{getProcAddress, nullptr};
    mpv_render_param params[] = {
        {MPV_RENDER_PARAM_API_TYPE, const_cast<char *>(MPV_RENDER_API_TYPE_OPENGL)},
        {MPV_RENDER_PARAM_OPENGL_INIT_PARAMS, &glInit},
        {MPV_RENDER_PARAM_INVALID, nullptr},
    };
    if (mpvapi.render_context_create(&m_ctx, m_mpv->handle(), params) < 0) {
        qCCritical(lcGlWidget) << "mpv render context failed.";
        m_ctx = nullptr;
        return;
    }
    mpvapi.render_context_set_update_callback(m_ctx, &MpvGlWidget::onMpvUpdate, this);
    // Free the render context right before this GL context goes, while it can still be made
    // current. This is what keeps libmpv from crashing when the GL context goes away.
    connect(context(), &QOpenGLContext::aboutToBeDestroyed, this, &MpvGlWidget::freeRenderContext, Qt::DirectConnection);
    qCInfo(lcGlWidget) << "mpv render context initialized (OpenGL).";
    perf_trace::mark("gl_init_end");
    emit renderReady();
}

void MpvGlWidget::paintGL()
{
    m_frameDue = false;
    if (!m_ctx || m_shuttingDown)
        return;
    const qreal ratio = devicePixelRatioF();
    mpv_opengl_fbo fbo{static_cast<int>(defaultFramebufferObject()), qMax(1, qRound(width() * ratio)),
                       qMax(1, qRound(height() * ratio)), 0};
    int flipY = 1;
    // By default render() sleeps until the frame's display time, and paintGL runs on the GUI thread,
    // so the whole UI would run at the video's rate. mpv's VO thread already hands frames over on
    // schedule. Measured on 4K HEVC: 0 dropped, delayed or mistimed, and paintGL under 1 ms.
    int blockForTargetTime = 0;
    mpv_render_param params[] = {
        {MPV_RENDER_PARAM_OPENGL_FBO, &fbo},
        {MPV_RENDER_PARAM_FLIP_Y, &flipY},
        {MPV_RENDER_PARAM_BLOCK_FOR_TARGET_TIME, &blockForTargetTime},
        {MPV_RENDER_PARAM_INVALID, nullptr},
    };
    mpvapi.render_context_render(m_ctx, params);
    perf_trace::mark("first_render");
}

// mpv's render thread: only ask the GUI thread for a repaint, at most one queued at a time, so a
// briefly busy GUI thread doesn't come back to a backlog of stale frames.
void MpvGlWidget::onMpvUpdate(void *self)
{
    auto *w = static_cast<MpvGlWidget *>(self);
    if (!w->m_shuttingDown && !w->m_updatePending.exchange(true))
        QMetaObject::invokeMethod(w, [w] { w->requestUpdate(); }, Qt::QueuedConnection);
}

void MpvGlWidget::requestUpdate()
{
    m_updatePending = false;
    if (!m_ctx || m_shuttingDown)
        return;
    m_frameDue = true;
    QWidget *win = window();
    if (win && win->isMinimized()) {
        // update() doesn't repaint a minimized window, and mpv stalls without a render.
        makeCurrent();
        paintGL();
        doneCurrent();
    } else {
        update();
    }
}

void MpvGlWidget::freeRenderContext()
{
    if (!m_ctx)
        return;
    mpv_render_context *ctx = m_ctx;
    m_ctx = nullptr;
    makeCurrent();
    mpvapi.render_context_set_update_callback(ctx, nullptr, nullptr);
    mpvapi.render_context_free(ctx);
    doneCurrent();
}

void MpvGlWidget::shutdown()
{
    if (m_shuttingDown)
        return;
    m_shuttingDown = true;
    freeRenderContext();
    m_mpv->shutdown();
}
