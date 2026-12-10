// The stylesheet templates theme.cpp fills in. Generated once from the Python app's theme.py (git tag python-final); kept by
// hand since. Where a template computes something, it reads @{expression}@, in one of the forms theme.cpp evaluates.
const char *const kMainQssParts[] = {
R"QSS(
QMainWindow, QDialog { background: @{APP_BG}@; }
#Root, #HomePage { background: transparent; }
QWidget { color: @{TEXT}@; }

/* Channel / category lists */
QListWidget { background: transparent; border: none; outline: 0; padding: 2px; }
QListWidget::item {
    color: @{TEXT}@; padding: 8px 11px; margin: 2px 4px;
    border-radius: 10px; border-left: 3px solid transparent;
}
QListWidget::item:hover { background: @{WHITE_HOVER}@; color: @{TEXT_HI}@; }
QListWidget::item:selected {
    background: rgba(255,255,255,22);
    border-left: 3px solid transparent;
    color: @{TEXT_HI}@;
}

/* ====================================================================== */
/*  Live TV channel browser (flat column; rail painted via                */
/*  draw_active_rail(), not QSS border-left — see theme.py docstring)     */
/* ====================================================================== */
#ChannelBrowser { background: transparent; border: none; border-radius: 0; }
/* Channel pane title = the category as the provider names it (click: back) */
/* The category's name in display type (the font is set in code), and the "Categories" link above it */
QPushButton#BrowserTitle {
    color: @{TEXT_HI}@; background: transparent; border: none; text-align: left;
    padding: 0; min-width: 0; border-radius: 0;
}
QPushButton#BrowserTitle:hover { color: #FFFFFF; }
#BrowserMeta { color: @{TEXT_DIM}@; background: transparent; font-size: 14px; }
QPushButton#LiveBackBtn {
    background: transparent; color: @{TEXT_SOFT}@; border: none; border-radius: 6px;
    padding: 2px 4px 2px 0; font-size: 14px; font-weight: 600; min-width: 0; text-align: left;
}
QPushButton#LiveBackBtn:hover { color: @{TEXT_HI}@; }
QPushButton#LiveBackBtn:pressed { color: @{TEXT}@; }
/* Live TV landing page: the category grid (live_browser.CategoryGrid) */
#LivePage, #LiveCategories { background: transparent; }
#LiveCatTitle { color: @{TEXT_HI}@; background: transparent; }
#LiveCatMeta { color: @{TEXT_SOFT}@; background: transparent; font-size: 15px; }
#LiveCatSection {
    color: @{TEXT_HI}@; background: transparent; font-size: 17px; font-weight: 700;
}
#LiveCatHint { color: @{TEXT_DIM}@; background: transparent; font-size: 14px; }
#LiveCatEmpty { color: @{TEXT_DIM}@; background: transparent; font-size: 14px; padding-top: 40px; }
/* White pill search (Live TV's categories) */
QLineEdit#LiveCatSearch {
    background: @{FACE}@; border: 2px solid transparent; border-radius: 23px;
    padding: 0 14px; color: @{INK}@; font-size: 14px; font-weight: 500;
    selection-background-color: @{ACCENT}@; selection-color: #FFFFFF;
}
QLineEdit#LiveCatSearch:focus { border-color: rgba(255,255,255,90); }
QListWidget#CategoryTiles { background: transparent; border: none; outline: none; padding: 0; }
QListWidget#CategoryTiles::item, QListWidget#CategoryTiles::item:hover,
QListWidget#CategoryTiles::item:selected {
    background: transparent; border: none; margin: 0; padding: 0;
}
/* Split view, right half: video on top, what's on under it (WatchInfo) */
#WatchColumn, #WatchInfo { background: transparent; }
/* Fonts are set in code (variable axes); the sheet only colours. */
#WatchTitle, #WatchName, #WatchHdr, #WatchClock { color: @{TEXT_HI}@; background: transparent; }
#WatchNum, #WatchTime, #WatchUpTime { color: @{TEXT_SOFT}@; background: transparent; }
#WatchLeft, #WatchFps { color: @{TEXT_DIM}@; background: transparent; }
#WatchLive { color: @{LIVE}@; background: transparent; }
#WatchDelay { color: @{DELAY_TINT}@; background: transparent; }
#WatchTier { color: @{TEXT_HI}@; background: transparent; }
#WatchTier[tone="uhd"] { color: @{GOLD}@; }
#WatchTier[tone="hd"] { color: @{OK}@; }
#WatchUpTitle { color: @{TEXT}@; background: transparent; }
#WatchSub { color: @{TEXT_FAINT}@; background: transparent; font-size: 12px; }
#WatchIdle { color: @{TEXT_DIM}@; background: transparent; padding: 24px 0; }
#WatchCard { background: @{CARD}@; border: 1px solid @{HAIRLINE}@; border-radius: 16px; }
#WatchLabelLive {
    color: @{LIVE}@; background: transparent; font-size: 10px; font-weight: 700; letter-spacing: 1.3px;
}
#WatchLabel {
    color: @{TEXT_FAINT}@; background: transparent; font-size: 10px; font-weight: 700; letter-spacing: 1.3px;
}
#WatchTimes { color: @{TEXT_DIM}@; background: transparent; font-family: "@{MONO_FONT}@"; font-size: 11px; }
#WatchShow { color: @{TEXT_HI}@; background: transparent; font-size: 16px; font-weight: 600; }
#WatchShow[muted="true"] { color: @{TEXT_DIM}@; font-weight: 500; }
#WatchDesc { color: @{TEXT_SOFT}@; background: transparent; }
#WatchNext { color: @{TEXT_SOFT}@; background: transparent; font-size: 13px; }
#WatchSep { background: @{HAIRLINE}@; }
QPushButton#WatchIconBtn {
    background: @{CARD}@; border: 1px solid @{BORDER_STRONG}@; border-radius: 12px; padding: 0;
    min-width: 42px; max-width: 42px; min-height: 42px; max-height: 42px;
}
QPushButton#WatchIconBtn:hover { background: @{RAISED}@; }
QPushButton#WatchIconBtn:pressed { background: @{BORDER_STRONG}@; }
/* Filter box: an underline, no box */
QLineEdit#Filter {
    background: transparent; border: none; border-bottom: 1px solid rgba(255,255,255,36);
    border-radius: 0; padding: 8px 2px 10px 2px; font-size: 15px;
    color: @{TEXT_HI}@; selection-background-color: @{ACCENT}@; selection-color: #FFFFFF;
}
QLineEdit#Filter:focus { border-bottom: 1px solid rgba(255,255,255,150); }

