// Films the first run for the README's demo video: the sign-in dialog typed into, then the window going to Live TV and playing a
// channel. Nothing reaches the screen: the dialog part runs on the offscreen platform, and the window part is shown clipped to one
// pixel, at opacity 0, under every other window, without focus. Muted. Every frame is piped raw into ffmpeg from PATH.
//
//   iptv_bench demo signin OUT.mp4 HOST USER PASS     (offscreen)
//   iptv_bench demo app OUT.mp4 HOST USER PASS
//
// HOST may be a made-up address: run it with HTTP_PROXY pointing at a stand-in that answers for it, so nothing leaves the machine.

#include "config.h"
#include "player/controller.h"
#include "player/gl_widget.h"
#include "player/mpv_api.h"
#include "startup.h"
#include "ui/live_browser.h"
#include "ui/login.h"
#include "ui/main_window.h"
#include "ui/theme.h"
#include "xtream/client.h"
#include "home_probe.h"

#include <QApplication>
#include <QBackingStore>
#include <QElapsedTimer>
#include <QEventLoop>
#include <QLineEdit>
#include <QListWidget>
#include <QPainter>
#include <QPainterPath>
#include <QProcess>
#include <QPushButton>
#include <QRadialGradient>
#include <QTimer>

#include <windows.h>

#include <cmath>
#include <functional>

namespace {

constexpr int W = 1920;
constexpr int H = 1080;
constexpr int FPS = 30;

void spin(int ms)
{
    QEventLoop loop;
    QTimer::singleShot(ms, &loop, &QEventLoop::quit);
    loop.exec();
}

double ease(double t)
{
    t = std::clamp(t, 0.0, 1.0);
    return t < 0.5 ? 4 * t * t * t : 1 - std::pow(-2 * t + 2, 3) / 2;
}

// Frames go to ffmpeg at a fixed rate; a slow frame is written as often as the clock says, so the video keeps real time.
class Recorder {
public:
    explicit Recorder(const QString &out)
    {
        m_ff.setProcessChannelMode(QProcess::ForwardedErrorChannel);
        m_ff.start(QStringLiteral("ffmpeg"), {QStringLiteral("-y"), QStringLiteral("-loglevel"), QStringLiteral("error"), QStringLiteral("-f"),
                                               QStringLiteral("rawvideo"), QStringLiteral("-pix_fmt"), QStringLiteral("bgra"), QStringLiteral("-s"),
                                               QStringLiteral("%1x%2").arg(W).arg(H), QStringLiteral("-r"), QString::number(FPS), QStringLiteral("-i"),
                                               QStringLiteral("-"), QStringLiteral("-c:v"), QStringLiteral("libx264"), QStringLiteral("-preset"),
                                               QStringLiteral("veryfast"), QStringLiteral("-crf"), QStringLiteral("12"), QStringLiteral("-pix_fmt"),
                                               QStringLiteral("yuv420p"), out});
        m_ff.waitForStarted();
        m_clock.start();
    }
    ~Recorder()
    {
        m_ff.closeWriteChannel();
        m_ff.waitForFinished(120000);
    }
    void frame(const QImage &img)
    {
        const qint64 due = m_clock.elapsed() * FPS / 1000 + 1;
        while (m_written < due) {
            m_ff.write(reinterpret_cast<const char *>(img.constBits()), img.sizeInBytes());
            m_ff.waitForBytesWritten(-1);
            ++m_written;
        }
    }
    double seconds() const { return m_clock.elapsed() / 1000.0; }

private:
    QProcess m_ff;
    QElapsedTimer m_clock;
    qint64 m_written = 0;
};

// A pointer that glides to where the next click goes.
struct Cursor {
    QPointF pos{1500, 820};
    QPointF from, to;
    double start = -1, length = 0.6;
    double clickAt = -1;
    bool shown = false;

