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
"""


def apply_theme(app: QApplication) -> None:
    """Apply the global font + glassmorphism stylesheet."""
    app.setFont(QFont("Segoe UI", 10))
    app.setStyleSheet(STYLESHEET)
