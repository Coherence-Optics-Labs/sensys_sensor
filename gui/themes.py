"""Application-wide Fusion palette helpers (System / Dark / Light)."""

from __future__ import annotations

from PyQt6.QtCore import Qt
from PyQt6.QtGui import QColor, QPalette
from PyQt6.QtWidgets import QApplication, QStyleFactory

APP_THEME_SYSTEM = "system"
APP_THEME_DARK = "dark"
APP_THEME_LIGHT = "light"


def build_dark_palette() -> QPalette:
    """Return a clean dark Fusion QPalette."""
    p = QPalette()
    bg = QColor(35, 38, 41)
    base = QColor(27, 30, 32)
    alt = QColor(45, 49, 53)
    text = QColor(235, 238, 240)
    disabled_text = QColor(127, 132, 137)
    button = QColor(49, 54, 59)
    highlight = QColor(61, 174, 233)

    p.setColor(QPalette.ColorRole.Window, bg)
    p.setColor(QPalette.ColorRole.WindowText, text)
    p.setColor(QPalette.ColorRole.Base, base)
    p.setColor(QPalette.ColorRole.AlternateBase, alt)
    p.setColor(QPalette.ColorRole.ToolTipBase, alt)
    p.setColor(QPalette.ColorRole.ToolTipText, text)
    p.setColor(QPalette.ColorRole.Text, text)
    p.setColor(QPalette.ColorRole.Button, button)
    p.setColor(QPalette.ColorRole.ButtonText, text)
    p.setColor(QPalette.ColorRole.BrightText, Qt.GlobalColor.red)
    p.setColor(QPalette.ColorRole.Link, highlight)
    p.setColor(QPalette.ColorRole.Highlight, highlight)
    p.setColor(QPalette.ColorRole.HighlightedText, QColor(20, 20, 20))
    p.setColor(QPalette.ColorRole.PlaceholderText, QColor(145, 150, 155))

    p.setColor(QPalette.ColorGroup.Disabled, QPalette.ColorRole.Text, disabled_text)
    p.setColor(QPalette.ColorGroup.Disabled, QPalette.ColorRole.ButtonText, disabled_text)
    p.setColor(QPalette.ColorGroup.Disabled, QPalette.ColorRole.WindowText, disabled_text)
    return p


def build_light_palette() -> QPalette:
    """Return an explicit light Fusion QPalette (independent of OS dark mode)."""
    p = QPalette()
    bg = QColor(242, 242, 242)
    base = QColor(255, 255, 255)
    alt = QColor(233, 236, 239)
    text = QColor(30, 30, 30)
    disabled_text = QColor(140, 140, 140)
    button = QColor(235, 235, 235)
    highlight = QColor(0, 120, 215)

    p.setColor(QPalette.ColorRole.Window, bg)
    p.setColor(QPalette.ColorRole.WindowText, text)
    p.setColor(QPalette.ColorRole.Base, base)
    p.setColor(QPalette.ColorRole.AlternateBase, alt)
    p.setColor(QPalette.ColorRole.ToolTipBase, QColor(255, 255, 235))
    p.setColor(QPalette.ColorRole.ToolTipText, text)
    p.setColor(QPalette.ColorRole.Text, text)
    p.setColor(QPalette.ColorRole.Button, button)
    p.setColor(QPalette.ColorRole.ButtonText, text)
    p.setColor(QPalette.ColorRole.BrightText, Qt.GlobalColor.red)
    p.setColor(QPalette.ColorRole.Link, highlight)
    p.setColor(QPalette.ColorRole.Highlight, highlight)
    p.setColor(QPalette.ColorRole.HighlightedText, QColor(255, 255, 255))
    p.setColor(QPalette.ColorRole.PlaceholderText, QColor(125, 125, 125))

    p.setColor(QPalette.ColorGroup.Disabled, QPalette.ColorRole.Text, disabled_text)
    p.setColor(QPalette.ColorGroup.Disabled, QPalette.ColorRole.ButtonText, disabled_text)
    p.setColor(QPalette.ColorGroup.Disabled, QPalette.ColorRole.WindowText, disabled_text)
    return p


def apply_app_theme(mode: str) -> None:
    """Apply Fusion style with System, Dark, or Light QPalette to the QApplication."""
    app = QApplication.instance()
    if app is None:
        return

    style = QStyleFactory.create("Fusion")
    if style is not None:
        app.setStyle(style)

    if mode == APP_THEME_DARK:
        app.setPalette(build_dark_palette())
    elif mode == APP_THEME_LIGHT:
        app.setPalette(build_light_palette())
    else:
        app.setPalette(app.style().standardPalette())