/* Slim scrollbars */
QScrollBar:vertical { background: transparent; width: 9px; margin: 4px 2px; }
QScrollBar::handle:vertical {
    background: rgba(255,255,255,32); border-radius: 4px; min-height: 32px;
}
QScrollBar::handle:vertical:hover { background: rgba(255,255,255,80); }
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical { height: 0; }
QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical { background: transparent; }
QScrollBar:horizontal { background: transparent; height: 9px; margin: 2px 4px; }
QScrollBar::handle:horizontal {
    background: rgba(255,255,255,32); border-radius: 4px; min-width: 32px;
}
QScrollBar::handle:horizontal:hover { background: rgba(255,255,255,80); }
QScrollBar::add-line:horizontal, QScrollBar::sub-line:horizontal { width: 0; }
QScrollBar::add-page:horizontal, QScrollBar::sub-page:horizontal { background: transparent; }

/* Menus: the design's card (theme.cpp's MenuCardPainter paints it under a frameless, translucent popup) and its rows, which the app
   style paints (drawMenuRow): no QMenu::item rule here, or the stylesheet would draw them itself. */
QMenu {
    background: transparent; color: #E6E8EC;
    border: 1px solid transparent; border-radius: 22px; padding: 7px;
    font-size: 14px; font-weight: 400;
}
QMenu::separator { height: 1px; background: rgba(255,255,255,20); margin: 6px 8px; }
QMenu::scroller { height: 14px; background: transparent; }
/* Header row (QWidgetAction) naming what the menu acts on. */
#MenuHeader { background: transparent; }
#MenuHeaderTitle { color: @{TEXT_HI}@; font-size: 16px; font-weight: 700; background: transparent; }
#MenuHeaderSub { color: @{TEXT_DIM}@; font-size: 13px; background: transparent; }
#MenuHeaderNum {
    color: @{INK}@; background: @{FACE}@; border: none;
    border-radius: 21px; padding: 0;
    min-width: 44px; max-width: 44px; min-height: 44px; max-height: 44px;
}

/* Tooltips — a rounded card like the menus: _TabFocusStyle.polish makes the
   QTipLabel window frameless + translucent and _TipCardPainter paints the
   CARD fill + ACCENT_LINE hairline (radius 8) under the text; the QSS only
   keeps the box metrics + text colour. */
QToolTip {
    background: transparent; color: @{INK}@; font-size: 13px; font-weight: 700;
    border: 1px solid transparent; border-radius: 16px; padding: 7px 13px;
}

/* Dialogs + message boxes */
QMessageBox, QDialog { background-color: @{APP_BG}@; }
QMessageBox QLabel, QDialog QLabel { color: @{TEXT}@; background: transparent; }

