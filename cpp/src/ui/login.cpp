#include "ui/login.h"

#include "logging.h"
#include "startup.h"
#include "ui/ambient.h"
#include "ui/icons.h"
#include "ui/theme.h"
#include "ui/workers.h"
#include "xtream/client.h"

#include <QAbstractButton>
#include <QAction>
#include <QApplication>
#include <QCloseEvent>
#include <QFontMetrics>
#include <QFrame>
#include <QHBoxLayout>
#include <QKeyEvent>
#include <QLabel>
#include <QLineEdit>
#include <QMouseEvent>
#include <QPainter>
#include <QPen>
#include <QPixmap>
#include <QPushButton>
#include <QRadialGradient>
#include <QScreen>
#include <QStyle>
#include <QVBoxLayout>

#include <windows.h>

#include <cmath>

namespace {
constexpr int kSpinStep = 30;  // degrees per frame
constexpr int kSpinMs = 33;    // about 30 fps: smooth enough for a 16-20 px arc, cheap on the GUI thread
constexpr int kCardWidth = 400;
constexpr int kShadowMargin = 28;  // the transparent margin the drop shadow paints into
constexpr int kSkipAfterMs = 3000;

// Frameless windows are moved through the OS's own move loop, like the main window's title bar.
void nativeMove(QWidget *window)
{
    ReleaseCapture();
    SendMessageW(reinterpret_cast<HWND>(window->winId()), WM_NCLBUTTONDOWN, HTCAPTION, 0);
}

class DragBar : public QWidget {
public:
    using QWidget::QWidget;

protected:
    void mousePressEvent(QMouseEvent *event) override
    {
        if (event->button() == Qt::LeftButton)
            nativeMove(window());
    }
};

// A sign-in field: a 48 px white pill, ink text. A trailing key (the password's eye) sits inside its right end.
class LoginField : public QLineEdit {
public:
    explicit LoginField(const QString &text) : QLineEdit(text)
    {
        setObjectName(QStringLiteral("LoginField"));
        setFixedHeight(48);
        setFont(theme::font(15));
        QPalette pal = palette();
        pal.setColor(QPalette::PlaceholderText, QColor(0x8C, 0x90, 0x99));  // QSS has no placeholder colour
        setPalette(pal);
    }
    void setTrailing(QWidget *key)
    {
        m_trailing = key;
        key->setParent(this);
        setTextMargins(0, 0, key->width() + 4, 0);
        place();
    }

protected:
    void resizeEvent(QResizeEvent *event) override
    {
        QLineEdit::resizeEvent(event);
        place();
    }

private:
    void place()
    {
        if (m_trailing)
            m_trailing->move(width() - 6 - m_trailing->width(), (height() - m_trailing->height()) / 2);
    }

