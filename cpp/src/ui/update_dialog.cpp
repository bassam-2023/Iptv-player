#include "ui/update_dialog.h"

#include "logging.h"
#include "perf_trace.h"
#include "ui/ambient.h"
#include "ui/theme.h"
#include "ui/workers.h"

#include <QCloseEvent>
#include <QDesktopServices>
#include <QFrame>
#include <QHBoxLayout>
#include <QLabel>
#include <QPainter>
#include <QProgressBar>
#include <QPushButton>
#include <QStyle>
#include <QTextEdit>
#include <QTimer>
#include <QUrl>
#include <QVBoxLayout>

#include <cmath>

namespace {

// The download's progress: a 6 px line, a faint track and the room's gradient. Not knowing the size yet (maximum 0), a third of it
// slides along.
class ProgressLine : public QProgressBar {
public:
    ProgressLine()
    {
        setTextVisible(false);
        setFixedHeight(6);
        m_tick.setInterval(33);
        connect(&m_tick, &QTimer::timeout, this, [this] {
            m_phase = std::fmod(m_phase + 0.02, 1.0);
            update();
        });
        connect(&ambient::room(), &ambient::Room::changed, this, qOverload<>(&QWidget::update));
    }

protected:
    void paintEvent(QPaintEvent *) override
    {
        QPainter p(this);
        p.setRenderHint(QPainter::Antialiasing, true);
        p.setPen(Qt::NoPen);
        const QRectF track(rect());
        const double r = track.height() / 2.0;
        p.setBrush(QColor(255, 255, 255, 31));
        p.drawRoundedRect(track, r, r);
        const bool known = maximum() > minimum();
        if (known != m_tick.isActive()) {
            // The timer runs only while the size is unknown.
            if (known)
                m_tick.stop();
            else
                m_tick.start();
        }
        QRectF fill = track;
        if (known) {
            fill.setWidth(track.width() * (value() - minimum()) / double(maximum() - minimum()));
        } else {
            const double w = track.width() / 3.0;
            fill = QRectF(-w + (track.width() + w) * m_phase, 0, w, track.height()).intersected(track);
        }
        if (fill.width() <= 0)
            return;
        p.setBrush(ambient::room().gradient(QRectF(0, 0, track.width(), track.height())));
        p.drawRoundedRect(fill, r, r);
    }
    void hideEvent(QHideEvent *event) override
    {
        QProgressBar::hideEvent(event);
        m_tick.stop();
    }

private:
    QTimer m_tick;
    double m_phase = 0.0;
};

ambient::FacePushButton *faceKey(const QString &text, const QString &kind)
{
    auto *button = new ambient::FacePushButton(text);
    button->setProperty("variant", QStringLiteral("face"));
    button->setIconKind(kind);
    button->setCursor(Qt::PointingHandCursor);
    return button;
}

}  // namespace