/* Generic buttons (dialogs / message boxes — the OSD is scoped separately) */
/* Ambient: every plain button is a white face with dark text. */
QPushButton {
    color: @{INK}@;
    background-color: @{FACE}@;
    border: 2px solid transparent;
    border-radius: 18px;
    padding: 8px 20px; min-width: 64px; font-weight: 700;
    outline: none; /* no native dotted focus rect — rings come from QSS */
}
QPushButton:hover { background-color: #FFFFFF; }
QPushButton:pressed { background-color: #DADDE2; }
QPushButton:default { border-color: @{INK}@; }
QPushButton:disabled {
    color: @{TEXT_DIM}@; background-color: rgba(255,255,255,40);
    border-color: transparent;
}

/* Text inputs */
QLineEdit {
    background-color: #000000; border: 1px solid rgba(255,255,255,26);
    border-radius: 14px; padding: 10px 14px;
    color: @{TEXT_HI}@; selection-background-color: @{ACCENT}@; selection-color: #FFFFFF;
}
QLineEdit:focus { border-color: rgba(255,255,255,150); }
QTextEdit, QPlainTextEdit {
    background-color: #000000; border: 1px solid rgba(255,255,255,20);
    border-radius: 14px; color: @{TEXT}@;
    selection-background-color: @{ACCENT}@; selection-color: #FFFFFF;
}
QProgressBar {
    background-color: rgba(255,255,255,36); border: none;
    border-radius: 2px; height: 4px; text-align: center; color: @{TEXT}@;
}
QProgressBar::chunk { background: @{GRAD_ACCENT}@; border-radius: 2px; }

/* ====================================================================== */
/*  Custom frameless title bar                                            */
/* ====================================================================== */
/* The header paints the room itself; fonts are set in code. */
#TitleBar { background: transparent; border: none; }
#TitleAppName { color: @{TEXT_HI}@; background: transparent; }
#TitleSep { color: @{TITLE_SEP}@; font-size: 12px; }
#TitleProfile { color: @{TEXT_DIM}@; background: transparent; }
#HeaderNav { background: transparent; border: none; }
/* Native caption-button look: 46x40 (set in code), square corners, flush to
   the window's top-right — a deliberate usability override of the design's
   smaller 34x28 rounded pills. */
/* QSS min-width beats setFixedSize(), so a bare `min-width: 0` let the layout
   squeeze these to their 16px sizeHint — pin the width here instead
   (min/max-width are content-box: border + padding come on top). */
QPushButton#WinMin, QPushButton#WinMax, QPushButton#WinClose {
    background: transparent; border: none; border-radius: 0; padding: 0;
    min-width: 46px; max-width: 46px;
}
QPushButton#WinMin:hover, QPushButton#WinMax:hover { background: rgba(255,255,255,20); }
QPushButton#WinClose:hover { background: @{_rgba(DANGER, 230)}@; }
QPushButton#WinMin:pressed, QPushButton#WinMax:pressed { background: @{BORDER_STRONG}@; }
QPushButton#WinClose:pressed { background: @{_rgba(DANGER, 170)}@; }

/* Now-playing card (top-left of the video): NowPlayingCard paints its black glass; fonts are set in code. */
#NowPlayingName { color: @{TEXT_HI}@; background: transparent; }
#NowPlayingLiveText { color: #FF6B7C; background: transparent; }
#NowPlayingLive { background: transparent; border: none; }
#NowPlayingProgram { color: #E6E8EC; background: transparent; }
#NowPlayingTime { color: #C9CCD2; background: transparent; }
#NowPlayingLogo { background: transparent; border: none; }
)QSS",
R"QSS(
/* TV Guide / EPG grid (panes are custom-painted from tokens) */
#EpgScroll { background: transparent; border: none; }
#EpgRuler, #EpgChannelCol, #EpgGrid { background: transparent; }
#EpgSubtitle { color: @{TEXT_SOFT}@; background: transparent; }

/* ====================================================================== */
/*  Sidebar                                                               */
/* ====================================================================== */
#Sidebar { background: @{SURFACE}@; border-right: 1px solid @{BORDER}@; }
#SidebarBrand { background: transparent; }
#BrandWord { color: @{TEXT_HI}@; font-size: 15px; font-weight: 800; }
#BrandSub { color: @{TEXT_DIM}@; font-size: 8px; font-weight: 600; }
#SidebarDivider { background: @{BORDER}@; border: none; max-height: 1px; }
/* The header's page links: words, the current one bright and bold over the room's underline (NavPill). */
QPushButton#NavButton {
    text-align: center; color: @{TEXT_SOFT}@;
    background: transparent; border: none;
    border-radius: 0; padding: 0;
    font-size: 15px; font-weight: 500; min-width: 0;
}
QPushButton#NavButton:hover { background: transparent; color: @{TEXT_HI}@; }
/* checked: the fill + rail are home_page._NavPill, one widget behind the
   buttons that glides between entries — the button itself stays clear */
QPushButton#NavButton:checked {
    background: transparent; color: @{TEXT_HI}@; font-weight: 700;
}
QPushButton#NavButton:checked:hover { background: transparent; }
QPushButton#NavButton:disabled { color: @{TEXT_DISABLED}@; }
/* NavButton's checked-state rail is now painted by draw_active_rail() (the
   design's floating inset bar, not a full-bleed border) — the border-left
   above stays transparent purely to reserve layout space so callers can
   call draw_active_rail() from NavButton.paintEvent() without a text
   reflow. See draw_active_rail() docstring. */
QLabel#SoonBadge {
    color: @{ACCENT_HI}@; background: @{ACCENT_FILL}@;
    border: 1px solid @{ACCENT_LINE}@; border-radius: 7px;
    font-size: 9px; font-weight: 800; letter-spacing: 1px; padding: 1px 6px;
}
QPushButton#SidebarCollapse {
    color: @{TEXT_DIM}@; background: transparent; border: 1px solid transparent;
    border-radius: 10px; font-size: 16px; min-width: 0; padding: 0;
}
QPushButton#SidebarCollapse:hover { color: @{TEXT_HI}@; background: @{WHITE_HOVER}@; }
/* Version label pinned at the very bottom of the sidebar (design: mono
   500/11px, TEXT_FAINT). */
#SidebarVersion { color: @{TEXT_FAINT}@; background: transparent; }

/* ====================================================================== */
/*  Dashboard content                                                     */
/* ====================================================================== */
#DashScroll { background: transparent; border: none; }
#DashContent { background: transparent; }
#DashScroll > QWidget { background: transparent; }
/* Section and page titles: display type set in code. */
#SectionTitle { color: @{TEXT_HI}@; background: transparent; }
#PageTitle { color: @{TEXT_HI}@; background: transparent; }
#PageSubtitle { color: @{TEXT_SOFT}@; background: transparent; }
#StatCard { background: @{CARD}@; border: 1px solid rgba(255,255,255,20); border-radius: 20px; }
#StatLabel { color: @{TEXT_DIM}@; font-size: 11px; font-weight: 700; letter-spacing: 1px; }
#StatValue { color: @{TEXT_HI}@; }


