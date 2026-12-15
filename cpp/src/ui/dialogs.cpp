#include "ui/dialogs.h"

#include "logging.h"
#include "ui/ambient.h"
#include "perf_trace.h"
#include "ui/icons.h"
#include "ui/textfmt.h"
#include "ui/theme.h"

#include <QFrame>
#include <QGridLayout>
#include <QHBoxLayout>
#include <QLabel>
#include <QMouseEvent>
#include <QPushButton>
#include <QVBoxLayout>

#include <windows.h>

namespace dialogs {

namespace {

struct Kind {
    const char *icon;  // in the ambient set
    const char *tone;  // danger draws the glyph red, anything else in the room's colours
};

Kind kindOf(const QString &kind)
{
    if (kind == QLatin1String("warning"))
        return {"warning", "warn"};
    if (kind == QLatin1String("error"))
        return {"warning", "danger"};
    if (kind == QLatin1String("danger"))
        return {"delete", "danger"};
    if (kind == QLatin1String("keyboard"))
        return {"hotkeys", "accent"};
    if (kind == QLatin1String("update"))
        return {"update", "accent"};
    return {"account", "accent"};  // info, question, account, anything else: the circled i
}

// The dialog's header: dragging it moves the frameless window.
class DragHead : public QWidget {
public:
    using QWidget::QWidget;

protected:
    void mousePressEvent(QMouseEvent *event) override
    {
        if (event->button() != Qt::LeftButton)
            return;
        ReleaseCapture();
        SendMessageW(reinterpret_cast<HWND>(window()->winId()), WM_NCLBUTTONDOWN, HTCAPTION, 0);
    }
};

}  // namespace

CardDialog::CardDialog(QWidget *parent, const QString &title, const QString &kind, int width) : QDialog(parent)
{
    setWindowTitle(title);
    setModal(true);
    setWindowFlag(Qt::FramelessWindowHint, true);
    setAttribute(Qt::WA_TranslucentBackground, true);
    auto *outer = new QVBoxLayout(this);
    outer->setContentsMargins(28, 22, 28, 34);  // room for the shadow
    card = new QFrame(this);
    card->setObjectName(QStringLiteral("DialogCard"));
    card->setFixedWidth(width);
    theme::addShadow(card, 40, 14, 153, 18);
    outer->addWidget(card);

    // The design's card: 28 px in, 18 px between its parts. The faces keep RING px around them, so the right and bottom margins, where
    // the buttons sit, are that much narrower.
    constexpr int ring = ambient::FacePushButton::RING;
    auto *col = new QVBoxLayout(card);
    col->setContentsMargins(28, 28, 28 - ring, 28 - ring);
    col->setSpacing(0);

    auto *head = new DragHead(card);
    head->setObjectName(QStringLiteral("DialogHead"));
    m_headRow = new QHBoxLayout(head);
    m_headRow->setContentsMargins(0, 0, ring, 0);
    m_headRow->setSpacing(16);
    const Kind k = kindOf(kind);
    m_disc = new QLabel(head);
    m_disc->setObjectName(QStringLiteral("DialogIcon"));
    m_disc->setProperty("tone", QString::fromLatin1(k.tone));
    m_disc->setFixedSize(52, 52);
    m_disc->setAlignment(Qt::AlignCenter);
    const bool danger = QLatin1String(k.tone) == QLatin1String("danger");
    m_disc->setPixmap(ambient::icon(QString::fromLatin1(k.icon), 26, devicePixelRatioF(), danger ? std::optional<QColor>(QColor(theme::DANGER)) : std::nullopt));
    m_headRow->addWidget(m_disc, 0, Qt::AlignTop);
    m_titleCol = new QVBoxLayout;
    m_titleCol->setContentsMargins(0, 12, 0, 0);
    m_titleCol->setSpacing(4);
    m_title = new QLabel(title, head);
    m_title->setObjectName(QStringLiteral("DialogTitle"));
    QFont tf = theme::font(24, 700);
    tf.setLetterSpacing(QFont::AbsoluteSpacing, -0.24);
    m_title->setFont(tf);
    m_title->setWordWrap(true);
    m_titleCol->addWidget(m_title);
    m_headRow->addLayout(m_titleCol, 1);
    auto *close = new QPushButton(head);
    close->setObjectName(QStringLiteral("DialogClose"));
    close->setIcon(ambient::qicon(QStringLiteral("close"), 16));
    close->setIconSize(QSize(16, 16));
    close->setFixedSize(34, 34);
    close->setCursor(Qt::PointingHandCursor);
    close->setFocusPolicy(Qt::NoFocus);
    close->setToolTip(QStringLiteral("Close"));
    connect(close, &QPushButton::clicked, this, &QDialog::reject);
    m_close = close;
    m_headRow->addWidget(close, 0, Qt::AlignTop);
    col->addWidget(head);
    col->addSpacing(18);

    body = new QVBoxLayout;
    body->setContentsMargins(0, 0, ring, 0);
    body->setSpacing(18);
    col->addLayout(body);
    col->addSpacing(24 - ring);
    buttons = new QHBoxLayout;
    buttons->setContentsMargins(0, 0, 0, 0);
    buttons->setSpacing(10 - 2 * ring);
    buttons->addStretch(1);
    col->addLayout(buttons);
}

QLabel *CardDialog::addText(const QString &text)
{
    auto *label = new QLabel(text, card);
    label->setObjectName(QStringLiteral("DialogText"));
    label->setFont(theme::font(15));
    label->setWordWrap(true);
    label->setTextInteractionFlags(Qt::TextSelectableByMouse);
    body->addWidget(label);
    return label;
}

QPushButton *CardDialog::addButton(const QString &label, const QString &key, const QString &role, bool isDefault)
{
    auto *button = new ambient::FacePushButton(label, card);
    // The role's old object names stay: the sign-in flows' records name the buttons by them.
    button->setObjectName(role == QLatin1String("primary")  ? QStringLiteral("HeroResume")
                          : role == QLatin1String("danger") ? QStringLiteral("DangerPill")
                                                            : QStringLiteral("LoginCancelBtn"));
    button->setProperty("variant", QStringLiteral("face"));
    button->setProperty("role", role);
    if (role == QLatin1String("danger")) {
        button->setDanger(true);
        button->setIconKind(QStringLiteral("delete"));
    }
    connect(button, &QPushButton::clicked, this, [this, key] { finish(key); });
    if (isDefault) {
        button->setDefault(true);
        button->setFocus();
    }
    buttons->addWidget(button);
    return button;
}

void CardDialog::finish(const QString &key)
{
    m_resultKey = key;
    if (key == QLatin1String("cancel"))
        reject();
    else
        accept();
}

namespace {

std::optional<bool> g_confirmAnswer;

// A hidden test run must not put a dialog on the screen.
bool skippedWhileHidden(const QString &title, const QString &text)
{
    if (!perf_trace::hidden())
        return false;
    qCWarning(lcMain).noquote() << "Dialog not shown in a hidden run:" << title << "-" << text;
    return true;
}

}  // namespace

std::optional<QString> choose(QWidget *parent, const QString &title, const QString &text, const QList<Choice> &buttons, const QString &kind, const QString &detail, const QString &defaultKey)
{
    if (skippedWhileHidden(title, text))
        return std::nullopt;
    CardDialog dialog(parent, title, kind);
    dialog.addText(text);
    if (!detail.isEmpty())
        dialog.addText(detail)->setObjectName(QStringLiteral("DialogTextDim"));  // on a black panel
    for (const Choice &choice : buttons)
        dialog.addButton(choice.label, choice.key, choice.role, choice.key == defaultKey);
    dialog.exec();
    return dialog.resultKey();
}

void message(QWidget *parent, const QString &title, const QString &text, const QString &kind, const QString &ok)
{
    if (skippedWhileHidden(title, text))
        return;
    CardDialog dialog(parent, title, kind);
    dialog.addText(text);
    dialog.addButton(ok, QStringLiteral("ok"), QStringLiteral("primary"), true);
    dialog.exec();
}

void setConfirmAnswerForTests(std::optional<bool> answer)
{
    g_confirmAnswer = answer;
}

bool confirm(QWidget *parent, const QString &title, const QString &text, const QString &ok, const QString &cancel, bool danger, const QString &kind)
{
    if (skippedWhileHidden(title, text))
        return g_confirmAnswer.value_or(false);
    CardDialog dialog(parent, title, !kind.isEmpty() ? kind : danger ? QStringLiteral("danger") : QStringLiteral("question"));
    dialog.addText(text);
    // A destructive confirm defaults to Cancel, so Enter never deletes.
    dialog.addButton(cancel, QStringLiteral("cancel"), QStringLiteral("secondary"), danger);
    dialog.addButton(ok, QStringLiteral("ok"), danger ? QStringLiteral("danger") : QStringLiteral("primary"), !danger);
    return dialog.exec() == QDialog::Accepted && dialog.resultKey() == QLatin1String("ok");
}

HotkeysDialog::HotkeysDialog(QWidget *parent) : CardDialog(parent, QStringLiteral("Keyboard shortcuts"), QStringLiteral("keyboard"))
{
    auto *hint = new QLabel(QStringLiteral("While the video is on screen and no text field has focus"), card);
    hint->setObjectName(QStringLiteral("DialogHint"));
    hint->setFont(theme::font(13));
    body->addWidget(hint);
    const struct {
        QString key;
        QString what;
    } hotkeys[] = {
        {QStringLiteral("Space"), QStringLiteral("Play / pause")},
        {QStringLiteral("F"), QStringLiteral("Fullscreen on / off")},
        {QStringLiteral("P"), QStringLiteral("Picture-in-Picture on / off")},
        {QStringLiteral("M"), QStringLiteral("Mute")},
        {QStringLiteral("S"), QStringLiteral("Multi-screen: two channels side by side")},
        {QStringLiteral("↑ / ↓"), QStringLiteral("Previous / next channel")},
        {QStringLiteral("+ / −"), QStringLiteral("Volume up / down by 5")},
        {QStringLiteral("Esc"), QStringLiteral("Leave fullscreen, then PiP, then the channel list")},
        {QStringLiteral("2×"), QStringLiteral("Double-click the video: fullscreen")},
    };
    // One row per key, 40 px tall under a hairline: the key on a white cap, what it does beside it.
    auto *rows = new QVBoxLayout;
    rows->setContentsMargins(0, 0, 0, 0);
    rows->setSpacing(0);
    for (const auto &row : hotkeys) {
        auto *line = new QFrame(card);
        line->setObjectName(QStringLiteral("HotkeyRow"));
        line->setMinimumHeight(41);
        auto *lay = new QHBoxLayout(line);
        lay->setContentsMargins(0, 4, 0, 4);
        lay->setSpacing(16);
        auto *cap = new QLabel(row.key, line);
        cap->setObjectName(QStringLiteral("KeyCap"));
        cap->setFont(theme::font(14, 800));
        cap->setAlignment(Qt::AlignCenter);
        cap->setFixedHeight(32);
        cap->setMinimumWidth(64);
        auto *desc = new QLabel(row.what, line);
        desc->setObjectName(QStringLiteral("HotkeyText"));
        desc->setFont(theme::font(15));
        lay->addWidget(cap, 0, Qt::AlignVCenter);
        lay->addWidget(desc, 1, Qt::AlignVCenter);
        rows->addWidget(line);
    }
    body->addLayout(rows);
    addButton(QStringLiteral("Done"), QStringLiteral("ok"), QStringLiteral("primary"), true);
}

AccountDialog::AccountDialog(QWidget *parent, const QString &profile, const QString &status, const QList<std::pair<QString, QString>> &rows,
                             const QHash<QString, QString> &tones)
    : CardDialog(parent, QStringLiteral("Account info"), QStringLiteral("account"))
{
    // The head is the playlist's: its lit letter, its name and its state, all on the close key's line.
    const QString cleaned = textfmt::cleanName(profile);
    const QString shown = !cleaned.isEmpty() ? cleaned : !profile.isEmpty() ? profile : QStringLiteral("—");
    m_disc->setObjectName(QStringLiteral("DialogAvatar"));
    m_disc->setFixedSize(56, 56);
    m_disc->setPixmap(ambient::avatar(profile.isEmpty() ? QStringLiteral("?") : profile, 56, devicePixelRatioF(), true));
    m_headRow->setAlignment(m_disc, Qt::AlignVCenter);
    m_headRow->setAlignment(m_close, Qt::AlignVCenter);
    m_titleCol->setContentsMargins(0, 0, 0, 0);
    m_title->setText(shown);
    m_title->setObjectName(QStringLiteral("AccountName"));
    const bool ok = textfmt::casefold(status) == QLatin1String("active");
    const QString tone = ok ? QStringLiteral("ok") : QStringLiteral("bad");
    if (!status.isEmpty()) {
        auto *line = new QHBoxLayout;
        line->setContentsMargins(0, 0, 0, 0);
        line->setSpacing(7);
        auto *dot = new QLabel(card);
        dot->setObjectName(QStringLiteral("StatusDot"));
        dot->setProperty("tone", tone);
        dot->setFixedSize(7, 7);
        auto *chip = new QLabel(status, card);
        chip->setObjectName(QStringLiteral("StatusChip"));
        chip->setProperty("tone", tone);
        chip->setFont(theme::font(14, 700));
        line->addWidget(dot, 0, Qt::AlignVCenter);
        line->addWidget(chip, 0, Qt::AlignVCenter);
        line->addStretch(1);
        m_titleCol->addLayout(line);
    }

    // The details on a black panel, a hairline between rows: the label in a 110 px column, the value selectable beside it.
    auto *panel = new QFrame(card);
    panel->setObjectName(QStringLiteral("DialogPanel"));
    auto *list = new QVBoxLayout(panel);
    list->setContentsMargins(18, 4, 18, 4);
    list->setSpacing(0);
    QList<std::pair<QString, QString>> all = rows;
    if (!status.isEmpty())
        all.prepend({QStringLiteral("Status"), status});
    bool first = true;
    for (const auto &[label, value] : all) {
        auto *line = new QFrame(panel);
        line->setObjectName(QStringLiteral("AccountRow"));
        line->setProperty("first", first);
        first = false;
        auto *lay = new QHBoxLayout(line);
        lay->setContentsMargins(0, 9, 0, 9);
        lay->setSpacing(16);
        auto *k = new QLabel(label, line);
        k->setObjectName(QStringLiteral("DialogKey"));
        k->setFont(theme::font(15));
        k->setFixedWidth(110);
        auto *v = new QLabel(value, line);
        v->setObjectName(QStringLiteral("DialogValue"));
        v->setFont(theme::font(15, 400, 100, true));
        v->setTextInteractionFlags(Qt::TextSelectableByMouse);
        if (label == QLatin1String("Status"))
            v->setProperty("tone", tone);
        else if (!tones.value(label).isEmpty())
            v->setProperty("tone", tones.value(label));
        lay->addWidget(k);
        lay->addWidget(v, 1);
        list->addWidget(line);
    }
    body->addWidget(panel);
    addButton(QStringLiteral("Done"), QStringLiteral("ok"), QStringLiteral("primary"), true);
}

}  // namespace dialogs
