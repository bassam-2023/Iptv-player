#pragma once
// A QOpenGLWidget that renders libmpv frames through its
// OpenGL render API. Frames stay on the GPU (NVDEC to a GL texture, no copy back to system RAM), so
// Qt can composite overlay widgets on top.
//
// mpv's update callback fires on mpv's render thread, so the redraw hops to the GUI thread first.
// Touching GL from the callback thread would crash or render nothing.

#include "player/mpv_client.h"

#include <QOpenGLWidget>

#include <atomic>

class MpvGlWidget : public QOpenGLWidget {
    Q_OBJECT
public:
    explicit MpvGlWidget(const MpvOptions &options, QWidget *parent = nullptr);
    ~MpvGlWidget() override;

    MpvClient *mpv() const { return m_mpv; }
    bool hasRenderContext() const { return m_ctx != nullptr; }
    // True while a new mpv frame is signalled or queued but not rendered yet. An overlay repaint
    // issued now would land in the same window repaint as that frame.
    bool framePending() const { return m_updatePending.load() || m_frameDue; }

    void shutdown();  // frees the render context, then terminates mpv; idempotent

signals:
    void renderReady();  // the render context exists, so mpv can open a video output

protected:
    void initializeGL() override;
    void paintGL() override;

private:
    static void onMpvUpdate(void *self);
    void requestUpdate();
    void freeRenderContext();

    MpvClient *m_mpv = nullptr;
    mpv_render_context *m_ctx = nullptr;
    std::atomic_bool m_updatePending{false};
    bool m_frameDue = false;
    bool m_shuttingDown = false;
};
