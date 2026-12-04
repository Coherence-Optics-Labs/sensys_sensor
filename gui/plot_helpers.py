"""Reusable interactive crosshair cursor helper for pyqtgraph PlotWidgets."""

from __future__ import annotations

from typing import Callable

import pyqtgraph as pg
from PyQt6.QtCore import Qt


class PlotCrosshair:
    """Attaches vertical/horizontal dashed crosshairs and mouse coordinate readout to a PlotWidget."""

    def __init__(
        self,
        plot_widget: pg.PlotWidget,
        on_moved: Callable[[float, float], None],
        on_left: Callable[[], None] | None = None,
        y_log_mode: bool = False,
    ) -> None:
        self.plot_widget = plot_widget
        self.on_moved = on_moved
        self.on_left = on_left
        self.y_log_mode = y_log_mode

        pen = pg.mkPen("#aaaaaa", width=1, style=Qt.PenStyle.DashLine)
        self.v_line = pg.InfiniteLine(angle=90, movable=False, pen=pen)
        self.h_line = pg.InfiniteLine(angle=0, movable=False, pen=pen)
        self.v_line.setVisible(False)
        self.h_line.setVisible(False)

        self.plot_widget.addItem(self.v_line, ignoreBounds=True)
        self.plot_widget.addItem(self.h_line, ignoreBounds=True)

        self._proxy = pg.SignalProxy(
            self.plot_widget.scene().sigMouseMoved,
            rateLimit=60,
            slot=self._handle_mouse_moved,
        )

    def set_theme(self, is_light: bool) -> None:
        color = "#555555" if is_light else "#aaaaaa"
        pen = pg.mkPen(color, width=1, style=Qt.PenStyle.DashLine)
        self.v_line.setPen(pen)
        self.h_line.setPen(pen)

    def _handle_mouse_moved(self, evt) -> None:
        pos = evt[0]
        if not self.plot_widget.sceneBoundingRect().contains(pos):
            self.v_line.setVisible(False)
            self.h_line.setVisible(False)
            if self.on_left is not None:
                self.on_left()
            return

        vb = self.plot_widget.getViewBox()
        mouse_point = vb.mapSceneToView(pos)
        x_val = float(mouse_point.x())
        y_raw = float(mouse_point.y())

        self.v_line.setPos(x_val)
        self.h_line.setPos(y_raw)
        self.v_line.setVisible(True)
        self.h_line.setVisible(True)

        y_display = (10.0 ** y_raw) if self.y_log_mode else y_raw
        self.on_moved(x_val, y_display)
