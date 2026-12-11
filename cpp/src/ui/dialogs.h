#pragma once
// Designed modal dialogs, the app's replacement for stock QMessageBox.
//
// Every dialog is the same card (the design's AmDialogs): a header with a white icon disc, the title and a round close key, a body, and
// a right-aligned row of white keys, the default one ringed. Drag it by the header.
//
// A hidden test run never shows one: the functions below log and answer as if it were closed.

#include <QDialog>
#include <QHash>
#include <QList>
#include <QString>

#include <optional>
#include <utility>

class QBoxLayout;
class QFrame;
class QHBoxLayout;
class QLabel;
class QPushButton;
class QVBoxLayout;

namespace dialogs {

class CardDialog : public QDialog {
    Q_OBJECT
public:
    CardDialog(QWidget *parent, const QString &title, const QString &kind = QStringLiteral("info"), int width = 520);

    QLabel *addText(const QString &text);
    QPushButton *addButton(const QString &label, const QString &key, const QString &role = QStringLiteral("secondary"), bool isDefault = false);
    std::optional<QString> resultKey() const { return m_resultKey; }

    QFrame *card = nullptr;
    QVBoxLayout *body = nullptr;
    QHBoxLayout *buttons = nullptr;

protected:
    QHBoxLayout *m_headRow = nullptr;  // the icon disc, the title column and the close key
    QVBoxLayout *m_titleCol = nullptr;
    QLabel *m_disc = nullptr;
    QLabel *m_title = nullptr;
    QPushButton *m_close = nullptr;

private:
    void finish(const QString &key);

    std::optional<QString> m_resultKey;
};

struct Choice {
    QString label;
    QString key;
    QString role;  // primary, secondary or danger
};

// A prompt with any buttons. Returns the clicked key, nothing if closed.
std::optional<QString> choose(QWidget *parent, const QString &title, const QString &text, const QList<Choice> &buttons, const QString &kind = QStringLiteral("question"),
                              const QString &detail = {}, const QString &defaultKey = {});
void message(QWidget *parent, const QString &title, const QString &text, const QString &kind = QStringLiteral("info"), const QString &ok = QStringLiteral("OK"));
bool confirm(QWidget *parent, const QString &title, const QString &text, const QString &ok = QStringLiteral("OK"), const QString &cancel = QStringLiteral("Cancel"),
             bool danger = false, const QString &kind = {});

class HotkeysDialog : public CardDialog {
    Q_OBJECT
public:
    explicit HotkeysDialog(QWidget *parent = nullptr);
};

class AccountDialog : public CardDialog {
    Q_OBJECT
public:
    // tones: a row's label to its value's colour, "ok", "warn" or "bad"; Status gets its own.
    AccountDialog(QWidget *parent, const QString &profile, const QString &status, const QList<std::pair<QString, QString>> &rows,
                  const QHash<QString, QString> &tones = {});
};

// Hidden runs only: confirm() answers this instead of skipping (and saying no), so a check can take a confirmed path. Empty: skip.
void setConfirmAnswerForTests(std::optional<bool> answer);

}  // namespace dialogs