    QWidget *m_trailing = nullptr;
};

// The password's show/hide key: a faint 36 px disc with the room's eye.
class EyeKey : public QAbstractButton {
public:
    EyeKey()
    {
        setFixedSize(36, 36);
        setCursor(Qt::PointingHandCursor);
        setFocusPolicy(Qt::NoFocus);
        setToolTip(QStringLiteral("Show or hide the password"));
        connect(&ambient::room(), &ambient::Room::changed, this, qOverload<>(&QWidget::update));
    }

protected:
    void paintEvent(QPaintEvent *) override
    {
        QPainter p(this);
        p.setRenderHint(QPainter::Antialiasing, true);
        p.setPen(Qt::NoPen);
        p.setBrush(QColor(0, 0, 0, underMouse() ? 26 : 15));
        p.drawEllipse(QRectF(rect()));
        p.drawPixmap(QPointF(9, 9), ambient::icon(QStringLiteral("show_password"), 18, devicePixelRatioF()));
    }
    void enterEvent(QEnterEvent *event) override
    {
        QAbstractButton::enterEvent(event);
        update();
    }
    void leaveEvent(QEvent *event) override
    {
        QAbstractButton::leaveEvent(event);
        update();
    }
};

// The sign-in card: the round close key sits in its top-right corner, 16 px in.
class LoginCardFrame : public QFrame {
public:
    QWidget *closeKey = nullptr;

protected:
    void resizeEvent(QResizeEvent *event) override
    {
        QFrame::resizeEvent(event);
        if (closeKey)
            closeKey->move(width() - 16 - closeKey->width(), 16);
    }
};

// A field's label, "optional" after it when it is. Returns the row and, through labelOut, the label, which turns red with its field.
QHBoxLayout *fieldLabel(const QString &text, bool optional, QLabel **labelOut)
{
    auto *row = new QHBoxLayout;
    row->setSpacing(8);
    auto *label = new QLabel(text);
    label->setObjectName(QStringLiteral("LoginFieldLabel"));
    label->setFont(theme::font(13, 700));
    row->addWidget(label);
    if (optional) {
        auto *tag = new QLabel(QStringLiteral("optional"));
        tag->setObjectName(QStringLiteral("LoginFieldOptional"));
        tag->setFont(theme::font(12, 600));
        row->addWidget(tag);
    }
    row->addStretch(1);
    *labelOut = label;
    return row;
}

}  // namespace

void paintSpinner(QPainter *p, const QRectF &rect, double angle, const QString &color, double width)
{
    p->setRenderHint(QPainter::Antialiasing, true);
    p->setBrush(Qt::NoBrush);
    QColor track(color);
    track.setAlpha(48);
    QPen pen(track, width);
    pen.setCapStyle(Qt::RoundCap);
    p->setPen(pen);
    p->drawEllipse(rect);
    pen.setColor(QColor(color));
    p->setPen(pen);
    // Qt angles are 1/16th degree, counter-clockwise; negated to spin clockwise.
    p->drawArc(rect, static_cast<int>(-angle * 16), -100 * 16);
}

QIcon spinnerIcon(double angle, const QString &color, int size)
{
    constexpr double dpr = 2.0;  // at twice the size, so the arc stays crisp on scaled displays
    QPixmap pixmap(static_cast<int>(size * dpr), static_cast<int>(size * dpr));
    pixmap.setDevicePixelRatio(dpr);
    pixmap.fill(Qt::transparent);
    QPainter p(&pixmap);
    constexpr double inset = 2.0;
    paintSpinner(&p, QRectF(inset, inset, size - 2 * inset, size - 2 * inset), angle, color, 2.0);
    p.end();
    return QIcon(pixmap);
}

Spinner::Spinner(int size, QWidget *parent) : QWidget(parent)
{
    setFixedSize(size, size);
    m_timer.setInterval(kSpinMs);
    connect(&m_timer, &QTimer::timeout, this, [this] {
        m_angle = std::fmod(m_angle + kSpinStep, 360.0);
        update();
    });
}

void Spinner::showEvent(QShowEvent *event)
{
    m_timer.start();
    QWidget::showEvent(event);
}

void Spinner::hideEvent(QHideEvent *event)
{
    m_timer.stop();
    QWidget::hideEvent(event);
}

void Spinner::paintEvent(QPaintEvent *)
{
    // The design's spinner: a faint white ring, a quarter of it in the room's first colour.
    QPainter p(this);
    p.setRenderHint(QPainter::Antialiasing, true);
    constexpr double w = 2.5;
    const QRectF ring = QRectF(rect()).adjusted(w / 2, w / 2, -w / 2, -w / 2);
    p.setBrush(Qt::NoBrush);
    p.setPen(QPen(QColor(255, 255, 255, 41), w));
    p.drawEllipse(ring);
    QPen arc(ambient::room().a(), w);
    arc.setCapStyle(Qt::FlatCap);
    p.setPen(arc);
    p.drawArc(ring, static_cast<int>((90 - m_angle) * 16), -90 * 16);
}