/* Add-playlist card */
#AddCardNew { background: transparent; border: 2px dashed rgba(255,255,255,46); border-radius: 20px; }
#AddCardNew:hover { border: 2px dashed rgba(255,255,255,110); }
#CardBadge {
    color: @{ON_OK}@; background: @{OK}@;
    border-radius: 5px; padding: 1px 6px; font-size: 8px; font-weight: 700;
}

/* Horizontal scrollers */
#RowScroll { background: transparent; border: none; }
#RowScroll > QWidget { background: transparent; }

/* Empty states */
#EmptyTitle { color: @{TEXT_HI}@; }
#EmptyHint { color: #A3A7AF; }

/* Search + Settings sub-pages */
/* Search: a big white pill */
/* Search: the field sits on a painted white pill (SearchPill); rows paint their own selection */
QLineEdit#DashSearch {
    background: transparent; border: none; padding: 0; color: @{INK}@;
    selection-background-color: @{ACCENT}@; selection-color: #FFFFFF;
}
#SearchGroup { color: @{TEXT_SOFT}@; background: transparent; }
#SearchRow { background: transparent; border: none; }
#SearchRowLogo { background: transparent; border: none; }
#SearchRowName { color: @{TEXT_HI}@; background: transparent; }
#SearchRowMeta { color: @{TEXT_DIM}@; background: transparent; }
#SearchRowHint { color: @{TEXT_SOFT}@; background: transparent; }
QPushButton#SearchChip {
    background: transparent; color: #D3D6DB; border: 1px solid rgba(255,255,255,84); border-radius: 19px; padding: 0 19px;
}
QPushButton#SearchChip:hover { background: rgba(255,255,255,15); color: @{TEXT_HI}@; }
QPushButton#SearchChip:pressed { background: rgba(255,255,255,30); }
QPushButton#SearchChip:checked { background: @{FACE}@; color: @{INK}@; border-color: @{FACE}@; }
QPushButton#SearchChip:checked:hover { background: #FFFFFF; border-color: #FFFFFF; }
QPushButton#SearchChip[focusVisible="true"] { border: 2px solid @{FACE}@; }
QPushButton#SearchChip[focusVisible="true"]:checked { border: 2px solid @{INK}@; }

/* Settings: colours only, the fonts are set in code (a QSS font-size would override them).
   Hairlines, swatches, switches and the App rows paint themselves. */
#SettingsSectionTitle, #SettingsRowLabel, #SettingsAccountName, #AccentName { color: @{TEXT_HI}@; background: transparent; }
#SettingsRowHint { color: #8C9099; background: transparent; }
#AccountMetaLabel, #AccountMetaValue { color: #A3A7AF; background: transparent; }
#AccountMetaValue[tone="warn"] { color: @{GOLD}@; }
#AccountMetaValue[tone="bad"] { color: @{DANGER_HI}@; }
#AccountBadge { background: transparent; border: none; }
#AccountBadgeDot { background: @{OK}@; border-radius: 3px; }
#AccountBadgeDot[ok="false"] { background: #8C9099; }
#AccountBadgeText { color: @{OK}@; background: transparent; }
#AccountBadgeText[ok="false"] { color: #C9CCD2; }
#DecoderPill { background: transparent; border: 1px solid rgba(255,255,255,36); border-radius: 17px; }
#DecoderPillDot { background: #8C9099; border-radius: 3px; }
#DecoderPillDot[state="sw"] { background: #C9CCD2; }
#DecoderPillDot[state="hw"] { background: @{OK}@; }
#DecoderPillText { color: #C9CCD2; background: transparent; }
#DecoderPillText[state="hw"] { color: @{OK}@; }

/* Sign-in: the card on the room, white pill fields with ink text, the promise under a hairline at its foot */
#LoginCard, #SplashCard { background: #0E0F12; border: 1px solid rgba(255,255,255,20); border-radius: 26px; }
#LoginTitle { color: @{TEXT_HI}@; background: transparent; }
#LoginSub { color: #B9BCC4; background: transparent; }
#LoginStatus { color: #FF8E9B; background: transparent; }
#LoginFoot { background: transparent; border: none; border-top: 1px solid rgba(255,255,255,15); border-radius: 0; }
#LoginFooter { color: #8C9099; background: transparent; }
#LoginFieldLabel { color: #B9BCC4; background: transparent; }
#LoginFieldLabel[invalid="true"] { color: #FF8E9B; }
#LoginFieldOptional { color: #73777F; background: transparent; }
QLineEdit#LoginField {
    background-color: @{FACE}@; border: 2px solid transparent; border-radius: 23px;
    padding: 0 4px 0 16px; color: @{INK}@;
    selection-background-color: @{ACCENT}@; selection-color: #FFFFFF;
}
QLineEdit#LoginField:focus { border-color: @{ACCENT}@; }
QLineEdit#LoginField[invalid="true"] { border-color: #FF4559; }
QLineEdit#LoginField:disabled { color: #73777F; background-color: rgba(255,255,255,170); }
QPushButton#LoginClose {
    background: @{FACE}@; border: none; border-radius: 16px; padding: 0;
    min-width: 34px; max-width: 34px; min-height: 34px; max-height: 34px;
}
QPushButton#LoginClose:hover { background: #FFFFFF; }
#SettingsCard { background: transparent; border: none; border-radius: 0; }
/* A single row inside Playback/Appearance: label+hint (left) & a control
   (right), 11px vertical padding + a hairline bottom border — matches the
   design's srow(); the last row in a card omits the border. */
)QSS",
R"QSS(
/* Pill toggle switch (Prefer HLS / Low latency) is a plain QWidget (see
   _ToggleSwitch in home_page.py) — it paints itself from theme tokens
   directly, no QSS needed here. */