UpdateDialog::UpdateDialog(const updater::UpdateInfo &info, QWidget *parent, const updater::Feed &feed)
    : dialogs::CardDialog(parent, QStringLiteral("IPTV Player %1 is available").arg(info.version), QStringLiteral("update")), m_info(info), m_feed(feed),
      m_cancelled(std::make_shared<std::atomic_bool>(false))
{
    setWindowTitle(QStringLiteral("Update available"));
    setModal(false);  // the app stays usable while it downloads
    m_title->setObjectName(QStringLiteral("UpdateTitle"));

    auto *sub = addText(QStringLiteral("You have %1. The update installs in the background and reopens the app.").arg(updater::currentVersion()));
    sub->setObjectName(QStringLiteral("UpdateSub"));

    auto *notes = new QTextEdit;
    notes->setObjectName(QStringLiteral("UpdateNotes"));
    notes->setReadOnly(true);
    notes->setFrameShape(QFrame::NoFrame);
    notes->setFont(theme::font(14));
    notes->document()->setDocumentMargin(12);
    QPalette notesPalette = notes->palette();
    notesPalette.setColor(QPalette::Link, QColor(0x8F, 0xD3, 0xFF));  // a link must read on the black panel
    notes->setPalette(notesPalette);
    if (!info.notes.isEmpty())
        notes->setMarkdown(info.notes);  // release notes are GitHub markdown
    else
        notes->setPlainText(QStringLiteral("No release notes for this version."));
    notes->setMinimumHeight(150);
    body->addWidget(notes, 1);

    // What's happening, over the progress line.
    auto *state = new QWidget;
    auto *sl = new QVBoxLayout(state);
    sl->setContentsMargins(0, 0, 0, 0);
    sl->setSpacing(8);
    status = new QLabel;
    status->setObjectName(QStringLiteral("UpdateStatus"));
    status->setFont(theme::font(14));
    status->setWordWrap(true);
    status->hide();
    sl->addWidget(status);
    progress = new ProgressLine;
    progress->hide();
    sl->addWidget(progress);
    body->addWidget(state);

    btnGithub = faceKey(QStringLiteral("View on GitHub"), QStringLiteral("open_web"));
    btnLater = faceKey(QStringLiteral("Later"), QString());
    btnUpdate = faceKey(QStringLiteral("Update now"), QStringLiteral("update"));
    btnUpdate->setDefault(true);
    // In a QDialog every button is auto-default, and Enter presses whichever holds focus. Only "Update now" is the primary action.
    for (QPushButton *button : {btnGithub, btnLater})
        button->setAutoDefault(false);
    for (QPushButton *button : {btnGithub, btnLater, btnUpdate})
        buttons->addWidget(button);

    connect(btnUpdate, &QPushButton::clicked, this, &UpdateDialog::onUpdate);
    connect(btnGithub, &QPushButton::clicked, this, &UpdateDialog::openPage);
    connect(btnLater, &QPushButton::clicked, this, &UpdateDialog::reject);
    connect(this, &UpdateDialog::downloadProgress, this, &UpdateDialog::setProgress, Qt::QueuedConnection);
    btnUpdate->setFocus();
}

void UpdateDialog::setStatus(const QString &text, bool error)
{
    status->setText(text);
    status->setVisible(!text.isEmpty());
    const QString tone = error ? QStringLiteral("error") : QString();
    if (status->property("tone").toString() != tone) {
        status->setProperty("tone", tone);
        status->style()->unpolish(status);
        status->style()->polish(status);
    }
}

void UpdateDialog::openPage()
{
    if (perf_trace::hidden())  // a test run opens nothing on the user's desktop
        return;
    if (!QDesktopServices::openUrl(QUrl(m_info.pageUrl)))
        qCDebug(lcMain) << "Could not open release page";
}

void UpdateDialog::setProgress(qint64 done, qint64 total)
{
    if (m_cancelled->load())
        return;
    const double mb = static_cast<double>(done) / 1048576.0;
    if (total > 0) {
        // A QProgressBar holds ints, and an installer is far from their limit.
        progress->setMaximum(static_cast<int>(total));
        progress->setValue(static_cast<int>(done));
        setStatus(QStringLiteral("Downloading…  %1%   (%2 of %3 MB)").arg(QString::number(done * 100 / total), QString::number(mb, 'f', 1), QString::number(static_cast<double>(total) / 1048576.0, 'f', 1)));
    } else {
        progress->setMaximum(0);  // indeterminate
        setStatus(QStringLiteral("Downloading…  %1 MB").arg(QString::number(mb, 'f', 1)));
    }
}

void UpdateDialog::setDownloading(bool on)
{
    m_downloading = on;
    btnUpdate->setEnabled(!on);
    btnGithub->setEnabled(!on);
    // "Later" turns into a real Cancel while the download runs.
    btnLater->setText(on ? QStringLiteral("Cancel download") : QStringLiteral("Later"));
    progress->setVisible(on);
}