ProfileDialog::ProfileDialog(QWidget *parent, const std::optional<config::Profile> &profile, const QString &title, const std::optional<QString> &subtitle) : QDialog(parent)
{
    setWindowTitle(title);
    setModal(true);
    // The card is the design's 500 px, with 20 px of the room around it.
    setMinimumWidth(540);
    // Frameless, like every other window in the design; the card's own key closes it, and a drag anywhere off the fields moves it.
    setWindowFlag(Qt::FramelessWindowHint, true);

    auto *card = new LoginCardFrame;
    m_card = card;
    m_card->setObjectName(QStringLiteral("LoginCard"));
    m_card->setFixedWidth(500);
    theme::addShadow(m_card, 40, 14, 153, 18);
    auto *close = new QPushButton(m_card);
    close->setObjectName(QStringLiteral("LoginClose"));
    close->setIcon(ambient::qicon(QStringLiteral("close"), 16));
    close->setIconSize(QSize(16, 16));
    close->setFixedSize(34, 34);
    close->setCursor(Qt::PointingHandCursor);
    close->setFocusPolicy(Qt::NoFocus);
    close->setToolTip(QStringLiteral("Close"));
    connect(close, &QPushButton::clicked, this, &ProfileDialog::reject);
    card->closeKey = close;

    constexpr int ring = ambient::FacePushButton::RING;
    auto *cardCol = new QVBoxLayout(m_card);
    cardCol->setContentsMargins(0, 0, 0, 0);
    cardCol->setSpacing(0);
    // The card's right padding is RING short so the buttons' faces, which keep RING around them, end where the fields do; the rest
    // sits in cl, RING in from that.
    auto *pad = new QVBoxLayout;
    pad->setContentsMargins(28, 62, 28 - ring, 0);
    pad->setSpacing(0);
    cardCol->addLayout(pad);
    auto *cl = new QVBoxLayout;
    cl->setContentsMargins(0, 0, ring, 0);
    cl->setSpacing(0);
    pad->addLayout(cl);

    // The head: the app's mark, the title in display type, what to do.
    auto *mark = new QLabel;
    mark->setFixedSize(56, 56);
    mark->setPixmap(ambient::appMark(56, devicePixelRatioF()));
    connect(&ambient::room(), &ambient::Room::changed, mark, [mark] { mark->setPixmap(ambient::appMark(56, mark->devicePixelRatioF())); });
    cl->addWidget(mark);
    cl->addSpacing(12 + 6);
    auto *head = new QLabel(title);
    head->setObjectName(QStringLiteral("LoginTitle"));
    QFont hf = theme::font(44, 700);
    hf.setLetterSpacing(QFont::AbsoluteSpacing, -0.88);
    head->setFont(hf);
    head->setWordWrap(true);
    cl->addWidget(head);
    cl->addSpacing(12);
    auto *sub = new QLabel(subtitle ? *subtitle : profile ? QStringLiteral("Update the login details for this playlist.") : QStringLiteral("Enter your IPTV login to add this playlist."));
    sub->setObjectName(QStringLiteral("LoginSub"));
    sub->setFont(theme::font(15));
    sub->setWordWrap(true);
    cl->addWidget(sub);
    cl->addSpacing(18);

    auto *name = new LoginField(profile ? profile->name : QString());
    name->setPlaceholderText(QStringLiteral("e.g. Home, Cabin"));
    auto *host = new LoginField(profile ? profile->host : QString());
    host->setPlaceholderText(QStringLiteral("panel.example.com:8080"));
    auto *user = new LoginField(profile ? profile->username : QString());
    user->setPlaceholderText(QStringLiteral("Username"));
    auto *pass = new LoginField(profile ? profile->password : QString());
    pass->setPlaceholderText(QStringLiteral("Password"));
    pass->setEchoMode(QLineEdit::Password);
    edName = name;
    edHost = host;
    edUser = user;
    edPass = pass;

    const struct {
        const char *label;
        QLineEdit *field;
        bool optional;
    } fields[] = {{"Nickname", edName, true}, {"Host", edHost, false}, {"Username", edUser, false}, {"Password", edPass, false}};
    for (qsizetype i = 0; i < std::ssize(fields); ++i) {
        QLineEdit *field = fields[i].field;
        // Editing the flagged field clears its red outline.
        connect(field, &QLineEdit::textEdited, this, [this, field] {
            if (field->property("invalid").toBool())
                markInvalid(nullptr);
        });
        QLabel *label = nullptr;
        cl->addLayout(fieldLabel(QString::fromLatin1(fields[i].label), fields[i].optional, &label));
        field->setProperty("fieldLabel", QVariant::fromValue(static_cast<QObject *>(label)));
        cl->addSpacing(7);
        cl->addWidget(field);
        if (i < std::ssize(fields) - 1)
            cl->addSpacing(14);
    }

    // The show/hide key inside the password field's right end. Its action stays on the field (unshown), so a test can trigger it.
    QAction *pwAction = new QAction(QStringLiteral("Show password"), edPass);
    edPass->addAction(pwAction);
    connect(pwAction, &QAction::triggered, this, &ProfileDialog::togglePasswordVisibility);
    auto *eye = new EyeKey;
    connect(eye, &QAbstractButton::clicked, pwAction, &QAction::trigger);
    pass->setTrailing(eye);
    cl->addSpacing(18);

    // What went wrong (or what's happening), a warning glyph before an error.
    m_statusRow = new QWidget;
    auto *sr = new QHBoxLayout(m_statusRow);
    sr->setContentsMargins(0, 0, 0, 0);
    sr->setSpacing(10);
    m_statusIcon = new QLabel;
    m_statusIcon->setFixedSize(18, 18);
    m_statusIcon->setPixmap(ambient::icon(QStringLiteral("warning"), 18, devicePixelRatioF(), QColor(0xFF, 0x6B, 0x7C)));
    sr->addWidget(m_statusIcon, 0, Qt::AlignTop);
    lblStatus = new QLabel;
    lblStatus->setObjectName(QStringLiteral("LoginStatus"));
    lblStatus->setFont(theme::font(14));
    lblStatus->setWordWrap(true);
    lblStatus->setTextInteractionFlags(Qt::TextSelectableByMouse);
    lblStatus->hide();  // takes no space until there's something to say
    sr->addWidget(lblStatus, 1);
    m_statusRow->hide();
    cl->addWidget(m_statusRow);
    m_statusGap = new QWidget;
    m_statusGap->setFixedHeight(18);
    m_statusGap->hide();
    cl->addWidget(m_statusGap);

    auto *cancel = new ambient::FacePushButton(QStringLiteral("Cancel"));
    cancel->setObjectName(QStringLiteral("LoginCancelBtn"));
    cancel->setProperty("variant", QStringLiteral("face"));
    cancel->setFace(46);
    btnCancel = cancel;
    auto *ok = new ambient::FacePushButton(QStringLiteral("  Validate && save"));  // && is a literal & in Qt
    ok->setObjectName(QStringLiteral("HeroResume"));
    ok->setProperty("variant", QStringLiteral("face"));
    ok->setFace(46);
    ok->setIconKind(QStringLiteral("validate"));
    btnOk = ok;
    btnOk->setDefault(true);
    m_okText = btnOk->text();
    // Busy state: the primary button's icon becomes a spinning ring.
    m_spinTimer.setInterval(kSpinMs);
    connect(&m_spinTimer, &QTimer::timeout, this, &ProfileDialog::spin);
    auto *buttons = new QHBoxLayout;
    buttons->setContentsMargins(0, 6 - ring, 0, 0);
    buttons->setSpacing(10 - 2 * ring);
    buttons->addStretch(1);
    buttons->addWidget(btnCancel);
    buttons->addWidget(btnOk);
    pad->addLayout(buttons);
    pad->addSpacing(18 + 4 - ring);

    // The promise, under a hairline across the card's foot.
    auto *foot = new QFrame;
    foot->setObjectName(QStringLiteral("LoginFoot"));
    auto *footer = new QHBoxLayout(foot);
    footer->setContentsMargins(28, 16, 28, 16);
    footer->setSpacing(9);
    auto *lock = new QLabel;
    lock->setPixmap(icons::navIcon(QStringLiteral("lock"), QStringLiteral("#8C9099"), 16).pixmap(16, 16));
    auto *footText = new QLabel(QStringLiteral("Saved only on your PC — never shared."));
    footText->setObjectName(QStringLiteral("LoginFooter"));
    footText->setFont(theme::font(13));
    footer->addWidget(lock);
    footer->addWidget(footText);
    footer->addStretch(1);
    cardCol->addWidget(foot);

    auto *content = new DragBar;
    content->setObjectName(QStringLiteral("Root"));
    auto *inner = new QVBoxLayout(content);
    inner->setContentsMargins(20, 20, 20, 20);
    inner->addStretch(1);
    auto *center = new QHBoxLayout;
    center->addStretch(1);
    center->addWidget(m_card);
    center->addStretch(1);
    inner->addLayout(center);
    inner->addStretch(1);

    auto *outer = new QVBoxLayout(this);
    outer->setContentsMargins(0, 0, 0, 0);
    outer->setSpacing(0);
    outer->addWidget(content, 1);

    connect(btnOk, &QPushButton::clicked, this, &ProfileDialog::onValidate);
    connect(btnCancel, &QPushButton::clicked, this, &ProfileDialog::reject);
}