/* App-grid action rows (icon + label + trailing caret) — a _Clickable frame,
   not a QPushButton, so the caret can sit flush right regardless of label
   length; see _app_action_row in home_page.py. */
/* Danger row (Remove current profile) — its own red-tinted panel, a sibling
   of the App card rather than nested inside it (matches the design). */
/* Disabled-row colours: see _qss_home() [off] rules. (A descendant rule
   keyed on the ANCESTOR's pseudo-state, e.g. '#DangerBtn:disabled
   #DangerTitle', is matched by Qt regardless of that state.) */

/* ====================================================================== */
/*  Spotlight billboard hero (paintEvent draws backdrop + scrim)          */
/* ====================================================================== */
#HeroBillboard {
    background: @{GRAD_HERO}@;
    border: 1px solid @{ACCENT_LINE}@;
    border-radius: 20px;
}
/* Hero's LIVE eyebrow pill: a translucent red TINT + tinted text, not a
   solid red fill — matches the design's `rgba(255,77,109,.18)` pill exactly
   (the pill container carries this; the dot inside is a theme.LiveDot and
   pulses, the text is a plain QLabel and doesn't). */
#LivePill {
    background: @{LIVE_FILL}@; border: 1px solid @{_rgba(LIVE, 115)}@;
    border-radius: 7px; padding: 4px 10px;
}
#LivePillText { color: @{LIVE_HI}@; font-size: 10px; font-weight: 700; background: transparent; }
/* Smaller sibling used by the now-playing card + search rows (design's
   `padding:'2px 7px', borderRadius:'6px'` red-tint chip). Now-playing's dot
   pulses (theme.LiveDot); the search-row chip is fully static in the design. */
#LiveChipRed {
    background: @{LIVE_FILL}@; border: 1px solid @{LIVE_LINE}@;
    border-radius: 6px; padding: 2px 7px;
}
#LiveChipRedText { color: @{LIVE_HI}@; font-size: 9px; font-weight: 700; background: transparent; }
/* Same red-tint chip but a single static QLabel ("* LIVE" bullet+text, no
   separate dot widget) — search rows, which the design also never pulses. */
#LiveChipRedFlat {
    color: @{LIVE_HI}@; background: @{LIVE_FILL}@; border: 1px solid @{LIVE_LINE}@;
    border-radius: 6px; padding: 2px 7px; font-size: 9px; font-weight: 700;
}
QProgressBar#HeroProgress {
    background: rgba(255,255,255,18); border: none;
    border-radius: 2px; max-height: 4px;
}
QProgressBar#HeroProgress::chunk { background: @{GRAD_ACCENT}@; border-radius: 2px; }
/* ====================================================================== */
/*  Spotlight cinematic hero (paintEvent draws the art; QSS = chrome)      */
/* ====================================================================== */
#SpotHero { background: transparent; border: none; }
#SpotSearchPill, #SpotProfileChip {
    background: @{FACE}@;
    border: 1px solid transparent; border-radius: 19px;
}
#SpotSearchPill:hover, #SpotProfileChip:hover {
    border-color: transparent; background: #FFFFFF;
}
#SpotSearchText { color: @{INK_SOFT}@; background: transparent; }
#SpotProfileName { color: @{INK}@; background: transparent; }
#SpotProfileCaret { background: transparent; }
#SpotEyebrow { color: @{TEXT_DIM}@; background: transparent; }
#SpotLive { color: @{LIVE_HI}@; background: transparent; }
#SpotQuality { background: transparent; }
#SpotTime { color: @{TEXT_SOFT}@; background: transparent; }
#SpotLeft { color: @{TEXT_FAINT}@; background: transparent; }
#HeaderTools { background: transparent; }
#SpotTitle { color: @{TEXT_HI}@; background: transparent; }
#SpotProgram { color: @{TEXT}@; background: transparent; }
#SpotSub { color: @{TEXT_SOFT}@; background: transparent; }
#SpotLogo {
    background: rgba(255,255,255,12); border: 1px solid @{BORDER}@; border-radius: 12px;
}
QPushButton#SpotWatch {
    color: @{INK}@; background: @{FACE}@;
    border: 2px solid transparent; border-radius: 24px;
    padding: 13px 28px; font-size: 16px; font-weight: 700;
}
QPushButton#SpotWatch:hover { background: #FFFFFF; }
QPushButton#SpotWatch:pressed { background: #DADDE2; }
QPushButton#SpotGlassBtn {
    color: @{INK}@; background: @{FACE}@;
    border: 2px solid transparent; border-radius: 24px;
    padding: 13px 24px; font-size: 16px; font-weight: 700; min-width: 0;
}
QPushButton#SpotGlassBtn:hover {
    background: #FFFFFF; border-color: transparent;
}

