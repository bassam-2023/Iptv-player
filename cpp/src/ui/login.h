#pragma once
// The profile dialog, for first-run login and for adding or editing a saved profile, and the
// small branded "Connecting to <profile>..." card shown while the app signs in at startup.

#include "config.h"

#include <QDialog>
#include <QJsonObject>
#include <QTimer>
#include <QWidget>

#include <exception>
#include <memory>
#include <optional>
#include <utility>

class QFrame;
class QLabel;
class QLineEdit;
class QPainter;
class QPushButton;

namespace xtream {
class XtreamClient;
}

void paintSpinner(QPainter *p, const QRectF &rect, double angle, const QString &color, double width);
QIcon spinnerIcon(double angle, const QString &color, int size = 17);  // one frame of the busy spinner, for a button

// A small indeterminate busy ring in the current accent. Animates only while visible.
class Spinner : public QWidget {
    Q_OBJECT
public:
    explicit Spinner(int size = 22, QWidget *parent = nullptr);

protected:
    void showEvent(QShowEvent *event) override;
    void hideEvent(QHideEvent *event) override;
    void paintEvent(QPaintEvent *event) override;

private:
    double m_angle = 0.0;
    QTimer m_timer;
};

// Collects and validates an IPTV profile before accepting. On success, profile() and userInfo() are set.
class ProfileDialog : public QDialog {
    Q_OBJECT
public:
    explicit ProfileDialog(QWidget *parent = nullptr, const std::optional<config::Profile> &profile = std::nullopt, const QString &title = QStringLiteral("Add IPTV profile"),
                           const std::optional<QString> &subtitle = std::nullopt);

    const std::optional<config::Profile> &profile() const { return m_profile; }
    const std::optional<QJsonObject> &userInfo() const { return m_userInfo; }

    // Pre-fills the inline error line, why the saved login failed say. Given the exception itself, the culprit field is outlined too,
    // exactly as after a failed "Validate & save".
    void showError(const QString &error);
    void showError(const std::exception_ptr &error);

    void reject() override;

    QLineEdit *edName = nullptr;
    QLineEdit *edHost = nullptr;
    QLineEdit *edUser = nullptr;
    QLineEdit *edPass = nullptr;
    QLabel *lblStatus = nullptr;
    QPushButton *btnOk = nullptr;
    QPushButton *btnCancel = nullptr;

protected:
    void paintEvent(QPaintEvent *event) override;

private:
    void togglePasswordVisibility();
    void setStatus(const QString &text, const QString &tone = QStringLiteral("error"));
    void markInvalid(QLineEdit *field);
    void spin();
    void setBusy(bool busy, const QString &message = {});
    void onValidate();
    void onAuthOk(int attempt, const std::shared_ptr<xtream::XtreamClient> &client, const QString &name, const QString &user, const QString &password, const QJsonObject &info);
    void onAuthError(int attempt, const std::exception_ptr &error);
    std::pair<QString, QLineEdit *> describeError(const std::exception_ptr &error);

    QFrame *m_card = nullptr;
    QWidget *m_statusRow = nullptr;  // the warning glyph and lblStatus
    QLabel *m_statusIcon = nullptr;
    QWidget *m_statusGap = nullptr;
    std::optional<config::Profile> m_profile;
    std::optional<QJsonObject> m_userInfo;
    QString m_okText;
    double m_spinAngle = 0.0;
    QTimer m_spinTimer;
    int m_attempt = 0;  // bumps per validation; stale answers are ignored
    bool m_attemptBusy = false;
};

// A small branded "Connecting to <profile>..." card for app startup. Shown while the saved profile signs in and the main
// window is being built, so a slow or unreachable provider never looks like the app failed to launch. After a short grace
// period it offers "Start without waiting".
class ConnectingSplash : public QWidget {
    Q_OBJECT
public:
    explicit ConnectingSplash(const QString &profileName, const QString &host = {});

    void setTarget(const QString &profileName, const QString &host = {});  // after the profile was fixed or renamed
    // The line next to the spinner. canSkip false hides the link, while the window itself builds, say.
    void setStatus(const QString &text, bool canSkip = true);
    void showCentered();
    void dismiss();  // close for good: the main window is up, or startup was aborted

signals:
    void skipRequested();

protected:
    void closeEvent(QCloseEvent *event) override;
    void keyPressEvent(QKeyEvent *event) override;
    void mousePressEvent(QMouseEvent *event) override;

private:
    QLabel *m_title;
    QLabel *m_host;
    QLabel *m_status;
    QPushButton *m_skip;
    QFrame *m_skipRow;
    Spinner *m_spinner;
    QTimer m_skipTimer;
    bool m_dismissed = false;
};