void ProfileDialog::paintEvent(QPaintEvent *event)
{
    // The room behind the card: black, and the accent pair's two soft lights, as the design's sign-in has it.
    QPainter p(this);
    static const ambient::Glow glow = ambient::Glow::dialog();
    ambient::room().paint(&p, event->rect(), QPoint(0, 0), size(), &glow);
}

void ProfileDialog::togglePasswordVisibility()
{
    edPass->setEchoMode(edPass->echoMode() == QLineEdit::Normal ? QLineEdit::Password : QLineEdit::Normal);
}

void ProfileDialog::setStatus(const QString &text, const QString &tone)
{
    lblStatus->setText(text);
    lblStatus->setVisible(!text.isEmpty());
    m_statusRow->setVisible(!text.isEmpty());
    m_statusGap->setVisible(!text.isEmpty());
    m_statusIcon->setVisible(tone == QLatin1String("error"));
    if (lblStatus->property("tone").toString() != tone) {
        lblStatus->setProperty("tone", tone);
        lblStatus->style()->unpolish(lblStatus);
        lblStatus->style()->polish(lblStatus);
    }
}

void ProfileDialog::showError(const QString &error)
{
    setStatus(error);
    markInvalid(nullptr);
}

void ProfileDialog::showError(const std::exception_ptr &error)
{
    const auto [message, field] = describeError(error);
    setStatus(message);
    markInvalid(field);
}

