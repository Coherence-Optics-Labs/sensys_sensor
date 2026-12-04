"""Fast offline log loader and interactive PyQt6/pyqtgraph viewer for SENSYS data.

Provides:
- Vectorized binary AC loader (`_part_NNN.bin`, `<Qdddd` via `np.fromfile`)
- Segmented CSV DC loader (`_part_NNN.csv`)
- Companion metadata reader (`_meta.json`, including `notes`, `sample_rate_hz`, `segments`)
- `LogViewerWidget(QWidget)`: embeddable tab widget with Real Time (Clock) vs Elapsed (s)
  X-axis, interactive crosshairs, unit switching (Gauss / µT / nT), Welch ASD / FFT Amplitude,
  and Top-3 spectral peak readout.
- `LogViewerWindow(QMainWindow)`: standalone wrapper runnable via `python tools/data_processor.py`.
"""

from __future__ import annotations

import csv
import json
import os
import re
import sys
from datetime import datetime
from typing import Any

import numpy as np
import pyqtgraph as pg
from PyQt6.QtGui import QFont
from PyQt6.QtWidgets import (
    QApplication,
    QCheckBox,
    QComboBox,
    QFileDialog,
    QHBoxLayout,
    QLabel,
    QMainWindow,
    QPushButton,
    QStyleFactory,
    QVBoxLayout,
    QWidget,
)

# Allow running directly as `python tools/data_processor.py`
_PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _PROJECT_ROOT not in sys.path:
    sys.path.insert(0, _PROJECT_ROOT)

from config import DEFAULT_DATA_DIR, DEFAULT_UNIT_KEY, MAGNETIC_UNITS
from core.signal_processing import (
    compute_fft_amplitude,
    compute_welch_asd,
    find_top_peaks,
)
from gui.plot_helpers import PlotCrosshair

BINARY_DTYPE = np.dtype(
    [
        ("timestamp_us", "<u8"),
        ("Bx", "<f8"),
        ("By", "<f8"),
        ("Bz", "<f8"),
        ("B_total", "<f8"),
    ]
)

_MIN_VALID_UNIX_SEC = 946_684_800.0  # 2000-01-01 UTC


def find_all_file_segments(filepath: str) -> tuple[list[str], str | None]:
    """Resolve all segment files and optional companion `_meta.json` from any selected file."""
    filepath = os.path.abspath(filepath)
    directory = os.path.dirname(filepath)
    filename = os.path.basename(filepath)

    if filename.lower().endswith("_meta.json"):
        meta = load_log_metadata(filepath)
        if meta and meta.get("segments"):
            files = [
                os.path.join(directory, seg)
                for seg in meta["segments"]
                if os.path.exists(os.path.join(directory, seg))
            ]
            if files:
                return files, filepath
        base_prefix = filepath[:-len("_meta.json")]
        for ext in (".bin", ".csv"):
            found = _scan_parts(base_prefix, ext)
            if found:
                return found, filepath
        return [], filepath

    match = re.match(r"^(.*?)_part_(\d+)(\.[^.]+)$", filepath)
    if match:
        base_prefix = match.group(1)
        ext = match.group(3)
        meta_path = f"{base_prefix}_meta.json"
        meta_file = meta_path if os.path.exists(meta_path) else None

        if meta_file:
            meta = load_log_metadata(meta_file)
            if meta and meta.get("segments"):
                files = [
                    os.path.join(directory, seg)
                    for seg in meta["segments"]
                    if os.path.exists(os.path.join(directory, seg))
                ]
                if files:
                    return files, meta_file

        return _scan_parts(base_prefix, ext), meta_file

    base_prefix = os.path.splitext(filepath)[0]
    meta_path = f"{base_prefix}_meta.json"
    return [filepath], (meta_path if os.path.exists(meta_path) else None)


