#pragma once
// The Home page's and the Guide's parts the photograph and scroll benches reach, as the Python app's benches did in its window. HomePage, EpgGuide
// and NavPill befriend this class by name; it lives outside any anonymous namespace for that.

#include "ui/epg_guide.h"
#include "ui/home_page.h"
#include "ui/home_page_p.h"
#include "ui/motion.h"

#include <QGraphicsOpacityEffect>
#include <QJsonObject>
#include <QLabel>
#include <QLineEdit>
#include <QPushButton>
#include <QScrollArea>
#include <QStackedWidget>

#include <cmath>

class HomePageProbe {
public:
    explicit HomePageProbe(HomePage *home) : h(home) {}
    HomePage *h;

    QStackedWidget *stack() const { return h->m_stack; }
    QScrollArea *dash() const { return h->m_dashScroll; }
    QScrollArea *favRow() const { return h->m_favRow; }
    QScrollArea *recentRow() const { return h->m_recentRow; }
    QScrollArea *favScroll() const { return h->m_favScroll; }
    QScrollArea *resultsScroll() const { return h->m_resultsScroll; }
    void showPage(int index) { h->showPage(index); }
    bool collapsed() const { return h->m_collapsed; }
    int sidebarWidthNow() const { return h->m_sidebar->width(); }
    QJsonObject tileCounts() const
    {
        return {{QStringLiteral("recent"), static_cast<int>(h->m_recentCards.size())},
                {QStringLiteral("favorites"), static_cast<int>(h->m_favCards.size())},
                {QStringLiteral("trend"), static_cast<int>(h->m_trendCards.size())}};
    }
    bool dashTilesLoaded() const
    {
        for (const auto *cards : {&h->m_recentCards, &h->m_favCards, &h->m_trendCards})
            for (const auto &card : *cards)
                if (card && !card->tile->hasBackdrop())
                    return false;
        return true;
    }
    bool favTilesLoaded() const
    {
        for (const auto &card : h->m_favTiles)
            if (card && !card->tile->hasBackdrop())
                return false;
        return true;
    }
    void setVersionLabel(const QString &version) { h->m_verLabel->setText(QStringLiteral("v") + version); }
    void collapseClicked() { h->onCollapseClicked(); }
    void stopSidebarAnim() { h->m_sidebarAnim->stop(); }
    void sidebarWidth(double w) { h->onSidebarWidth(w); }
    void sidebarAnimDone() { h->onSidebarAnimDone(); }
    void setSidebarFixedWidth(int w) { h->m_sidebar->setFixedWidth(w); }
    QPushButton *nav(const char *which) const
    {
        if (qstrcmp(which, "favorites") == 0)
            return h->m_navFav;
        if (qstrcmp(which, "settings") == 0)
            return h->m_navSettings;
        if (qstrcmp(which, "search") == 0)
            return h->m_navSearch;
        return h->m_navHome;
    }
    void clickNav(const char *which) { nav(which)->click(); }
    void pillGlideTo(const char *which) { h->m_navPill->glideTo(nav(which)); }
    int pillY() const { return h->m_navPill->y(); }
    void brandFadeIn() { h->setBrandVisible(true, true); }
    int brandLevel() const { return h->m_brandFx->isEnabled() ? static_cast<int>(std::lrint(h->m_brandFx->opacity() * 255)) : 255; }
    int fadeLevel() const
    {
        const std::optional<double> level = motion::crossfadeLevelForTests(h->m_stack);
        return level ? static_cast<int>(std::lrint(*level * 255)) : 255;
    }
    void setSearchFilter(const QString &key) { h->m_searchFilter = key; }
    QLineEdit *searchInput() const { return h->m_searchInput; }
    void runSearch() { h->runSearch(); }
    void openGuide() { h->openGuide(); }
    bool guideReady() const { return h->m_guide->m_body->isVisible() && h->m_guide->m_channels.size() > 100; }
    QScrollArea *guideScroll() const { return h->m_guide->m_gridSa; }
    int guideVisibleRow(int k) const { return h->m_guide->visibleRows().first + k; }
    void guideHover(int row) { h->m_guide->setHover(row); }
    void guideTick() { h->m_guide->onTick(); }
};