void ProfileDialog::markInvalid(QLineEdit *field)
{
    for (QLineEdit *edit : {edName, edHost, edUser, edPass}) {
        const bool invalid = edit == field;
        if (edit->property("invalid").toBool() != invalid) {
            QList<QWidget *> both{edit};
            if (auto *label = qobject_cast<QWidget *>(edit->property("fieldLabel").value<QObject *>()))
                both.append(label);
            for (QWidget *w : both) {
                w->setProperty("invalid", invalid);
                w->style()->unpolish(w);
                w->style()->polish(w);
            }
        }
    }
    if (field) {
        field->setFocus();
        field->selectAll();
    }
}

void ProfileDialog::spin()
{
    m_spinAngle = std::fmod(m_spinAngle + kSpinStep, 360.0);
    btnOk->setIcon(spinnerIcon(m_spinAngle, theme::ACCENT, 17));
}

void ProfileDialog::setBusy(bool busy, const QString &message)
{
    // The fields and the primary button are disabled, and the button itself reports progress with a spinner. Cancel stays live, so
    // a slow or unreachable server never traps the user in the dialog.
    for (QWidget *widget : std::initializer_list<QWidget *>{btnOk, edName, edHost, edUser, edPass})
        widget->setEnabled(!busy);
    if (busy) {
        btnOk->setText(QStringLiteral("  Validating…"));
        m_spinAngle = 0.0;
        spin();
        m_spinTimer.start();
        setStatus(message, QStringLiteral("busy"));
    } else {
        m_spinTimer.stop();
        btnOk->setText(m_okText);
        btnOk->setIcon(QIcon());  // back to the face's own icon
        setStatus(message);
    }
}

