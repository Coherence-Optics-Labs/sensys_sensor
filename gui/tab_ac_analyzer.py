"""AC Analyzer tab widget: real-time time-domain waveform, averaged FFT spectrum,
interactive crosshairs, unit switching, and Top-3 peak readout.
"""

from __future__ import annotations

import numpy as np
import pyqtgraph as pg
from PyQt6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QWidget,
)

from config import DEFAULT_UNIT_KEY, MAGNETIC_UNITS
from core.signal_processing import find_top_peaks
from gui.plot_helpers import PlotCrosshair


class AcAnalyzerTab(QWidget):
    """Self-contained AC time-domain and FFT visualization tab."""

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self._is_light = False
        self._unit_key = DEFAULT_UNIT_KEY
        self._unit_symbol, self._unit_scale, self._unit_decimals = MAGNETIC_UNITS[self._unit_key]

        layout = QGridLayout(self)

        # --- AC Time-Domain Plot ---
        self.plot_ac_time = pg.PlotWidget()
        self.plot_ac_time.setTitle("AC Time-Domain")
        self.plot_ac_time.setLabel("left", f"Magnetic Induction ({self._unit_symbol})")
        self.plot_ac_time.setLabel("bottom", "Relative Time (s)")
        self.plot_ac_time.showGrid(x=True, y=True, alpha=0.35)
        self.plot_ac_time.addLegend(offset=(10, 10))

        self.curve_ac_time_x = self.plot_ac_time.plot(pen=pg.mkPen("#ff5555", width=1.4), name="Bx")
        self.curve_ac_time_y = self.plot_ac_time.plot(pen=pg.mkPen("#50fa7b", width=1.4), name="By")
        self.curve_ac_time_z = self.plot_ac_time.plot(pen=pg.mkPen("#55aaff", width=1.4), name="Bz")
        self.curve_ac_time_b = self.plot_ac_time.plot(pen=pg.mkPen("#ff79c6", width=2.0), name="B (Total)")
        layout.addWidget(self.plot_ac_time, 0, 0)

        # Visibility checkboxes + time crosshair readout
        time_chk_layout = QHBoxLayout()
        self.chk_ac_time_x = QCheckBox("Bx")
        self.chk_ac_time_x.setChecked(True)
        self.chk_ac_time_y = QCheckBox("By")
        self.chk_ac_time_y.setChecked(True)
        self.chk_ac_time_z = QCheckBox("Bz")
        self.chk_ac_time_z.setChecked(True)
        self.chk_ac_time_b = QCheckBox("B (Total)")
        self.chk_ac_time_b.setChecked(False)

        self.chk_ac_time_x.stateChanged.connect(self.update_visibility)
        self.chk_ac_time_y.stateChanged.connect(self.update_visibility)
        self.chk_ac_time_z.stateChanged.connect(self.update_visibility)
        self.chk_ac_time_b.stateChanged.connect(self.update_visibility)

        self.lbl_time_cursor = QLabel("Cursor: --")
        self.lbl_time_cursor.setMinimumWidth(240)

        time_chk_layout.addWidget(self.lbl_time_cursor)
        time_chk_layout.addStretch()
        time_chk_layout.addWidget(QLabel("Show in time plot:"))
        time_chk_layout.addWidget(self.chk_ac_time_x)
        time_chk_layout.addWidget(self.chk_ac_time_y)
        time_chk_layout.addWidget(self.chk_ac_time_z)
        time_chk_layout.addWidget(self.chk_ac_time_b)
        time_chk_layout.addStretch()
        layout.addLayout(time_chk_layout, 1, 0)

        # --- FFT Spectrum Plot ---
        self.plot_ac_fft = pg.PlotWidget()
        self.plot_ac_fft.setTitle("Frequency Spectrum (FFT)")
        self.plot_ac_fft.setLabel("left", f"Amplitude ({self._unit_symbol})")
        self.plot_ac_fft.setLabel("bottom", "Frequency (Hz)")
        self.plot_ac_fft.showGrid(x=True, y=True, alpha=0.35)
        self.plot_ac_fft.setLogMode(x=False, y=True)
        self.curve_ac_fft = self.plot_ac_fft.plot(pen=pg.mkPen("#ff5555", width=1.6), name="FFT")
        layout.addWidget(self.plot_ac_fft, 2, 0)

        # FFT controls + cursor + Top-3 peaks readout
        fft_control_layout = QHBoxLayout()
        self.lbl_fft_cursor = QLabel("Cursor: --")
        self.lbl_fft_cursor.setMinimumWidth(240)

        self.ac_fft_source_combo = QComboBox()
        self.ac_fft_source_combo.addItems(["Bx", "By", "Bz", "B"])

        self.lbl_fft_peaks = QLabel("Top Peaks: --")

        fft_control_layout.addWidget(self.lbl_fft_cursor)
        fft_control_layout.addStretch()
        fft_control_layout.addWidget(QLabel("FFT Source:"))
        fft_control_layout.addWidget(self.ac_fft_source_combo)
        fft_control_layout.addSpacing(18)
        fft_control_layout.addWidget(self.lbl_fft_peaks)
        fft_control_layout.addStretch()
        layout.addLayout(fft_control_layout, 3, 0)

        layout.setRowStretch(0, 1)
        layout.setRowStretch(2, 1)

        # Interactive crosshairs
        self._time_crosshair = PlotCrosshair(
            self.plot_ac_time,
            on_moved=self._on_time_cursor_moved,
            on_left=lambda: self.lbl_time_cursor.setText("Cursor: --"),
            y_log_mode=False,
        )
        self._fft_crosshair = PlotCrosshair(
            self.plot_ac_fft,
            on_moved=self._on_fft_cursor_moved,
            on_left=lambda: self.lbl_fft_cursor.setText("Cursor: --"),
            y_log_mode=True,
        )

        self.update_visibility()

    def _on_time_cursor_moved(self, x_sec: float, y_val: float) -> None:
        self.lbl_time_cursor.setText(
            f"Cursor: t = {x_sec:+.3f} s, B = {y_val:+.{self._unit_decimals}f} {self._unit_symbol}"
        )

    def _on_fft_cursor_moved(self, freq_hz: float, amp_val: float) -> None:
        self.lbl_fft_cursor.setText(
            f"Cursor: f = {freq_hz:.2f} Hz, A = {amp_val:.{self._unit_decimals}f} {self._unit_symbol}"
        )

    def set_unit(self, unit_key: str) -> None:
        if unit_key not in MAGNETIC_UNITS:
            unit_key = DEFAULT_UNIT_KEY
        self._unit_key = unit_key
        self._unit_symbol, self._unit_scale, self._unit_decimals = MAGNETIC_UNITS[unit_key]
        self.plot_ac_time.setLabel("left", f"Magnetic Induction ({self._unit_symbol})")
        self.plot_ac_fft.setLabel("left", f"Amplitude ({self._unit_symbol})")

    def set_theme(self, is_light: bool) -> None:
        """Apply light or dark graph palette with readable curve colors."""
        self._is_light = is_light
        if is_light:
            bg = "w"
            fg = "#222222"
            c_x, c_y, c_z, c_b = "#cc0000", "#008800", "#0044cc", "#aa00aa"
        else:
            bg = "#121212"
            fg = "#e0e0e0"
            c_x, c_y, c_z, c_b = "#ff5555", "#50fa7b", "#55aaff", "#ff79c6"

        for plot in (self.plot_ac_time, self.plot_ac_fft):
            plot.setBackground(bg)
            plot.setTitle(plot.getPlotItem().titleLabel.text, color=fg)
            for axis_name in ("left", "bottom"):
                axis = plot.getAxis(axis_name)
                axis.setPen(fg)
                axis.setTextPen(fg)

        self.curve_ac_time_x.setPen(pg.mkPen(c_x, width=1.4))
        self.curve_ac_time_y.setPen(pg.mkPen(c_y, width=1.4))
        self.curve_ac_time_z.setPen(pg.mkPen(c_z, width=1.4))
        self.curve_ac_time_b.setPen(pg.mkPen(c_b, width=2.0))
        self._time_crosshair.set_theme(is_light)
        self._fft_crosshair.set_theme(is_light)
        self._update_fft_pen(is_light)

    def _update_fft_pen(self, is_light: bool) -> None:
        source = self.ac_fft_source_combo.currentText()
        palette = (
            {"Bx": "#cc0000", "By": "#008800", "Bz": "#0044cc", "B": "#aa00aa"}
            if is_light
            else {"Bx": "#ff5555", "By": "#50fa7b", "Bz": "#55aaff", "B": "#ff79c6"}
        )
        self.curve_ac_fft.setPen(pg.mkPen(palette.get(source, "#ff5555"), width=1.6))

    def update_visibility(self) -> None:
        self.curve_ac_time_x.setVisible(self.chk_ac_time_x.isChecked())
        self.curve_ac_time_y.setVisible(self.chk_ac_time_y.isChecked())
        self.curve_ac_time_z.setVisible(self.chk_ac_time_z.isChecked())
        self.curve_ac_time_b.setVisible(self.chk_ac_time_b.isChecked())

    def update_time_plot(
        self,
        t: np.ndarray,
        bx: np.ndarray,
        by: np.ndarray,
        bz: np.ndarray,
        btot: np.ndarray,
        window_sec: float,
        sample_rate_hz: float,
    ) -> None:
        fg = "#222222" if self._is_light else "#e0e0e0"
        self.plot_ac_time.setTitle(
            f"AC Time-Domain (last {window_sec:.1f} s @ {sample_rate_hz:.0f} Hz)",
            color=fg,
        )
        if len(t) < 2:
            return

        t_rel = t - t[-1]
        scale = self._unit_scale

        if self.curve_ac_time_x.isVisible():
            self.curve_ac_time_x.setData(t_rel, bx * scale)
        if self.curve_ac_time_y.isVisible():
            self.curve_ac_time_y.setData(t_rel, by * scale)
        if self.curve_ac_time_z.isVisible():
            self.curve_ac_time_z.setData(t_rel, bz * scale)
        if self.curve_ac_time_b.isVisible():
            self.curve_ac_time_b.setData(t_rel, btot * scale)

        self.plot_ac_time.setXRange(-window_sec, 0.0, padding=0.01)
        self.plot_ac_time.enableAutoRange(axis="y")

    def show_fft_buffering(self, source: str, have: int, need: int) -> None:
        fg = "#222222" if self._is_light else "#e0e0e0"
        self.plot_ac_fft.setTitle(
            f"Frequency Spectrum ({source}) — Filling buffer: {have} / {need} samples...",
            color=fg,
        )
        self.lbl_fft_peaks.setText("Top Peaks: buffering...")

    def update_fft_plot(
        self,
        freqs: np.ndarray,
        amplitudes_gauss: np.ndarray,
        source: str,
        window_size: int,
        sample_rate_hz: float,
        x_range: tuple[float, float],
        is_light: bool,
    ) -> None:
        df = sample_rate_hz / float(window_size)
        fg = "#222222" if is_light else "#e0e0e0"
        self.plot_ac_fft.setTitle(
            f"Frequency Spectrum ({source}, N={window_size}, Δf={df:.2f} Hz, Averaged)",
            color=fg,
        )
        self._update_fft_pen(is_light)

        amps_scaled = amplitudes_gauss * self._unit_scale
        self.curve_ac_fft.setData(freqs, amps_scaled)
        self.plot_ac_fft.setXRange(x_range[0], x_range[1], padding=0.02)
        self.plot_ac_fft.enableAutoRange(axis="y")

        # Show Top 3 peaks within current frequency view
        mask = (freqs >= x_range[0]) & (freqs <= x_range[1])
        peaks = find_top_peaks(freqs[mask], amps_scaled[mask], top_k=3)
        if peaks:
            peak_str = " | ".join(
                f"{f:.1f} Hz ({a:.{self._unit_decimals}f} {self._unit_symbol})"
                for f, a in peaks
            )
            self.lbl_fft_peaks.setText(f"Top Peaks: {peak_str}")
        else:
            self.lbl_fft_peaks.setText("Top Peaks: --")

    def set_fft_x_range(self, f_min: float, f_max: float) -> None:
        self.plot_ac_fft.setXRange(f_min, f_max, padding=0.02)

    def clear(self) -> None:
        self.curve_ac_time_x.clear()
        self.curve_ac_time_y.clear()
        self.curve_ac_time_z.clear()
        self.curve_ac_time_b.clear()
        self.curve_ac_fft.clear()
        self.lbl_fft_peaks.setText("Top Peaks: --")