/* Compact "Your playlists" cards (bottom of Spotlight home) */
#PlaylistCard { background: @{CARD}@; border: 1px solid rgba(255,255,255,20); border-radius: 20px; }
#PlaylistCard:hover { border-color: rgba(255,255,255,46); }
#PlaylistCard[active="true"] { background: @{CARD}@; border: 1px solid rgba(255,255,255,120); }
#PlaylistName { color: @{TEXT_HI}@; font-size: 17px; font-weight: 700; }
#PlaylistMeta { color: @{TEXT_DIM}@; }
/* 40px icon block on a playlist card (ph-fill ph-stack) — gradient wash when
   that playlist is active, flat RAISED otherwise (design's p.active ternary). */
#PlaylistIcon { background: @{FACE}@; border-radius: 22px; }
#PlaylistIcon[active="true"] { background: @{FACE}@; }
#TileCol { background: transparent; }

/* ====================================================================== */
/*  Landscape backdrop tiles (carousels)                                  */
/* ====================================================================== */
#BackdropTile { border-radius: 14px; }
#TileNameLand { color: @{TEXT_HI}@; font-size: 13px; font-weight: 700; background: transparent; }
/* Over-artwork chip: neutral dark (not red-tinted) so it reads against any
   backdrop hue — matches the design's `rgba(10,12,20,.72)` land() chip
   exactly. Static (no pulse) in the design; carries its own dot, unlike
   #LivePill/#LiveChipRed the dot here is just part of the label text since
   nothing in this chip ever animates. */
#LiveChip {
    color: @{WHITE}@; background: @{_rgba(APP_BG, 184)}@;
    border-radius: 6px; padding: 3px 7px; font-weight: 700;
}
#HdChip {
    color: @{ON_OK}@; background: @{OK}@;
    border-radius: 6px; padding: 1px 7px; font-weight: 800;
}
#UhdChip {
    color: @{ON_GOLD}@; background: @{GOLD}@;
    border-radius: 6px; padding: 1px 7px; font-weight: 800;
}

/* ====================================================================== */
/*  Video overlays (zap banner, reconnect panel, toast)                   */
/* ====================================================================== */
QLabel#Toast { color: #F4F5F7; background: transparent; border: none; padding: 0; }

/* ====================================================================== */
/*  Provider-unreachable banner (full-width strip under the title bar)    */
/* ====================================================================== */
QFrame#NetBanner { background: transparent; border: none; }
QFrame#NetBannerPill { background: rgba(255,69,89,36); border: 1px solid rgba(255,69,89,102); border-radius: 24px; }
#NetBannerText { color: #FFD0D6; background: transparent; }
#NetBannerMark { background: transparent; }
QPushButton#NetBannerClose {
    color: @{TEXT_DIM}@; background: transparent; border: 1px solid transparent; border-radius: 8px;
    font-size: 14px; padding: 3px 7px; min-width: 0;
}
QPushButton#NetBannerClose:hover { color: @{TEXT_HI}@; background: @{WHITE_HOVER}@; }
QPushButton#NetBannerClose:pressed { background: @{BORDER_STRONG}@; }


/* Channel list rows are painted by _ChannelDelegate: neutralize the global
   QListWidget::item chrome so nothing (padding, rail, tint) sits underneath. */
QListWidget#ChannelList { padding: 4px 0 8px 0; }
QListWidget#ChannelList::item,
QListWidget#ChannelList::item:hover,
QListWidget#ChannelList::item:selected {
    background: transparent; border: none; margin: 0; padding: 0;
}

/* Loading / empty / no-match / error state shown in place of the list
   (a widgets.EmptyState inside this transparent holder) */
#ChannelState { background: transparent; }

/* Window-level notice ("Switched to Cabin", save failures) — the same
   raised glass chip as the video's #Toast, floated over any page. */
QLabel#WindowNotice { color: #F4F5F7; background: transparent; border: none; padding: 0; }

/* ---- clickable frames (_Clickable): hover extras. Held (`down`) and
   keyboard-focus (`focusVisible`) states live in _qss_states(). ---- */
#AddCardNew:hover { background: rgba(255,255,255,8); }

/* ---- Home hero ---- */
#LivePill { padding: 4px 10px 4px 9px; }
#SpotHero #UhdChip, #SpotHero #HdChip { padding: 3px 8px; border-radius: 7px; }


/* ---- empty states (widgets.EmptyState; the dashed card only paints when
   it is a styled frame — EmptyState(framed=True)) ---- */
#EmptyState { background: transparent; border: 1px dashed rgba(255,255,255,56); border-radius: 14px; }
#EmptyIcon { background: transparent; border: none; }
#EmptyTitle, #EmptyHint { background: transparent; }

/* ---- carousels: in-tile second line + hover paddles (widgets.attach_row_paddles) ---- */
#TileMeta { color: @{TEXT_DIM}@; font-size: 11px; font-weight: 500; background: transparent; }
QPushButton#RowPaddle {
)QSS",
R"QSS(    background: @{FACE}@; border: 1px solid transparent;
    border-radius: 17px; padding: 0;
    min-width: 34px; max-width: 34px; min-height: 34px; max-height: 34px; /* 36px disc */
}
QPushButton#RowPaddle:hover { background: #FFFFFF; border-color: transparent; }
QPushButton#RowPaddle:pressed { background: #DADDE2; border-color: transparent; }