void ProfileDialog::onValidate()
{
    if (m_attemptBusy)
        return;
    QString name = edName->text().trimmed();
    const QString host = edHost->text().trimmed();
    const QString user = edUser->text().trimmed();
    const QString password = edPass->text();
    QLineEdit *missing = host.isEmpty() ? edHost : user.isEmpty() ? edUser : password.isEmpty() ? edPass : nullptr;
    if (missing) {
        setStatus(QStringLiteral("Please fill in host, username and password."));
        markInvalid(missing);
        return;
    }
    std::optional<QString> problem = xtream::XtreamClient::hostProblem(host);
    if (!problem)
        problem = startup::refusedHost(host);
    if (problem) {
        setStatus(*problem);
        markInvalid(edHost);
        return;
    }
    markInvalid(nullptr);

    auto client = std::make_shared<xtream::XtreamClient>(host, user, password);
    // Show the user what will actually be used: "panel.tv:8080" becomes "http://...".
    if (edHost->text().trimmed() != client->host())
        edHost->setText(client->host());
    if (name.isEmpty())
        name = client->displayHost();  // default the nickname from the host

    const int attempt = ++m_attempt;
    m_attemptBusy = true;
    setBusy(true, QStringLiteral("Signing in to %1…").arg(client->displayHost()));
    workers::runAsync(
        this, [client] { return client->authenticate(); },
        [this, attempt, client, name, user, password](const QJsonObject &info) {
            client->close();
            onAuthOk(attempt, client, name, user, password, info);
        },
        [this, attempt, client](const std::exception_ptr &error) {
            client->close();
            onAuthError(attempt, error);
        });
}

void ProfileDialog::reject()
{
    // Cancel, close or Esc during a validation: forget the attempt, so its late answer can't accept a dialog the user dismissed.
    ++m_attempt;
    m_attemptBusy = false;
    m_spinTimer.stop();
    QDialog::reject();
}

void ProfileDialog::onAuthOk(int attempt, const std::shared_ptr<xtream::XtreamClient> &client, const QString &name, const QString &user, const QString &password, const QJsonObject &info)
{
    if (attempt != m_attempt)
        return;
    m_attemptBusy = false;
    m_userInfo = info;
    m_profile = config::Profile{name, client->host(), user, password};
    qCInfo(lcMain).noquote() << QStringLiteral("Profile '%1' validated (status=%2, exp_date=%3).")
                                    .arg(name, info[QLatin1String("status")].toVariant().toString(), info[QLatin1String("exp_date")].toVariant().toString());
    setBusy(false);
    accept();
}

std::pair<QString, QLineEdit *> ProfileDialog::describeError(const std::exception_ptr &error)
{
    // XtreamError text is written for users and never carries the URL or credentials. Anything else is unexpected, so it stays
    // generic here and the detail goes to the log.
    try {
        std::rethrow_exception(error);
    } catch (const xtream::AccountInactiveError &e) {
        return {e.message(), nullptr};  // the login is right; nothing to correct
    } catch (const xtream::AuthError &e) {
        return {e.message(), edPass};
    } catch (const xtream::ProviderServerError &e) {
        return {e.message(), e.status() == 403 || e.status() == 404 ? edHost : nullptr};
    } catch (const xtream::XtreamError &e) {
        return {e.message(), edHost};
    } catch (const std::exception &e) {
        qCCritical(lcMain).noquote() << "Profile validation failed unexpectedly:" << e.what();
    } catch (...) {
        qCCritical(lcMain) << "Profile validation failed unexpectedly.";
    }
    return {QStringLiteral("Something went wrong while signing in. Please try again."), nullptr};
}

