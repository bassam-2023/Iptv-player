#pragma once
// The modeless "Update available" dialog: the design's dialog card (dialogs::CardDialog) with the notes on a black panel and a thin
// progress line in the room's colours.
//
// Shows the new version and release notes and, on "Update now", downloads the installer with progress, verifies it, launches it,
// then closes the app so it can be replaced and relaunched. Closing the dialog (Cancel, X, Esc) during the download cancels it:
// the installer is only ever launched from a download the user is still waiting for.

#include "ui/dialogs.h"
#include "updater.h"

#include <QDialog>

#include <atomic>
#include <memory>

class QLabel;
class QProgressBar;
class QPushButton;

class UpdateDialog : public dialogs::CardDialog {
    Q_OBJECT
public:
    explicit UpdateDialog(const updater::UpdateInfo &info, QWidget *parent = nullptr, const updater::Feed &feed = updater::productionFeed());

    void reject() override;

    QProgressBar *progress = nullptr;
    QLabel *status = nullptr;
    QPushButton *btnUpdate = nullptr;
    QPushButton *btnGithub = nullptr;
    QPushButton *btnLater = nullptr;

signals:
    void downloadProgress(qint64 done, qint64 total);  // takes a worker's progress to the GUI thread

protected:
    void closeEvent(QCloseEvent *event) override;

private:
    void setStatus(const QString &text, bool error = false);
    void openPage();
    void setProgress(qint64 done, qint64 total);
    void setDownloading(bool on);
    void onUpdate();
    void onDownloaded(const QString &path);
    void onError(const std::exception_ptr &error);

    updater::UpdateInfo m_info;
    updater::Feed m_feed;
    bool m_downloading = false;
    std::shared_ptr<std::atomic_bool> m_cancelled;
};