    void moveTo(QPointF target, double now, double seconds = 0.6)
    {
        from = pos;
        to = target;
        start = now;
        length = seconds;
        shown = true;
    }
    void tick(double now)
    {
        if (start >= 0)
            pos = from + (to - from) * ease((now - start) / length);
    }
    void paint(QPainter &p, double now) const
    {
        if (!shown)
            return;
        p.save();
        p.setRenderHint(QPainter::Antialiasing);
        if (clickAt >= 0 && now - clickAt < 0.45) {
            const double k = (now - clickAt) / 0.45;
            p.setPen(Qt::NoPen);
            p.setBrush(QColor(255, 255, 255, static_cast<int>(110 * (1 - k))));
            p.drawEllipse(pos, 10 + 26 * k, 10 + 26 * k);
        }
        p.translate(pos);
        p.scale(1.35, 1.35);
        QPainterPath arrow;
        arrow.moveTo(0, 0);
        arrow.lineTo(0, 17);
        arrow.lineTo(4.2, 13);
        arrow.lineTo(7.2, 19.5);
        arrow.lineTo(9.8, 18.3);
        arrow.lineTo(6.9, 12);
        arrow.lineTo(12.3, 12);
        arrow.closeSubpath();
        p.translate(1.2, 1.6);
        p.fillPath(arrow, QColor(0, 0, 0, 90));
        p.translate(-1.2, -1.6);
        p.setPen(QPen(QColor(20, 20, 20), 1.1));
        p.setBrush(Qt::white);
        p.drawPath(arrow);
        p.restore();
    }
};

// The app's room: near-black with the design's orange and blue glows.
void paintRoom(QPainter &p)
{
    p.fillRect(0, 0, W, H, QColor(0x07, 0x07, 0x0A));
    QRadialGradient orange(QPointF(W * 0.18, H * 0.95), W * 0.55);
    orange.setColorAt(0, QColor(0xFF, 0x6A, 0x2B, 90));
    orange.setColorAt(1, QColor(0xFF, 0x6A, 0x2B, 0));
    p.fillRect(0, 0, W, H, orange);
    QRadialGradient blue(QPointF(W * 0.88, H * 0.08), W * 0.5);
    blue.setColorAt(0, QColor(0x2C, 0x5B, 0xFF, 80));
    blue.setColorAt(1, QColor(0x2C, 0x5B, 0xFF, 0));
    p.fillRect(0, 0, W, H, blue);
}

void typeInto(QLineEdit *edit, const QString &text, const std::function<void()> &frame, int msPerChar)
{
    edit->setFocus(Qt::MouseFocusReason);
    for (const QChar c : text) {
        edit->insert(QString(c));
        QElapsedTimer t;
        t.start();
        while (t.elapsed() < msPerChar) {
            frame();
            spin(5);
        }
    }
}

// A translucent top-level as it looks over whatever is behind it: grab() would fill its shadow margin black.
QPixmap grabClear(QWidget *w)
{
    QPixmap pix(w->size());
    pix.fill(Qt::transparent);
    w->render(&pix, QPoint(), QRegion(), QWidget::DrawChildren);
    return pix;
}

int demoSignin(const QString &out, const QString &host, const QString &user, const QString &pass)
{
    startup::allowRealProviders();  // the made-up host goes through the stand-in by HTTP_PROXY; offscreen, so nothing shows
    Recorder rec(out);
    Cursor cursor;
    QImage canvas(W, H, QImage::Format_ARGB32_Premultiplied);

    ProfileDialog dialog(nullptr, std::nullopt, QStringLiteral("Add your IPTV profile"));
    QWidget *splash = nullptr;
    double dialogShownAt = -1;
    const auto frame = [&] {
        const double now = rec.seconds();
        cursor.tick(now);
        QPainter p(&canvas);
        paintRoom(p);
        if (splash && splash->isVisible()) {
            const QPixmap pix = grabClear(splash);
            p.drawPixmap((W - pix.width() / pix.devicePixelRatio()) / 2, (H - pix.height() / pix.devicePixelRatio()) / 2, pix);
        } else if (dialog.isVisible()) {
            const QPixmap pix = grabClear(&dialog);
            const double fade = ease((now - dialogShownAt) / 0.35);
            p.setOpacity(fade);
            const QPointF at((W - pix.width()) / 2.0, (H - pix.height()) / 2.0 + 18 * (1 - fade));
            // Only the card: offscreen, the dialog's see-through margin comes out solid. Its shadow is drawn here instead.
            if (QWidget *card = dialog.findChild<QWidget *>(QStringLiteral("LoginCard"))) {
                const QRectF cr = QRectF(card->mapTo(&dialog, QPoint()), card->size()).translated(at);
                p.setRenderHint(QPainter::Antialiasing);
                p.setPen(Qt::NoPen);
                for (int i = 1; i <= 24; ++i) {
                    p.setBrush(QColor(0, 0, 0, 7));
                    p.drawRoundedRect(cr.adjusted(-i, -i + 14, i, i + 14), 22 + i, 22 + i);
                }
                QPainterPath clip;
                clip.addRoundedRect(cr, 22, 22);
                p.setClipPath(clip);
                p.drawPixmap(at, pix);
                p.setClipping(false);
            } else {
                p.drawPixmap(at, pix);
            }
            p.setOpacity(1);
        }
        cursor.paint(p, now);
        p.end();
        rec.frame(canvas);
    };
    const auto hold = [&](int ms) {
        QElapsedTimer t;
        t.start();
        while (t.elapsed() < ms) {
            frame();
            spin(5);
        }
    };
    const auto centerOf = [&](QWidget *w) { return QPointF(w->mapTo(&dialog, w->rect().center())) + QPointF((W - dialog.width()) / 2.0, (H - dialog.height()) / 2.0); };

    hold(250);
    dialog.open();
    dialog.activateWindow();
    dialogShownAt = rec.seconds();
    hold(500);
    // In the order the dialog lays them out.
    QList<std::pair<QLineEdit *, QString>> fields{{dialog.edName, QStringLiteral("My IPTV")}, {dialog.edHost, host}, {dialog.edUser, user}, {dialog.edPass, pass}};
    std::sort(fields.begin(), fields.end(), [](const auto &a, const auto &b) { return a.first->mapToGlobal(QPoint()).y() < b.first->mapToGlobal(QPoint()).y(); });
    for (const auto &[edit, text] : fields) {
        if (!edit->isVisible())
            continue;
        cursor.moveTo(centerOf(edit) + QPointF(-edit->width() / 2.0 + 60, 4), rec.seconds(), 0.35);
        hold(380);
        cursor.clickAt = rec.seconds();
        typeInto(edit, text, frame, text.size() > 20 ? 38 : 70);
        hold(150);
    }
    cursor.moveTo(centerOf(dialog.btnOk) + QPointF(6, 6), rec.seconds(), 0.45);
    hold(520);
    cursor.clickAt = rec.seconds();
    bool done = false;
    QObject::connect(&dialog, &QDialog::finished, [&](int) { done = true; });
    dialog.btnOk->click();
    QElapsedTimer t;
    t.start();
    while (!done && t.elapsed() < 10000) {
        frame();
        spin(5);
    }
    if (dialog.result() != QDialog::Accepted) {
        fputs("demo: sign-in was not accepted\n", stderr);
        return 3;
    }
    cursor.shown = false;
    auto *s = new ConnectingSplash(dialog.profile()->name, xtream::XtreamClient(host, user, pass).displayHost());
    s->showCentered();
    splash = s;
    hold(1400);
    return 0;
}

void showHidden(QWidget *w)
{
    w->setWindowFlags(w->windowFlags() | Qt::Tool | Qt::WindowStaysOnBottomHint | Qt::WindowDoesNotAcceptFocus | Qt::WindowTransparentForInput);
    w->setAttribute(Qt::WA_ShowWithoutActivating, true);
    w->setWindowOpacity(0.0);
    w->show();
    SetWindowRgn(reinterpret_cast<HWND>(w->winId()), CreateRectRgn(0, 0, 1, 1), TRUE);
}

int demoApp(const QString &out, const QString &host, const QString &user, const QString &pass)
{
    config::Config cfg = config::loadConfig();
    cfg.player.mute = true;
    const QString name = QStringLiteral("My IPTV");
    config::saveProfiles({config::Profile{name, host, user, pass}});
    cfg.state.activeProfile = name;
    cfg.state.lastStreamId = 0;
    auto client = std::make_shared<xtream::XtreamClient>(host, user, pass);
    MainWindow w(&cfg, client);
    w.setAccountInfo(client->authenticate());
    w.resize(W, H);
    w.move(0, 0);
    showHidden(&w);
    w.startAfterSignIn();
    spin(1500);  // categories and the Home page's tiles

    Recorder rec(out);
    Cursor cursor;
    QImage canvas(W, H, QImage::Format_ARGB32_Premultiplied);
    const auto frame = [&] {
        const double now = rec.seconds();
        cursor.tick(now);
        QPainter p(&canvas);
        if (auto *store = dynamic_cast<QImage *>(w.backingStore()->paintDevice()))
            p.drawImage(0, 0, *store);
        MpvGlWidget *video = w.videoWidget();
        if (video && video->isVisible() && video->width() > 0) {
            const QImage fb = video->grabFramebuffer();
            p.drawImage(QRect(video->mapTo(&w, QPoint(0, 0)), video->size()), fb);
        }
        cursor.paint(p, now);
        p.end();
        rec.frame(canvas);
    };
    const auto hold = [&](int ms) {
        QElapsedTimer t;
        t.start();
        while (t.elapsed() < ms) {
            frame();
            spin(5);
        }
    };
    const auto centerOf = [&](QWidget *c) { return QPointF(c->mapTo(&w, c->rect().center())); };

    hold(900);
    QPushButton *live = nullptr;
    for (QPushButton *b : w.findChildren<QPushButton *>())
        if (b->text() == QStringLiteral("Live TV") && b->isVisible())
            live = b;
    cursor.shown = true;
    if (live) {
        cursor.moveTo(centerOf(live) + QPointF(4, 6), rec.seconds(), 0.6);
        hold(650);
        cursor.clickAt = rec.seconds();
    }
    w.homePage()->goLive();
    hold(1100);
    QListWidget *tiles = w.categoryGrid()->list();
    QListWidgetItem *sports = nullptr;
    for (int i = 0; i < tiles->count() && !sports; ++i) {
        QListWidgetItem *item = tiles->item(i);
        for (int role : {int(Qt::DisplayRole), int(Qt::UserRole), int(Qt::UserRole) + 1, int(Qt::UserRole) + 2})
            if (item->data(role).toString().contains(QStringLiteral("Sports")) || item->data(role).toString() == QStringLiteral("1"))
                sports = item;
    }
    if (sports) {
        const QRect r = tiles->visualItemRect(sports);
        cursor.moveTo(QPointF(tiles->viewport()->mapTo(&w, r.center())), rec.seconds(), 0.6);
        hold(650);
        cursor.clickAt = rec.seconds();
        emit tiles->itemClicked(sports);
    } else {
        w.openCategory(QStringLiteral("1"));
    }
    QElapsedTimer t;
    t.start();
    while (w.channelList()->count() == 0 && t.elapsed() < 8000) {
        frame();
        spin(5);
    }
    hold(900);
    QListWidget *list = w.channelList();
    const QRect row = list->visualItemRect(list->item(0));
    cursor.moveTo(QPointF(list->viewport()->mapTo(&w, row.center())) - QPointF(row.width() / 4.0, 0), rec.seconds(), 0.6);
    hold(650);
    cursor.clickAt = rec.seconds();
    w.playStream(w.channels().at(0));
    hold(500);
    cursor.moveTo(QPointF(W * 0.62, H * 0.93), rec.seconds(), 0.9);
    hold(5200);
    w.controller()->stop();
    w.videoWidget()->shutdown();
    return 0;
}

}  // namespace