void ProfileDialog::onAuthError(int attempt, const std::exception_ptr &error)
{
    if (attempt != m_attempt)
        return;
    m_attemptBusy = false;
    setBusy(false);
    const auto [message, field] = describeError(error);
    setStatus(message);
    markInvalid(field);
}

ConnectingSplash::ConnectingSplash(const QString &profileName, const QString &host) : QWidget(nullptr)
{
    setWindowFlags(Qt::Window | Qt::FramelessWindowHint);
    setAttribute(Qt::WA_TranslucentBackground, true);
    setWindowTitle(QStringLiteral("IPTV Player"));

    // The design's splash card: the mark beside who it's connecting to, the spinner, and after a while the key to stop waiting.
    auto *card = new QFrame;
    card->setObjectName(QStringLiteral("SplashCard"));
    card->setFixedWidth(kCardWidth);
    theme::addShadow(card, 40, 14, 153, 18);
    // The card's padding is RING short at the left, right and foot, where the skip key's ring and halo go; the other rows sit RING in.
    // (A negative layout margin would mean "the style's", not an overhang.)
    constexpr int ring = ambient::FacePushButton::RING;
    auto *cl = new QVBoxLayout(card);
    cl->setContentsMargins(28 - ring, 26, 28 - ring, 26 - ring);
    cl->setSpacing(0);

    auto *top = new QHBoxLayout;
    top->setContentsMargins(ring, 0, ring, 0);
    top->setSpacing(16);
    auto *mark = new QLabel;
    mark->setFixedSize(48, 48);
    mark->setPixmap(ambient::appMark(48, devicePixelRatioF()));
    top->addWidget(mark, 0, Qt::AlignVCenter);
    auto *names = new QVBoxLayout;
    names->setSpacing(3);
    m_title = new QLabel;
    m_title->setObjectName(QStringLiteral("SplashTitle"));
    m_title->setFont(theme::font(18, 700));
    names->addWidget(m_title);
    m_host = new QLabel;
    m_host->setObjectName(QStringLiteral("SplashHost"));
    m_host->setFont(theme::font(13));
    names->addWidget(m_host);
    top->addLayout(names, 1);
    cl->addLayout(top);
    cl->addSpacing(18);

    auto *spinRow = new QHBoxLayout;
    spinRow->setContentsMargins(ring, 0, ring, ring);
    spinRow->setSpacing(12);
    m_spinner = new Spinner(20);
    spinRow->addWidget(m_spinner);
    m_status = new QLabel(QStringLiteral("Signing in…"));
    m_status->setObjectName(QStringLiteral("SplashStatus"));
    m_status->setFont(theme::font(15));
    spinRow->addWidget(m_status, 1);
    cl->addLayout(spinRow);

    // After a few seconds: under a hairline, the key to start without waiting, and Esc on a cap beside it.
    m_skipRow = new QFrame;
    m_skipRow->setObjectName(QStringLiteral("SplashSkipRow"));
    auto *skipCol = new QVBoxLayout(m_skipRow);
    skipCol->setContentsMargins(0, 18 - ring, 0, 0);
    skipCol->setSpacing(0);
    auto *ruleRow = new QHBoxLayout;
    ruleRow->setContentsMargins(ring, 0, ring, 0);
    auto *rule = new QFrame;
    rule->setObjectName(QStringLiteral("SplashRule"));
    rule->setFixedHeight(1);
    ruleRow->addWidget(rule);
    skipCol->addLayout(ruleRow);
    skipCol->addSpacing(16 - ring);
    auto *sl = new QHBoxLayout;
    sl->setContentsMargins(0, 0, ring, 0);
    sl->setSpacing(12);
    skipCol->addLayout(sl);
    auto *skip = new ambient::FacePushButton(QStringLiteral("Start without waiting"));
    skip->setObjectName(QStringLiteral("SplashSkip"));
    skip->setProperty("variant", QStringLiteral("face"));
    skip->setFace(40);
    skip->setIconKind(QStringLiteral("play"));
    skip->setFocusPolicy(Qt::NoFocus);
    m_skip = skip;
    connect(m_skip, &QPushButton::clicked, this, &ConnectingSplash::skipRequested);
    sl->addWidget(m_skip);
    sl->addStretch(1);
    auto *esc = new QLabel(QStringLiteral("Esc"));
    esc->setObjectName(QStringLiteral("SplashEsc"));
    esc->setFont(theme::font(12, 800));
    esc->setFixedHeight(26);
    esc->setAlignment(Qt::AlignCenter);
    sl->addWidget(esc, 0, Qt::AlignVCenter);
    m_skipRow->hide();
    cl->addWidget(m_skipRow);

    auto *outer = new QVBoxLayout(this);
    outer->setContentsMargins(kShadowMargin, kShadowMargin - 8, kShadowMargin, kShadowMargin + 8);  // the shadow falls downward
    outer->addWidget(card);

    m_skipTimer.setSingleShot(true);
    m_skipTimer.setInterval(kSkipAfterMs);
    connect(&m_skipTimer, &QTimer::timeout, this, [this] {
        m_skipRow->show();
        m_skip->show();
    });

    setTarget(profileName, host);
}

