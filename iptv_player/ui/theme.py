"""Neo-glassmorphism dark theme (styling only — no live blur, no GL-path effects).

The "glass" is achieved with translucent panel backgrounds layered over a dark
gradient window, thin light borders, and neon accents — cheap, GPU-cached via
Qt stylesheets, and completely off the video render path (so 4K playback stays
smooth). Real desktop-blur acrylic is intentionally NOT used (it conflicts with
the embedded mpv GL surface).
"""

from __future__ import annotations

from PySide6.QtGui import QFont
from PySide6.QtWidgets import QApplication

# --- palette ---------------------------------------------------------------- #
BG_TOP = "#0b0f17"      # deep charcoal
BG_BOTTOM = "#0e1626"   # deep navy
ACCENT = "#38e1ff"      # neon cyan
ACCENT_BLUE = "#4d8cff"  # neon blue
TEXT = "#d6deea"
TEXT_DIM = "#8a99b3"

STYLESHEET = f"""
QMainWindow, QDialog {{ background: {BG_BOTTOM}; }}

#Root {{
    background: qlineargradient(x1:0, y1:0, x2:1, y2:1,
        stop:0 {BG_TOP}, stop:1 {BG_BOTTOM});
}}
QWidget {{ color: {TEXT}; }}

/* Frosted-glass panels (translucent over the gradient) */
QFrame#GlassPanel {{
    background: qlineargradient(x1:0, y1:0, x2:0, y2:1,
        stop:0 rgba(38,47,64,180), stop:0.07 rgba(25,32,46,165),
        stop:1 rgba(17,22,33,165));
    border: 1px solid rgba(255,255,255,22);
    border-radius: 16px;
}}
QLabel#PanelHeader {{
    color: {TEXT_DIM};
    font-size: 11px; font-weight: 700; letter-spacing: 2px;
    padding: 2px 6px 4px 8px;
    background: transparent;
}}

/* Channel / category lists */
QListWidget {{
    background: transparent; border: none; outline: 0; padding: 2px;
}}
QListWidget::item {{
    color: {TEXT};
    padding: 7px 10px; margin: 2px 4px;
    border-radius: 9px;
    border-left: 3px solid transparent;
}}
QListWidget::item:hover {{ background: rgba(255,255,255,16); }}
QListWidget::item:selected {{
    background: qlineargradient(x1:0, y1:0, x2:1, y2:0,
        stop:0 rgba(56,140,220,80), stop:1 rgba(56,140,220,18));
    border-left: 3px solid {ACCENT};
    color: #9becff;
}}

/* Filter box */
QLineEdit#Filter {{
    background: rgba(11,15,23,170);
    border: 1px solid rgba(255,255,255,22);
    border-radius: 10px; padding: 6px 10px;
    color: {TEXT}; selection-background-color: {ACCENT_BLUE};
}}
QLineEdit#Filter:focus {{ border: 1px solid {ACCENT}; }}

/* Slim scrollbars */
QScrollBar:vertical {{ background: transparent; width: 9px; margin: 4px 2px; }}
QScrollBar::handle:vertical {{
    background: rgba(255,255,255,38); border-radius: 4px; min-height: 32px;
}}
QScrollBar::handle:vertical:hover {{ background: rgba(120,200,255,130); }}
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {{ height: 0; }}
QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical {{ background: transparent; }}

QSplitter::handle {{ background: transparent; }}
QSplitter::handle:horizontal {{ width: 10px; }}

/* Menu / status */
QMenuBar {{ background: transparent; color: {TEXT_DIM}; }}
QMenuBar::item {{ background: transparent; padding: 6px 12px; }}
QMenuBar::item:selected {{ background: rgba(255,255,255,18); border-radius: 6px; color: {TEXT}; }}
QMenu {{
    background: #121a28; border: 1px solid rgba(255,255,255,22);
    border-radius: 8px; padding: 6px;
}}
QMenu::item {{ padding: 6px 22px; border-radius: 6px; }}
QMenu::item:selected {{ background: rgba(56,140,220,80); color: #9becff; }}

QStatusBar {{ background: transparent; color: {TEXT_DIM}; }}
QStatusBar::item {{ border: 0; }}

QToolTip {{
    background: #0e1726; color: {TEXT};
    border: 1px solid {ACCENT_BLUE}; border-radius: 6px; padding: 5px 8px;
}}

/* Dialogs + message boxes (Account info, Check for updates, Login, …) */
QMessageBox, QDialog {{ background-color: {BG_BOTTOM}; }}
QMessageBox QLabel, QDialog QLabel {{ color: {TEXT}; background: transparent; }}

/* Buttons used by dialogs / message boxes (the OSD has its own scoped style) */
QPushButton {{
    color: {TEXT};
    background-color: rgba(255,255,255,20);
    border: 1px solid rgba(255,255,255,40);
    border-radius: 8px;
    padding: 7px 18px;
    min-width: 84px;
}}
QPushButton:hover {{
    background-color: rgba(80,160,255,60);
    border-color: {ACCENT};
    color: #ffffff;
}}
QPushButton:pressed {{ background-color: rgba(80,160,255,100); }}
QPushButton:default {{
    background-color: {ACCENT_BLUE};
    border: 1px solid {ACCENT};
    color: #07131f;
    font-weight: 700;
}}
QPushButton:default:hover {{ background-color: {ACCENT}; color: #07131f; }}
QPushButton:disabled {{
    color: #5d6b82;
    background-color: rgba(255,255,255,8);
    border-color: rgba(255,255,255,16);
}}

/* Text inputs + read-only text areas (login fields, release notes) */
QLineEdit {{
    background-color: rgba(11,15,23,175);
    border: 1px solid rgba(255,255,255,30);
    border-radius: 8px; padding: 6px 9px;
    color: {TEXT}; selection-background-color: {ACCENT_BLUE};
}}
QLineEdit:focus {{ border-color: {ACCENT}; }}
QTextEdit, QPlainTextEdit {{
    background-color: rgba(11,15,23,165);
    border: 1px solid rgba(255,255,255,22);
    border-radius: 8px; color: {TEXT};
    selection-background-color: {ACCENT_BLUE};
}}
QProgressBar {{
    background-color: rgba(255,255,255,14);
    border: none; border-radius: 4px; height: 8px; text-align: center;
    color: {TEXT};
}}
QProgressBar::chunk {{
    background-color: {ACCENT}; border-radius: 4px;
}}

/* Home / start page */
#HomePage {{
    background: qlineargradient(x1:0, y1:0, x2:1, y2:1,
        stop:0 {BG_TOP}, stop:1 {BG_BOTTOM});
}}
#HomeInner {{ background: transparent; }}
#HomeTitle {{ font-size: 26px; font-weight: 800; color: {TEXT}; }}
#HomeVersion {{ color: {TEXT_DIM}; font-size: 12px; }}
#HomeSection {{
    color: {TEXT_DIM}; font-size: 11px; font-weight: 700; letter-spacing: 2px;
}}
#HomeDivider {{ background: rgba(255,255,255,18); border: none; }}
#HomeContinue {{
    background: qlineargradient(x1:0, y1:0, x2:1, y2:0, stop:0 #2f8fd6, stop:1 #38e1ff);
    color: #07131f; font-weight: 700; font-size: 15px;
    border: 1px solid {ACCENT}; border-radius: 12px; padding: 14px 18px;
}}
#HomeContinue:hover {{ background: {ACCENT}; }}
QPushButton#ProfileCard {{
    background: qlineargradient(x1:0, y1:0, x2:0, y2:1,
        stop:0 rgba(38,47,64,180), stop:1 rgba(17,22,33,170));
    color: {TEXT}; border: 1px solid rgba(255,255,255,22);
    border-radius: 14px; font-size: 15px; font-weight: 600; padding: 10px;
}}
QPushButton#ProfileCard:hover {{
    border-color: {ACCENT}; background: rgba(80,160,255,45);
}}
QPushButton#ProfileCard[active="true"] {{
    border: 2px solid {ACCENT}; background: rgba(56,140,220,60); color: #9becff;
}}
QPushButton#AddCard {{
    background: transparent; color: {TEXT_DIM};
    border: 2px dashed rgba(255,255,255,30); border-radius: 14px;
    font-size: 15px; font-weight: 600;
}}
QPushButton#AddCard:hover {{ border-color: {ACCENT}; color: {TEXT}; }}

/* Player-page header strip */
#PlayerHeader {{
    background: rgba(13,19,30,170);
    border-bottom: 1px solid rgba(255,255,255,14);
}}
#PlayerHeader QPushButton {{
    background: rgba(255,255,255,16); border: 1px solid rgba(255,255,255,30);
    border-radius: 8px; padding: 5px 12px; min-width: 0;
}}
#PlayerHeader QPushButton:hover {{
    background: rgba(80,160,255,55); border-color: {ACCENT}; color: #ffffff;
}}
#HeaderProfile {{ color: {ACCENT}; font-weight: 700; }}
"""


def apply_theme(app: QApplication) -> None:
    """Apply the global font + glassmorphism stylesheet."""
    app.setFont(QFont("Segoe UI", 10))
    app.setStyleSheet(STYLESHEET)
