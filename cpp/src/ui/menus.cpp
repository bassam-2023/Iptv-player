#include "ui/menus.h"

#include "ui/textfmt.h"
#include "ui/theme.h"

#include <QHBoxLayout>
#include <QLabel>
#include <QMenu>
#include <QVBoxLayout>
#include <QWidgetAction>

MenuHeader::MenuHeader(QWidget *parent) : QWidget(parent)
{
    setObjectName(QStringLiteral("MenuHeader"));
    setAttribute(Qt::WA_StyledBackground, true);
    auto *row = new QHBoxLayout(this);
    // The design's header: 10 px in (the separator under it adds 6), a white disc with the channel's number.
    row->setContentsMargins(10, 10, 10, 8);
    row->setSpacing(12);
    m_num = new QLabel(this);
    m_num->setObjectName(QStringLiteral("MenuHeaderNum"));
    m_num->setFont(theme::font(14, 800));
    m_num->setAlignment(Qt::AlignCenter);
    row->addWidget(m_num, 0, Qt::AlignVCenter);
    auto *col = new QVBoxLayout;
    col->setContentsMargins(0, 0, 0, 0);
    col->setSpacing(2);
    m_title = new QLabel(this);
    m_title->setObjectName(QStringLiteral("MenuHeaderTitle"));
    m_sub = new QLabel(this);
    m_sub->setObjectName(QStringLiteral("MenuHeaderSub"));
    col->addWidget(m_title);
    col->addWidget(m_sub);
    row->addLayout(col, 1);
}

void MenuHeader::set(const QString &title, const QString &sub, const QString &tile)
{
    const QString cleaned = textfmt::cleanName(title);
    QString shown = cleaned.isEmpty() ? title : cleaned;
    const QList<uint> points = shown.toUcs4();
    if (points.size() > 34) {
        const QString cut = QString::fromUcs4(reinterpret_cast<const char32_t *>(points.constData()), 33);
        qsizetype end = cut.size();
        while (end > 0 && cut[end - 1].isSpace())
            --end;
        shown = cut.left(end) + QStringLiteral("…");
    }
    m_title->setText(shown);
    m_sub->setText(sub);
    m_sub->setVisible(!sub.isEmpty());
    m_num->setText(tile);
    m_num->setVisible(!tile.isEmpty());
}

std::pair<QWidgetAction *, MenuHeader *> addHeader(QMenu *menu, const QString &title, const QString &sub, const QString &tile)
{
    auto *header = new MenuHeader(menu);
    header->set(title, sub, tile);
    auto *action = new QWidgetAction(menu);
    action->setDefaultWidget(header);
    action->setEnabled(false);  // not a hover or click target
    menu->addAction(action);
    menu->addSeparator();
    return {action, header};
}