void ConnectingSplash::setTarget(const QString &profileName, const QString &host)
{
    // Measure with the QSS font: before the first show the labels still carry the default font, so nothing would be elided
    // and the polished text would overflow the card.
    m_title->ensurePolished();
    m_host->ensurePolished();
    const int width = kCardWidth - 56;
    m_title->setText(QFontMetrics(m_title->font()).elidedText(QStringLiteral("Connecting to %1").arg(profileName), Qt::ElideMiddle, width));
    m_host->setText(QFontMetrics(m_host->font()).elidedText(host, Qt::ElideMiddle, width));
    m_host->setVisible(!host.isEmpty());
}

void ConnectingSplash::setStatus(const QString &text, bool canSkip)
{
    m_status->setText(text);
    if (canSkip) {
        if (!m_skip->isVisible() && !m_skipTimer.isActive())
            m_skipTimer.start();
    } else {
        m_skipTimer.stop();
        m_skipRow->hide();
    }
    QApplication::processEvents();  // paint now: the caller may block next
}

void ConnectingSplash::showCentered()
{
    adjustSize();
    if (const QScreen *screen = QApplication::primaryScreen())
        move(screen->availableGeometry().center() - rect().center());
    show();
    raise();
    m_skipTimer.start();
    QApplication::processEvents();
}

void ConnectingSplash::dismiss()
{
    m_dismissed = true;
    m_skipTimer.stop();
    close();
    deleteLater();
}

void ConnectingSplash::closeEvent(QCloseEvent *event)
{
    // Alt+F4 or the taskbar's Close while connecting means "don't wait", not "quit": the caller owns when the splash goes.
    if (!m_dismissed) {
        event->ignore();
        emit skipRequested();
        return;
    }
    QWidget::closeEvent(event);
}

void ConnectingSplash::keyPressEvent(QKeyEvent *event)
{
    if (event->key() == Qt::Key_Escape && m_skip->isVisible()) {
        emit skipRequested();
        return;
    }
    QWidget::keyPressEvent(event);
}

void ConnectingSplash::mousePressEvent(QMouseEvent *event)
{
    // Frameless: let the user drag the card out of the way.
    if (event->button() == Qt::LeftButton) {
        nativeMove(this);
        return;
    }
    QWidget::mousePressEvent(event);
}