/* ---- global search ---- */
#SearchCount { color: @{TEXT_SOFT}@; background: transparent; }
#SearchMore { color: @{TEXT_FAINT}@; font-size: 12px; font-weight: 500; padding: 8px 4px 2px 4px; }

/* ---- settings ---- */
/* Danger row labels key on their OWN `off` property: a descendant rule on
   the parent's `:disabled` is not re-resolved reliably for the children. */
/* decoder pill: green only for real hardware decode; neutral chip for
   software / idle (keyed on the text's OWN property: a descendant rule on
   the pill's property never re-resolves for the child) */

/* ---- TV Guide ---- */
#EpgEmpty { color: @{TEXT_DIM}@; font-size: 15px; font-weight: 600; background: transparent; }
#EpgPopup { background: @{CARD}@; border: 1px solid rgba(255,255,255,22); border-radius: 20px; }
#EpgPopupChannel { color: @{TEXT_SOFT}@; background: transparent; }
#EpgPopupTitle { color: @{TEXT_HI}@; font-size: 16px; font-weight: 700; background: transparent; }
#EpgPopupTime { color: @{TEXT}@; background: transparent; }
#EpgPopupWhen { color: @{TEXT_DIM}@; background: transparent; }
#EpgPopupDesc { color: @{TEXT}@; font-size: 12.5px; font-weight: 500; background: transparent; }
QPushButton#EpgPopupWatch {
    color: @{INK}@; background: @{FACE}@; border: 2px solid transparent; border-radius: 17px;
    padding: 7px 18px; font-size: 14px; font-weight: 700; min-width: 0;
}
QPushButton#EpgPopupWatch:hover { background: #FFFFFF; }
QPushButton#EpgPopupWatch:pressed { background: #DADDE2; }

/* Letterbox black behind the video. Scoped by objectName: a selector-less
   sheet on the container would cascade into every overlay child and turn
   the glass panels below into opaque black slabs. */
QWidget#VideoSurface { background: #000000; }

/* The video's states (the design's AmStates): they paint their own shade and marks; fonts are set in code. */
QFrame#VideoStatusPanel { background: transparent; border: none; }
QWidget#VideoDim { background: rgba(0,0,0,153); }
#VideoStatusText { color: @{TEXT_HI}@; background: transparent; }
#VideoIdle, #VideoIdleIcon { background: transparent; }
#VideoIdleTitle { color: @{TEXT_HI}@; background: transparent; }
#VideoIdleHint { color: #A3A7AF; background: transparent; }
#ReconnectPanel, #ReconnectIcon { background: transparent; border: none; }
#ReconnectText { color: @{TEXT_HI}@; background: transparent; }
#ReconnectDetail { color: #A3A7AF; background: transparent; }
QLabel#ZapBanner { background: transparent; border: none; padding: 0; }  /* the chip paints itself */

/* Designed dialogs (ui/dialogs.cpp), the design's AmDialogs card. Fonts are set in code; the keys paint themselves. */
#DialogCard {
    background: #0E0F12;
    border: 1px solid rgba(255,255,255,20); border-radius: 26px;
}
#DialogHead { background: transparent; }
/* A painted face (ambient::FacePushButton): no box from the generic QPushButton rule, whose min-width would widen a short label. */
QPushButton[variant="face"] { min-width: 0; padding: 0; border: none; }  /* FacePushButton paints itself and sizes itself */
QLabel#DialogIcon { background: @{FACE}@; border: none; border-radius: 25px; }
QLabel#DialogAvatar { background: transparent; border: none; }
#DialogTitle, #AccountName { color: @{TEXT_HI}@; background: transparent; }
#DialogText { color: #B9BCC4; background: transparent; }
#DialogTextDim { color: #D3D6DB; background: #000000; border-radius: 16px; padding: 14px 18px; }
#DialogHint { color: #8C9099; background: transparent; }
QPushButton#DialogClose {
    background: @{FACE}@; border: none; border-radius: 16px; padding: 0;
    /* pin the 34x34 box set in code (a bare min-width:0 let it shrink to 16px) */
    min-width: 34px; max-width: 34px; min-height: 34px; max-height: 34px;
}
QPushButton#DialogClose:hover { background: #FFFFFF; }
#HotkeyRow { background: transparent; border: none; border-top: 1px solid rgba(255,255,255,15); }
QLabel#KeyCap { color: @{INK}@; background: @{FACE}@; border: none; border-radius: 15px; padding: 0 12px; }
#HotkeyText { color: #D3D6DB; background: transparent; }
QLabel#StatusDot { background: @{DANGER_HI}@; border-radius: 3px; }
QLabel#StatusDot[tone="ok"] { background: @{OK}@; }
QLabel#StatusChip { background: transparent; border: none; padding: 0; color: @{DANGER_HI}@; }
QLabel#StatusChip[tone="ok"] { color: @{OK}@; }
#DialogPanel { background: #000000; border: none; border-radius: 16px; }
#AccountRow { background: transparent; border: none; border-top: 1px solid rgba(255,255,255,15); }
#AccountRow[first="true"] { border-top: none; }
#DialogKey { color: #8C9099; background: transparent; }
#DialogValue { color: @{TEXT_HI}@; background: transparent; }
#DialogValue[tone="ok"] { color: @{OK}@; }
#DialogValue[tone="bad"] { color: @{DANGER_HI}@; }
#DialogValue[tone="warn"] { color: @{GOLD}@; }