void UpdateDialog::onUpdate()
{
    if (!m_info.downloadUrl) {
        // No installer asset on this release: send them to the page.
        openPage();
        reject();
        return;
    }
    // A fresh flag: an earlier, cancelled attempt may still be running, and it keeps its own.
    m_cancelled = std::make_shared<std::atomic_bool>(false);
    setDownloading(true);
    progress->setMaximum(0);
    setStatus(QStringLiteral("Starting download…"));
    const std::shared_ptr<std::atomic_bool> cancelled = m_cancelled;
    workers::runAsync(
        this,
        [this, url = *m_info.downloadUrl, info = m_info, feed = m_feed, cancelled] {
            // Signals may be emitted from any thread, and this object outlives the wait for this job or the job's result is dropped;
            // the worker pool is drained before the app exits. The flag stops it at its next chunk.
            const QPointer<UpdateDialog> self(this);
            const updater::Progress report = [self, cancelled](qint64 done, qint64 total) {
                if (!cancelled->load() && self)
                    emit self->downloadProgress(done, total);
            };
            const QString path = updater::downloadInstaller(url, report, 30.0, info, [cancelled] { return cancelled->load(); }, feed);
            if (cancelled->load()) {
                // Closed while the last bytes arrived: nobody will run it, even if the dialog has gone.
                updater::discardDownload(path);
                throw updater::UpdateCancelled(QStringLiteral("Download cancelled."));
            }
            return path;
        },
        [this, cancelled](const QString &path) {
            if (cancelled != m_cancelled)
                return;
            onDownloaded(path);
        },
        [this, cancelled](const std::exception_ptr &error) {
            if (cancelled != m_cancelled)
                return;
            onError(error);
        });
}

void UpdateDialog::onDownloaded(const QString &path)
{
    if (m_cancelled->load() || !isVisible()) {
        // Closed while the last bytes arrived: never launch behind the user's back. Throw the file away instead.
        updater::discardDownload(path);
        return;
    }
    setStatus(QStringLiteral("Starting installer…"));
    try {
        updater::launchInstaller(path);
    } catch (...) {
        updater::discardDownload(path);
        onError(std::current_exception());
        return;
    }
    // Close the app cleanly, which releases the stream connection and saves the config, so the installer can replace files.
    m_downloading = false;
    accept();
    if (QWidget *owner = parentWidget())
        owner->close();
}

void UpdateDialog::onError(const std::exception_ptr &error)
{
    setDownloading(false);
    QString message;
    bool wasCancelled = m_cancelled->load();
    try {
        std::rethrow_exception(error);
    } catch (const updater::UpdateCancelled &) {
        wasCancelled = true;
    } catch (const updater::UpdateError &failure) {
        message = failure.message();
    } catch (const std::exception &failure) {
        qCWarning(lcMain).noquote() << "Update download/launch failed:" << failure.what();
        message = QStringLiteral("Something went wrong. You can download it from GitHub instead.");
    } catch (...) {
        message = QStringLiteral("Something went wrong. You can download it from GitHub instead.");
    }
    if (wasCancelled) {
        qCInfo(lcMain) << "Update download cancelled.";
        setStatus({});
        return;
    }
    qCWarning(lcMain).noquote() << "Update download/launch failed:" << message;
    setStatus(QStringLiteral("Update failed: %1").arg(message), true);
    btnUpdate->setText(QStringLiteral("Try again"));
    btnUpdate->setFocus();  // re-enabled: Enter retries
}

void UpdateDialog::reject()
{
    // Later, Cancel download, Esc and the title bar's X all land here.
    if (m_downloading) {
        m_cancelled->store(true);  // the worker stops at its next chunk
        setDownloading(false);
        setStatus({});
    }
    QDialog::reject();
}

void UpdateDialog::closeEvent(QCloseEvent *event)
{
    if (m_downloading) {
        m_cancelled->store(true);
        setDownloading(false);
    }
    QDialog::closeEvent(event);
}