def _scan_parts(base_prefix: str, ext: str) -> list[str]:
    directory = os.path.dirname(base_prefix) or "."
    prefix_name = os.path.basename(base_prefix)
    pattern = re.compile(rf"^{re.escape(prefix_name)}_part_(\d+){re.escape(ext)}$")

    matched: list[tuple[int, str]] = []
    if os.path.isdir(directory):
        for entry in os.listdir(directory):
            m = pattern.match(entry)
            if m:
                matched.append((int(m.group(1)), os.path.join(directory, entry)))

    matched.sort(key=lambda item: item[0])
    return [path for _, path in matched]


def load_log_metadata(meta_filepath: str | None) -> dict[str, Any] | None:
    if not meta_filepath or not os.path.exists(meta_filepath):
        return None
    try:
        with open(meta_filepath, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return None


def _estimate_sample_rate(time_sec: np.ndarray, default_rate: float) -> float:
    if len(time_sec) < 2:
        return default_rate
    diffs = np.diff(time_sec)
    positive = diffs[diffs > 0]
    if len(positive) == 0:
        return default_rate
    median_dt = float(np.median(positive))
    if median_dt <= 0:
        return default_rate
    return 1.0 / median_dt


def load_binary_data(
    filepaths: list[str],
    metadata: dict[str, Any] | None = None,
) -> dict[str, Any] | None:
    """Load one or more `<Qdddd` AC binary segments rapidly using vectorized `np.fromfile`."""
    chunks: list[np.ndarray] = []

    for path in filepaths:
        if not os.path.exists(path):
            continue
        file_size = os.path.getsize(path)
        valid_records = file_size // BINARY_DTYPE.itemsize
        if valid_records <= 0:
            continue
        arr = np.fromfile(path, dtype=BINARY_DTYPE, count=valid_records)
        if len(arr) > 0:
            chunks.append(arr)

    if not chunks:
        return None

    combined = np.concatenate(chunks) if len(chunks) > 1 else chunks[0]
    ts_sec = combined["timestamp_us"].astype(np.float64) / 1_000_000.0
    rel_time = ts_sec - ts_sec[0]

    estimated_fs = _estimate_sample_rate(rel_time, default_rate=250.0)
    sample_rate = float(metadata.get("sample_rate_hz", estimated_fs)) if metadata else estimated_fs

    has_wall_clock = bool(ts_sec[0] > _MIN_VALID_UNIX_SEC)
    start_unix = float(ts_sec[0]) if has_wall_clock else None
    if metadata and metadata.get("start_time_unix"):
        start_unix = float(metadata["start_time_unix"])
        if not has_wall_clock:
            ts_sec = start_unix + rel_time
            has_wall_clock = True

    return {
        "mode": "ac",
        "time_rel": rel_time,
        "time_unix": ts_sec if has_wall_clock else None,
        "Bx": combined["Bx"].astype(np.float64, copy=False),
        "By": combined["By"].astype(np.float64, copy=False),
        "Bz": combined["Bz"].astype(np.float64, copy=False),
        "B_total": combined["B_total"].astype(np.float64, copy=False),
        "sample_rate": sample_rate,
        "estimated_rate": estimated_fs,
        "start_time_unix": start_unix,
        "metadata": metadata or {},
        "files": filepaths,
    }


def load_csv_data(
    filepaths: list[str],
    metadata: dict[str, Any] | None = None,
) -> dict[str, Any] | None:
    """Load one or more CSV DC log segments."""
    rows: list[tuple[float, float, float, float, float]] = []

    for path in filepaths:
        if not os.path.exists(path):
            continue
        with open(path, "r", encoding="utf-8", newline="") as f:
            reader = csv.reader(f)
            next(reader, None)
            for row in reader:
                if len(row) < 5:
                    continue
                try:
                    rows.append(
                        (
                            float(row[0]),
                            float(row[1]),
                            float(row[2]),
                            float(row[3]),
                            float(row[4]),
                        )
                    )
                except ValueError:
                    continue

    if not rows:
        return None

    arr = np.asarray(rows, dtype=np.float64)
    ts_sec = arr[:, 0]
    rel_time = ts_sec - ts_sec[0]

    estimated_fs = _estimate_sample_rate(rel_time, default_rate=10.0)
    sample_rate = float(metadata.get("sample_rate_hz", estimated_fs)) if metadata else estimated_fs

    has_wall_clock = bool(ts_sec[0] > _MIN_VALID_UNIX_SEC)
    start_unix = float(ts_sec[0]) if has_wall_clock else None
    if metadata and metadata.get("start_time_unix"):
        start_unix = float(metadata["start_time_unix"])
        if not has_wall_clock:
            ts_sec = start_unix + rel_time
            has_wall_clock = True

    return {
        "mode": "dc",
        "time_rel": rel_time,
        "time_unix": ts_sec if has_wall_clock else None,
        "Bx": arr[:, 1],
        "By": arr[:, 2],
        "Bz": arr[:, 3],
        "B_total": arr[:, 4],
        "sample_rate": sample_rate,
        "estimated_rate": estimated_fs,
        "start_time_unix": start_unix,
        "metadata": metadata or {},
        "files": filepaths,
    }


def load_log_file(filepath: str) -> dict[str, Any] | None:
    """Auto-detect log format, gather all segments and metadata, and load data."""
    files, meta_path = find_all_file_segments(filepath)
    if not files:
        return None
    metadata = load_log_metadata(meta_path)
    ext = os.path.splitext(files[0])[1].lower()
    if ext == ".bin":
        return load_binary_data(files, metadata)
    if ext == ".csv":
        return load_csv_data(files, metadata)
    return None


class LogViewerWidget(QWidget):
    """Embeddable offline log viewer widget (used both as a MainWindow tab and standalone)."""

    def __init__(self, initial_filepath: str | None = None, parent=None) -> None:
        super().__init__(parent)
        self._data: dict[str, Any] | None = None
        self._last_recorded_path: str | None = None
        self._is_light = False
        self._unit_key = DEFAULT_UNIT_KEY
        self._unit_symbol, self._unit_scale, self._unit_decimals = MAGNETIC_UNITS[self._unit_key]
        self._using_real_time_axis = False

        layout = QVBoxLayout(self)

        # --- Top Toolbar ---
        top_bar = QHBoxLayout()
        self.btn_open = QPushButton("Open Log (.bin / .csv / _meta.json)...")
        self.btn_open.clicked.connect(self.open_file_dialog)
        top_bar.addWidget(self.btn_open)

        self.btn_load_last = QPushButton("Load Last Recording")
        self.btn_load_last.setEnabled(False)
        self.btn_load_last.clicked.connect(self._load_last_recording)
        top_bar.addWidget(self.btn_load_last)

        top_bar.addSpacing(10)
        top_bar.addWidget(QLabel("Time Axis:"))
        self.combo_time_axis = QComboBox()
        self.combo_time_axis.addItems(["Real Time (Clock)", "Elapsed (s)"])
        self.combo_time_axis.currentIndexChanged.connect(self._on_time_axis_mode_changed)
        top_bar.addWidget(self.combo_time_axis)

        top_bar.addSpacing(10)
        top_bar.addWidget(QLabel("Spectrum:"))
        self.combo_spec_mode = QComboBox()
        self.combo_spec_mode.addItems(["Welch ASD", "FFT Amplitude"])
        self.combo_spec_mode.currentIndexChanged.connect(self._update_spectrum_plot)
        top_bar.addWidget(self.combo_spec_mode)

        top_bar.addSpacing(10)
        top_bar.addWidget(QLabel("Channel:"))
        self.combo_spec_ch = QComboBox()
        self.combo_spec_ch.addItems(["All (Bx, By, Bz)", "Bx", "By", "Bz", "B_total"])
        self.combo_spec_ch.currentIndexChanged.connect(self._update_spectrum_plot)
        top_bar.addWidget(self.combo_spec_ch)
        top_bar.addStretch()
        layout.addLayout(top_bar)

        # --- Info & Notes Banner (inherits active QPalette cleanly with no stylesheet override) ---
        self.info_label = QLabel("No log loaded. Click 'Open Log...' to inspect a recording.")
        info_font = QFont(self.info_label.font())
        info_font.setBold(True)
        self.info_label.setFont(info_font)
        self.info_label.setWordWrap(True)
        self.info_label.setContentsMargins(4, 2, 4, 2)
        layout.addWidget(self.info_label)

        self.notes_label = QLabel("")
        notes_font = QFont(self.notes_label.font())
        notes_font.setItalic(True)
        self.notes_label.setFont(notes_font)
        self.notes_label.setWordWrap(True)
        self.notes_label.setContentsMargins(4, 0, 4, 4)
        self.notes_label.setVisible(False)
        layout.addWidget(self.notes_label)

        # --- Time-Domain Plot ---
        self.plot_time = pg.PlotWidget(
            axisItems={"bottom": pg.DateAxisItem(orientation="bottom")}
        )
        self._using_real_time_axis = True
        self.plot_time.setTitle("Time Domain")
        self.plot_time.setLabel("left", f"Magnetic Induction ({self._unit_symbol})")
        self.plot_time.setLabel("bottom", "Local Time")
        self.plot_time.showGrid(x=True, y=True, alpha=0.35)
        self.plot_time.addLegend(offset=(10, 10))
        self.curve_tx = self.plot_time.plot(pen=pg.mkPen("#ff5555", width=1.2), name="Bx")
        self.curve_ty = self.plot_time.plot(pen=pg.mkPen("#50fa7b", width=1.2), name="By")
        self.curve_tz = self.plot_time.plot(pen=pg.mkPen("#55aaff", width=1.2), name="Bz")
        self.curve_tb = self.plot_time.plot(pen=pg.mkPen("#ff79c6", width=1.6), name="B_total")
        layout.addWidget(self.plot_time, stretch=1)

        chk_bar = QHBoxLayout()
        self.lbl_time_cursor = QLabel("Cursor: --")
        self.lbl_time_cursor.setMinimumWidth(290)

        self.chk_x = QCheckBox("Bx")
        self.chk_x.setChecked(True)
        self.chk_y = QCheckBox("By")
        self.chk_y.setChecked(True)
        self.chk_z = QCheckBox("Bz")
        self.chk_z.setChecked(True)
        self.chk_b = QCheckBox("B_total")
        self.chk_b.setChecked(False)
        for chk in (self.chk_x, self.chk_y, self.chk_z, self.chk_b):
            chk.stateChanged.connect(self._update_time_visibility)

        chk_bar.addWidget(self.lbl_time_cursor)
        chk_bar.addStretch()
        chk_bar.addWidget(QLabel("Visible channels:"))
        chk_bar.addWidget(self.chk_x)
        chk_bar.addWidget(self.chk_y)
        chk_bar.addWidget(self.chk_z)
        chk_bar.addWidget(self.chk_b)
        chk_bar.addStretch()
        layout.addLayout(chk_bar)

        # --- Spectrum Plot ---
        self.plot_spec = pg.PlotWidget()
        self.plot_spec.setTitle("Frequency Spectrum")
        self.plot_spec.setLabel("bottom", "Frequency (Hz)")
        self.plot_spec.setLogMode(x=False, y=True)
        self.plot_spec.showGrid(x=True, y=True, alpha=0.35)
        self.plot_spec.addLegend(offset=(10, 10))
        self.curve_sx = self.plot_spec.plot(pen=pg.mkPen("#ff5555", width=1.3), name="Bx")
        self.curve_sy = self.plot_spec.plot(pen=pg.mkPen("#50fa7b", width=1.3), name="By")
        self.curve_sz = self.plot_spec.plot(pen=pg.mkPen("#55aaff", width=1.3), name="Bz")
        self.curve_sb = self.plot_spec.plot(pen=pg.mkPen("#ff79c6", width=1.6), name="B_total")
        layout.addWidget(self.plot_spec, stretch=1)

        spec_footer = QHBoxLayout()
        self.lbl_spec_cursor = QLabel("Cursor: --")
        self.lbl_spec_cursor.setMinimumWidth(290)
        self.lbl_spec_peaks = QLabel("Top Peaks: --")
        spec_footer.addWidget(self.lbl_spec_cursor)
        spec_footer.addStretch()
        spec_footer.addWidget(self.lbl_spec_peaks)
        spec_footer.addStretch()
        layout.addLayout(spec_footer)

        # Crosshairs
        self._time_crosshair = PlotCrosshair(
            self.plot_time,
            on_moved=self._on_time_cursor_moved,
            on_left=lambda: self.lbl_time_cursor.setText("Cursor: --"),
            y_log_mode=False,
        )
        self._spec_crosshair = PlotCrosshair(
            self.plot_spec,
            on_moved=self._on_spec_cursor_moved,
            on_left=lambda: self.lbl_spec_cursor.setText("Cursor: --"),
            y_log_mode=True,
        )

        self._update_time_visibility()
        self.set_theme(False)

        if initial_filepath:
            self.load_file(initial_filepath)

    # --- Public Integration Methods (called by MainWindow) ---

    def set_last_recorded_file(self, filepath: str) -> None:
        self._last_recorded_path = filepath
        self.btn_load_last.setEnabled(bool(filepath and os.path.exists(filepath)))

    def set_unit(self, unit_key: str) -> None:
        if unit_key not in MAGNETIC_UNITS:
            unit_key = DEFAULT_UNIT_KEY
        self._unit_key = unit_key
        self._unit_symbol, self._unit_scale, self._unit_decimals = MAGNETIC_UNITS[unit_key]
        self.plot_time.setLabel("left", f"Magnetic Induction ({self._unit_symbol})")
        if self._data is not None:
            self._render_time_plot()
            self._update_spectrum_plot()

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

        for plot in (self.plot_time, self.plot_spec):
            plot.setBackground(bg)
            plot.setTitle(plot.getPlotItem().titleLabel.text, color=fg)
            for axis_name in ("left", "bottom"):
                axis = plot.getAxis(axis_name)
                axis.setPen(fg)
                axis.setTextPen(fg)

        for cx, cy, cz, cb in (
            (self.curve_tx, self.curve_ty, self.curve_tz, self.curve_tb),
            (self.curve_sx, self.curve_sy, self.curve_sz, self.curve_sb),
        ):
            cx.setPen(pg.mkPen(c_x, width=1.3))
            cy.setPen(pg.mkPen(c_y, width=1.3))
            cz.setPen(pg.mkPen(c_z, width=1.3))
            cb.setPen(pg.mkPen(c_b, width=1.7))

        self._time_crosshair.set_theme(is_light)
        self._spec_crosshair.set_theme(is_light)

    # --- Cursor Handlers ---

    def _on_time_cursor_moved(self, x_val: float, y_val: float) -> None:
        if self._using_real_time_axis and x_val > _MIN_VALID_UNIX_SEC:
            try:
                t_str = datetime.fromtimestamp(x_val).strftime("%Y-%m-%d %H:%M:%S.%f")[:-3]
            except (OverflowError, OSError, ValueError):
                t_str = f"{x_val:.3f} s"
            self.lbl_time_cursor.setText(
                f"Cursor: {t_str} | B = {y_val:+.{self._unit_decimals}f} {self._unit_symbol}"
            )
        else:
            self.lbl_time_cursor.setText(
                f"Cursor: t = {x_val:.3f} s | B = {y_val:+.{self._unit_decimals}f} {self._unit_symbol}"
            )

    def _on_spec_cursor_moved(self, freq_hz: float, y_val: float) -> None:
        unit_suffix = (
            f"{self._unit_symbol}/√Hz"
            if self.combo_spec_mode.currentIndex() == 0
            else self._unit_symbol
        )
        self.lbl_spec_cursor.setText(
            f"Cursor: f = {freq_hz:.2f} Hz | {y_val:.{self._unit_decimals}f} {unit_suffix}"
        )

    # --- Internal Rendering & File Loading ---

    def _apply_bottom_axis(self, use_real_time: bool) -> None:
        if use_real_time != self._using_real_time_axis:
            axis_item = (
                pg.DateAxisItem(orientation="bottom")
                if use_real_time
                else pg.AxisItem(orientation="bottom")
            )
            self.plot_time.setAxisItems({"bottom": axis_item})
            self._using_real_time_axis = use_real_time

        self.plot_time.setLabel("bottom", "Local Time" if use_real_time else "Elapsed Time (s)")
        fg = "#222222" if self._is_light else "#e0e0e0"
        bottom_axis = self.plot_time.getAxis("bottom")
        bottom_axis.setPen(fg)
        bottom_axis.setTextPen(fg)

    def _on_time_axis_mode_changed(self) -> None:
        if self._data is not None:
            self._render_time_plot()
        else:
            self._apply_bottom_axis(self.combo_time_axis.currentIndex() == 0)

    def _update_time_visibility(self) -> None:
        self.curve_tx.setVisible(self.chk_x.isChecked())
        self.curve_ty.setVisible(self.chk_y.isChecked())
        self.curve_tz.setVisible(self.chk_z.isChecked())
        self.curve_tb.setVisible(self.chk_b.isChecked())

    def _load_last_recording(self) -> None:
        if self._last_recorded_path and os.path.exists(self._last_recorded_path):
            self.load_file(self._last_recorded_path)

    def open_file_dialog(self) -> None:
        initial_dir = os.path.join(os.getcwd(), DEFAULT_DATA_DIR)
        if not os.path.isdir(initial_dir):
            initial_dir = os.getcwd()

        filepath, _ = QFileDialog.getOpenFileName(
            self,
            "Open SENSYS Log File",
            initial_dir,
            "SENSYS Logs (*.bin *.csv *_meta.json);;Binary (*.bin);;CSV (*.csv);;Metadata (*_meta.json);;All Files (*)",
        )
        if filepath:
            self.load_file(filepath)

    def load_file(self, filepath: str) -> None:
        data = load_log_file(filepath)
        if data is None:
            self.info_label.setText(f"Failed to load valid data from: {filepath}")
            self.notes_label.setVisible(False)
            return

        self._data = data
        n = len(data["time_rel"])
        duration = float(data["time_rel"][-1]) if n > 1 else 0.0
        fs = data["sample_rate"]
        est_fs = data["estimated_rate"]
        meta = data["metadata"]
        sensor_model = meta.get("sensor_model", "FGM3D/100")

        start_str = "N/A"
        if data["start_time_unix"] is not None:
            start_str = datetime.fromtimestamp(data["start_time_unix"]).strftime(
                "%Y-%m-%d %H:%M:%S"
            )

        base_name = os.path.basename(data["files"][0])
        self.info_label.setText(
            f"{base_name} ({len(data['files'])} seg) | Mode: {data['mode'].upper()} | "
            f"Samples: {n:,} | Duration: {duration:.2f} s | Fs: {fs:.1f} Hz (est. {est_fs:.2f} Hz) | "
            f"Start: {start_str} | Sensor: {sensor_model}"
        )

        notes = str(meta.get("notes", "")).strip()
        if notes:
            self.notes_label.setText(f"Notes: {notes}")
            self.notes_label.setVisible(True)
        else:
            self.notes_label.setVisible(False)

        self._render_time_plot()
        self._update_spectrum_plot()

    def _render_time_plot(self) -> None:
        if self._data is None:
            return

        want_real_time = self.combo_time_axis.currentIndex() == 0
        has_unix = self._data.get("time_unix") is not None
        use_real_time = want_real_time and has_unix

        self._apply_bottom_axis(use_real_time)
        t = self._data["time_unix"] if use_real_time else self._data["time_rel"]
        scale = self._unit_scale

        self.plot_time.setDownsampling(auto=True, mode="peak")
        self.plot_time.setClipToView(True)
        self.plot_time.setLabel("left", f"Magnetic Induction ({self._unit_symbol})")

        self.curve_tx.setData(t, self._data["Bx"] * scale)
        self.curve_ty.setData(t, self._data["By"] * scale)
        self.curve_tz.setData(t, self._data["Bz"] * scale)
        self.curve_tb.setData(t, self._data["B_total"] * scale)
        self.plot_time.autoRange()

    def _update_spectrum_plot(self) -> None:
        for curve in (self.curve_sx, self.curve_sy, self.curve_sz, self.curve_sb):
            curve.clear()

        if self._data is None:
            self.lbl_spec_peaks.setText("Top Peaks: --")
            return

        fs = self._data["sample_rate"]
        use_welch = self.combo_spec_mode.currentIndex() == 0
        sel = self.combo_spec_ch.currentText()
        scale = self._unit_scale

        fg = "#222222" if self._is_light else "#e0e0e0"
        if use_welch:
            self.plot_spec.setTitle(f"Frequency Spectrum — Welch ASD (Fs={fs:.1f} Hz)", color=fg)
            self.plot_spec.setLabel("left", f"ASD ({self._unit_symbol} / √Hz)")
            unit_suffix = f"{self._unit_symbol}/√Hz"
        else:
            self.plot_spec.setTitle(f"Frequency Spectrum — FFT Amplitude (Fs={fs:.1f} Hz)", color=fg)
            self.plot_spec.setLabel("left", f"Amplitude ({self._unit_symbol})")
            unit_suffix = self._unit_symbol

        channel_map = [
            ("Bx", self.curve_sx),
            ("By", self.curve_sy),
            ("Bz", self.curve_sz),
            ("B_total", self.curve_sb),
        ]

        peak_freqs: np.ndarray | None = None
        peak_vals: np.ndarray | None = None
        peak_label = ""

        for ch_name, curve in channel_map:
            if sel.startswith("All") and ch_name == "B_total":
                continue
            if not sel.startswith("All") and sel != ch_name:
                continue

            samples = self._data[ch_name]
            if len(samples) < 4:
                continue

            if use_welch:
                freqs, vals = compute_welch_asd(samples, fs, nperseg=min(len(samples), 4096))
            else:
                freqs, vals = compute_fft_amplitude(samples, fs)

            if len(freqs) > 0:
                scaled = vals * scale
                curve.setData(freqs, scaled)
                if peak_vals is None:
                    peak_freqs = freqs
                    peak_vals = scaled
                    peak_label = ch_name

        if peak_freqs is not None and peak_vals is not None:
            peaks = find_top_peaks(peak_freqs, peak_vals, top_k=3)
            if peaks:
                summary = " | ".join(
                    f"{f:.1f} Hz ({a:.{self._unit_decimals}f} {unit_suffix})"
                    for f, a in peaks
                )
                self.lbl_spec_peaks.setText(f"Top Peaks ({peak_label}): {summary}")
            else:
                self.lbl_spec_peaks.setText("Top Peaks: --")

        self.plot_spec.setXRange(0.0, fs / 2.0, padding=0.02)
        self.plot_spec.enableAutoRange(axis="y")


class LogViewerWindow(QMainWindow):
    """Standalone window wrapper around LogViewerWidget."""

    def __init__(self, initial_filepath: str | None = None, parent=None) -> None:
        super().__init__(parent)
        self.setWindowTitle("SENSYS Log Viewer & Analyzer")
        self.resize(1150, 820)
        self.viewer = LogViewerWidget(initial_filepath=initial_filepath, parent=self)
        self.setCentralWidget(self.viewer)

    @property
    def _data(self) -> dict[str, Any] | None:
        return self.viewer._data


def main() -> int:
    app = QApplication(sys.argv)
    app.setStyle(QStyleFactory.create("Fusion"))
    initial = sys.argv[1] if len(sys.argv) > 1 else None
    win = LogViewerWindow(initial_filepath=initial)
    win.show()
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
