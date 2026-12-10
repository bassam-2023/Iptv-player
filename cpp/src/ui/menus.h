#pragma once
// A non-clickable header row for the app's popup menus, naming what the menu acts on.

#include <QWidget>

#include <utility>

class QLabel;
class QMenu;
class QWidgetAction;

class MenuHeader : public QWidget {
    Q_OBJECT
public:
    explicit MenuHeader(QWidget *parent = nullptr);
    void set(const QString &title, const QString &sub = {}, const QString &tile = {});

private:
    QLabel *m_num;
    QLabel *m_title;
    QLabel *m_sub;
};

// Appends a header row and a separator to menu. Returns both, so a long-lived menu can re-set it before each show.
std::pair<QWidgetAction *, MenuHeader *> addHeader(QMenu *menu, const QString &title, const QString &sub = {}, const QString &tile = {});