int benchDemo(int argc, char **argv)
{
    SetErrorMode(SEM_FAILCRITICALERRORS | SEM_NOGPFAULTERRORBOX | SEM_NOOPENFILEERRORBOX);
    if (argc != 7) {
        fputs("usage: iptv_bench demo signin|app OUT.mp4 HOST USER PASS\n", stderr);
        return 64;
    }
    const bool signin = qstrcmp(argv[2], "signin") == 0;
    if (signin)
        qputenv("QT_QPA_PLATFORM", "offscreen");
    QCoreApplication::setAttribute(Qt::AA_ShareOpenGLContexts);
    QApplication app(argc, argv);
    app.setQuitOnLastWindowClosed(false);
    config::Config cfg = config::loadConfig();
    theme::setAccent(cfg.ui.accent);
    theme::applyTheme(&app);
    const QString out = QString::fromLocal8Bit(argv[3]);
    const QString host = QString::fromLocal8Bit(argv[4]);
    const QString user = QString::fromLocal8Bit(argv[5]);
    const QString pass = QString::fromLocal8Bit(argv[6]);
    int code = 0;
    if (signin) {
        code = demoSignin(out, host, user, pass);
    } else {
        QString error;
        if (!loadMpvApi(qEnvironmentVariable("IPTV_LIBMPV", QCoreApplication::applicationDirPath() + QStringLiteral("/../deps/libmpv/libmpv-2.dll")), &error))
            return 2;
        code = demoApp(out, host, user, pass);
    }
    fflush(nullptr);
    TerminateProcess(GetCurrentProcess(), static_cast<UINT>(code));
    return code;
}