/* Top-right quality badges (4K = GOLD, FHD/HD = OK green, rest neutral) + clock. */
#VideoBadges { background: transparent; }
QLabel#VideoBadge { color: @{TEXT_HI}@; background: transparent; border: none; }
QLabel#VideoFps { color: #C9CCD2; background: transparent; }
QLabel#VideoBadge[tone="uhd"] { color: @{GOLD}@; }
QLabel#VideoBadge[tone="hd"] { color: @{OK}@; }
QLabel#VideoClock { color: @{TEXT_HI}@; background: transparent; }

#LoginStatus[tone="busy"] { color: #B9BCC4; }
#LoginStatus[tone="error"] { color: #FF8E9B; }

#SplashTitle { color: @{TEXT_HI}@; background: transparent; }
#SplashHost { color: #8C9099; background: transparent; }
#SplashStatus { color: #D3D6DB; background: transparent; }
#SplashSkipRow { background: transparent; border: none; }
#SplashRule { background: rgba(255,255,255,15); border: none; }
QLabel#SplashEsc { color: @{INK}@; background: @{FACE}@; border: none; border-radius: 12px; padding: 0 9px; }
QMessageBox#StartupNotice QLabel#qt_msgbox_informativelabel { min-width: 340px; }

#UpdateStatus { color: #D3D6DB; background: transparent; }
#UpdateStatus[tone="error"] { color: #FF8E9B; }
#UpdateTitle { color: @{TEXT_HI}@; background: transparent; }
#UpdateSub { color: #B9BCC4; background: transparent; }
QTextEdit#UpdateNotes {
    background: #000000; border: none; border-radius: 16px;
    color: #D3D6DB; padding: 2px 6px;
}

/* ---- pressed: bordered neutral buttons dip into the accent ---- */
QPushButton#SpotGlassBtn:pressed {
    background: #DADDE2; border-color: transparent;
}
/* ---- pressed: flat (borderless) buttons get a firmer neutral wash ---- */
)QSS",
R"QSS(QPushButton#NavButton:pressed, QPushButton#BrowserTitle:pressed,
QPushButton#SidebarCollapse:pressed {
    background: transparent; color: @{TEXT}@;
}
QPushButton#NavButton:checked:pressed { background: transparent; }
/* ---- pressed: primaries keep their gradient, just deeper ---- */
QPushButton#EpgPopupWatch:pressed, QPushButton#SpotWatch:pressed {
    background: #DADDE2;
}

/* ---- keyboard focus: a ring that never looks like hover, and never
   changes the box size (every ring colours an EXISTING 1px border —
   buttons that had none reserve a transparent one, padding -1px) ---- */
/* Keyboard focus on a white face: a dark ring inside its edge (the face itself is the bright part) */
QPushButton[focusVisible="true"] { border-color: @{INK}@; }
QPushButton[focusVisible="true"]:default { border-color: @{INK}@; }
QPushButton#SpotGlassBtn[focusVisible="true"] {
    border-color: @{INK}@;
}
/* flat (borderless-looking) buttons: hover wash + an accent hairline ring.
   NavButton's ring is painted by _NavButton.paintEvent (its left border is
   the rail's reserved space), so it only gets the wash here. */
QPushButton#BrowserTitle[focusVisible="true"],
QPushButton#LiveBackBtn[focusVisible="true"], QPushButton#WatchIconBtn[focusVisible="true"],
QPushButton#SidebarCollapse[focusVisible="true"], QPushButton#NetBannerClose[focusVisible="true"] {
    background: rgba(255,255,255,20); color: @{TEXT_HI}@; border-color: transparent;
}
/* NavButton paints its own ring */
QPushButton#NavButton[focusVisible="true"] { background: transparent; color: @{TEXT_HI}@; border-color: transparent; }
QPushButton#NavButton[focusVisible="true"]:checked { background: transparent; }
QPushButton#EpgPopupWatch[focusVisible="true"], QPushButton#SpotWatch[focusVisible="true"] {
    border-color: @{INK}@;
}

/* ---- _Clickable frames (home_page.py): held = down="true", keyboard focus ---- */
#PlaylistCard[down="true"] { background: @{RAISED}@; border-color: rgba(255,255,255,60); }
#SpotSearchPill[down="true"], #SpotProfileChip[down="true"] {
    background: #DADDE2; border-color: transparent;
}
#AddCardNew[down="true"] { background: rgba(255,255,255,14); border: 2px dashed rgba(255,255,255,140); }
#PlaylistCard[focusVisible="true"] { border-color: @{FACE}@; }
#SpotSearchPill[focusVisible="true"], #SpotProfileChip[focusVisible="true"] {
    border-color: @{INK}@;
}
#AddCardNew[focusVisible="true"] { border: 2px dashed @{FACE}@; }
)QSS",
};
const char *const kOsdQssParts[] = {
R"QSS(
/* The fullscreen bar (OsdBar paints its own black glass; the keys paint themselves). Fonts are set in code. */
QWidget#OsdBar { background: transparent; border: none; }
QLabel { color: @{OSD_TEXT}@; background: transparent; }
QLabel#DelayLabel { color: #8FD3FF; }
QLabel#OsdChannelLabel { color: @{TEXT_HI}@; }
QLabel#OsdResLabel { color: #C9CCD2; }
)QSS",
};
