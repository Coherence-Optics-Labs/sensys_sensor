"""DC Monitor tab widget: large digital readouts with overrange alerts,
unit switching, interactive crosshair, and slow trend plot.
"""

from __future__ import annotations

import numpy as np
import pyqtgraph as pg
from PyQt6.QtCore import QSize, Qt
from PyQt6.QtGui import QFont
from PyQt6.QtWidgets import (
    QCheckBox,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from config import (
    DC_DEFAULT_TIME_WINDOW_SEC,
    DC_MAX_TIME_WINDOW_SEC,
    DC_MIN_TIME_WINDOW_SEC,
    DEFAULT_UNIT_KEY,
    MAGNETIC_UNITS,
    SENSOR_FULL_SCALE_GAUSS,
)
from gui.plot_helpers import PlotCrosshair


class DcMonitorTab(QWidget):
    """Self-contained DC readout and slow time-series monitoring tab."""

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self._is_light = False
        self._unit_key = DEFAULT_UNIT_KEY
        self._unit_symbol, self._unit_scale, self._unit_decimals = MAGNETIC_UNITS[self._unit_key]
        self._last_gauss: tuple[float, float, float, float] | None = None

        layout = QVBoxLayout(self)

        # --- Large Digital Readouts ---
        value_layout = QGridLayout()
        font = QFont("Consolas", 24, QFont.Weight.Bold)

        self.lbl_hdr_bx = QLabel(f"Bx ({self._unit_symbol})")
        self.lbl_hdr_by = QLabel(f"By ({self._unit_symbol})")
        self.lbl_hdr_bz = QLabel(f"Bz ({self._unit_symbol})")
        self.lbl_hdr_b = QLabel(f"|B| Total ({self._unit_symbol})")

        self.label_dc_bx_val = QLabel("---")
        self.label_dc_by_val = QLabel("---")
        self.label_dc_bz_val = QLabel("---")
        self.label_dc_b_val = QLabel("---")

        for lbl in (
            self.label_dc_bx_val,
            self.label_dc_by_val,
            self.label_dc_bz_val,
            self.label_dc_b_val,
        ):
            lbl.setFont(font)
            lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)

        value_layout.addWidget(self.lbl_hdr_bx, 0, 0, alignment=Qt.AlignmentFlag.AlignCenter)
        value_layout.addWidget(self.lbl_hdr_by, 0, 1, alignment=Qt.AlignmentFlag.AlignCenter)
        value_layout.addWidget(self.lbl_hdr_bz, 0, 2, alignment=Qt.AlignmentFlag.AlignCenter)
        value_layout.addWidget(self.lbl_hdr_b, 0, 3, alignment=Qt.AlignmentFlag.AlignCenter)

        value_layout.addWidget(self.label_dc_bx_val, 1, 0)
        value_layout.addWidget(self.label_dc_by_val, 1, 1)
        value_layout.addWidget(self.label_dc_bz_val, 1, 2)
        value_layout.addWidget(self.label_dc_b_val, 1, 3)

        layout.addLayout(value_layout)

        # --- Slow Trend Plot ---
        self.plot_dc_time = pg.PlotWidget()
        self.plot_dc_time.setTitle(f"DC Time-Domain (last {DC_DEFAULT_TIME_WINDOW_SEC} s)")
        self.plot_dc_time.setLabel("left", f"Magnetic Induction ({self._unit_symbol})")
        self.plot_dc_time.setLabel("bottom", "Relative Time (s)")
        self.plot_dc_time.showGrid(x=True, y=True, alpha=0.35)
        self.plot_dc_time.addLegend(offset=(10, 10))
        self.plot_dc_time.setMinimumSize(QSize(0, 220))
        self.plot_dc_time.setMouseEnabled(x=False, y=True)

        self.curve_dc_time_x = self.plot_dc_time.plot(pen=pg.mkPen("#ff5555", width=1.6), name="Bx")
        self.curve_dc_time_y = self.plot_dc_time.plot(pen=pg.mkPen("#50fa7b", width=1.6), name="By")
        self.curve_dc_time_z = self.plot_dc_time.plot(pen=pg.mkPen("#55aaff", width=1.6), name="Bz")
        self.curve_dc_time_b = self.plot_dc_time.plot(pen=pg.mkPen("#ff79c6", width=2.2), name="B (Total)")

        layout.addWidget(self.plot_dc_time)

        # --- Controls + Crosshair Readout ---
        dc_control_layout = QHBoxLayout()

        self.lbl_dc_cursor = QLabel("Cursor: --")
        self.lbl_dc_cursor.setMinimumWidth(240)

        self.chk_dc_x = QCheckBox("Bx")
        self.chk_dc_x.setChecked(True)
        self.chk_dc_y = QCheckBox("By")
        self.chk_dc_y.setChecked(True)
        self.chk_dc_z = QCheckBox("Bz")
        self.chk_dc_z.setChecked(True)
        self.chk_dc_b = QCheckBox("B (Total)")
        self.chk_dc_b.setChecked(True)

        self.chk_dc_x.stateChanged.connect(self.update_visibility)
        self.chk_dc_y.stateChanged.connect(self.update_visibility)
        self.chk_dc_z.stateChanged.connect(self.update_visibility)
        self.chk_dc_b.stateChanged.connect(self.update_visibility)

        dc_control_layout.addWidget(self.lbl_dc_cursor)
        dc_control_layout.addStretch()
        dc_control_layout.addWidget(QLabel("Show in DC plot:"))
        dc_control_layout.addWidget(self.chk_dc_x)
        dc_control_layout.addWidget(self.chk_dc_y)
        dc_control_layout.addWidget(self.chk_dc_z)
        dc_control_layout.addWidget(self.chk_dc_b)
        dc_control_layout.addSpacing(20)

        dc_control_layout.addWidget(QLabel("Time Window:"))
        self.dc_time_window_spinbox = QSpinBox()
        self.dc_time_window_spinbox.setMinimum(DC_MIN_TIME_WINDOW_SEC)
        self.dc_time_window_spinbox.setMaximum(DC_MAX_TIME_WINDOW_SEC)
        self.dc_time_window_spinbox.setValue(DC_DEFAULT_TIME_WINDOW_SEC)
        self.dc_time_window_spinbox.setSuffix(" s")
        dc_control_layout.addWidget(self.dc_time_window_spinbox)
        dc_control_layout.addStretch()

        layout.addLayout(dc_control_layout)

        self._dc_crosshair = PlotCrosshair(
            self.plot_dc_time,
            on_moved=self._on_dc_cursor_moved,
            on_left=lambda: self.lbl_dc_cursor.setText("Cursor: --"),
            y_log_mode=False,
        )

        self._apply_label_colors(overrange_axes=(False, False, False))
        self.update_visibility()

    def _on_dc_cursor_moved(self, x_sec: float, y_val: float) -> None:
        self.lbl_dc_cursor.setText(
            f"Cursor: t = {x_sec:+.1f} s, B = {y_val:+.{self._unit_decimals}f} {self._unit_symbol}"
        )

    def set_unit(self, unit_key: str) -> None:
        if unit_key not in MAGNETIC_UNITS:
            unit_key = DEFAULT_UNIT_KEY
        self._unit_key = unit_key
        self._unit_symbol, self._unit_scale, self._unit_decimals = MAGNETIC_UNITS[unit_key]

        self.lbl_hdr_bx.setText(f"Bx ({self._unit_symbol})")
        self.lbl_hdr_by.setText(f"By ({self._unit_symbol})")
        self.lbl_hdr_bz.setText(f"Bz ({self._unit_symbol})")
        self.lbl_hdr_b.setText(f"|B| Total ({self._unit_symbol})")
        self.plot_dc_time.setLabel("left", f"Magnetic Induction ({self._unit_symbol})")

        if self._last_gauss is not None:
            self.update_values(*self._last_gauss)

    def _apply_label_colors(self, overrange_axes: tuple[bool, bool, bool]) -> None:
        if self._is_light:
            colors = ("#cc0000", "#008800", "#0044cc", "#aa00aa")
        else:
            colors = ("#ff5555", "#50fa7b", "#55aaff", "#ff79c6")

        warn_style = "color: #ffffff; background-color: #d9534f; border-radius: 4px; padding: 2px 6px;"

        labels = (self.label_dc_bx_val, self.label_dc_by_val, self.label_dc_bz_val)
        for lbl, color, is_over in zip(labels, colors[:3], overrange_axes):
            lbl.setStyleSheet(warn_style if is_over else f"color: {color};")

        any_over = any(overrange_axes)
        self.label_dc_b_val.setStyleSheet(
            warn_style if any_over else f"color: {colors[3]};"
        )

    def set_theme(self, is_light: bool) -> None:
        self._is_light = is_light
        if is_light:
            bg = "w"
            fg = "#222222"
            c_x, c_y, c_z, c_b = "#cc0000", "#008800", "#0044cc", "#aa00aa"
        else:
            bg = "#121212"
            fg = "#e0e0e0"
            c_x, c_y, c_z, c_b = "#ff5555", "#50fa7b", "#55aaff", "#ff79c6"

        self.plot_dc_time.setBackground(bg)
        self.plot_dc_time.setTitle(self.plot_dc_time.getPlotItem().titleLabel.text, color=fg)
        for axis_name in ("left", "bottom"):
            axis = self.plot_dc_time.getAxis(axis_name)
            axis.setPen(fg)
            axis.setTextPen(fg)

        self.curve_dc_time_x.setPen(pg.mkPen(c_x, width=1.6))
        self.curve_dc_time_y.setPen(pg.mkPen(c_y, width=1.6))
        self.curve_dc_time_z.setPen(pg.mkPen(c_z, width=1.6))
        self.curve_dc_time_b.setPen(pg.mkPen(c_b, width=2.2))
        self._dc_crosshair.set_theme(is_light)
        self._apply_label_colors((False, False, False))

    def update_visibility(self) -> None:
        self.curve_dc_time_x.setVisible(self.chk_dc_x.isChecked())
        self.curve_dc_time_y.setVisible(self.chk_dc_y.isChecked())
        self.curve_dc_time_z.setVisible(self.chk_dc_z.isChecked())
        self.curve_dc_time_b.setVisible(self.chk_dc_b.isChecked())

    def update_values(self, bx_g: float, by_g: float, bz_g: float, btot_g: float) -> None:
        self._last_gauss = (bx_g, by_g, bz_g, btot_g)
        s = self._unit_scale
        d = self._unit_decimals

        self.label_dc_bx_val.setText(f"{bx_g * s:+.{d}f}")
        self.label_dc_by_val.setText(f"{by_g * s:+.{d}f}")
        self.label_dc_bz_val.setText(f"{bz_g * s:+.{d}f}")
        self.label_dc_b_val.setText(f"{btot_g * s:+.{d}f}")

        over = (
            abs(bx_g) > SENSOR_FULL_SCALE_GAUSS,
            abs(by_g) > SENSOR_FULL_SCALE_GAUSS,
            abs(bz_g) > SENSOR_FULL_SCALE_GAUSS,
        )
        self._apply_label_colors(over)

    def update_plot(
        self,
        t: np.ndarray,
        bx: np.ndarray,
        by: np.ndarray,
        bz: np.ndarray,
        btot: np.ndarray,
        window_sec: int,
        dc_rate_hz: float,
    ) -> None:
        fg = "#222222" if self._is_light else "#e0e0e0"
        self.plot_dc_time.setTitle(
            f"DC Time-Domain (last {window_sec} s @ {dc_rate_hz:.1f} Hz)",
            color=fg,
        )
        if len(t) < 2:
            return

        t_rel = t - t[-1]
        cutoff = -float(window_sec)
        start_idx = int(np.searchsorted(t_rel, cutoff))

        t_slice = t_rel[start_idx:]
        scale = self._unit_scale

        if self.curve_dc_time_x.isVisible():
            self.curve_dc_time_x.setData(t_slice, bx[start_idx:] * scale)
        if self.curve_dc_time_y.isVisible():
            self.curve_dc_time_y.setData(t_slice, by[start_idx:] * scale)
        if self.curve_dc_time_z.isVisible():
            self.curve_dc_time_z.setData(t_slice, bz[start_idx:] * scale)
        if self.curve_dc_time_b.isVisible():
            self.curve_dc_time_b.setData(t_slice, btot[start_idx:] * scale)

        self.plot_dc_time.setXRange(-float(window_sec), 0.0, padding=0.01)
        self.plot_dc_time.enableAutoRange(axis="y")

    def reset_display(self) -> None:
        self._last_gauss = None
        self.label_dc_bx_val.setText("---")
        self.label_dc_by_val.setText("---")
        self.label_dc_bz_val.setText("---")
        self.label_dc_b_val.setText("---")
        self._apply_label_colors((False, False, False))

    def clear_plot(self) -> None:
        self.curve_dc_time_x.clear()
        self.curve_dc_time_y.clear()
        self.curve_dc_time_z.clear()
        self.curve_dc_time_b.clear()
