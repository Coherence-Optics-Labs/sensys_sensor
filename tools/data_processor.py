"""Fast offline log loader and interactive PyQt6/pyqtgraph viewer for SENSYS data.

Supports:
- Segmented binary AC logs (`_part_NNN.bin`, explicit `<Qdddd` via vectorized `np.fromfile`)
- Segmented CSV DC logs (`_part_NNN.csv`)
- Companion metadata files (`_meta.json`) as well as legacy files without metadata
- Both Amplitude FFT and Welch Amplitude Spectral Density (ASD) views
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

from config import DEFAULT_DATA_DIR
from core.signal_processing import compute_fft_amplitude, compute_welch_asd

BINARY_DTYPE = np.dtype(
    [
        ("timestamp_us", "<u8"),
        ("Bx", "<f8"),
        ("By", "<f8"),
        ("Bz", "<f8"),
        ("B_total", "<f8"),
    ]
)


def find_all_file_segments(filepath: str) -> tuple[list[str], str | None]:
    """Resolve all segment files and optional companion `_meta.json` from any selected file."""
    filepath = os.path.abspath(filepath)
    directory = os.path.dirname(filepath)
    filename = os.path.basename(filepath)

    # Case 1: User selected `_meta.json` directly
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
        # Fallback: scan for matching _part_ files
        base_prefix = filepath[:-len("_meta.json")]
        for ext in (".bin", ".csv"):
            found = _scan_parts(base_prefix, ext)
            if found:
                return found, filepath
        return [], filepath

    # Case 2: User selected a `_part_NNN.ext` file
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

    # Case 3: Single unsegmented legacy file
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

    start_unix = float(ts_sec[0]) if ts_sec[0] > 946_684_800 else None  # > year 2000
    if metadata and metadata.get("start_time_unix"):
        start_unix = float(metadata["start_time_unix"])

    return {
        "mode": "ac",
        "time_rel": rel_time,
        "time_unix": ts_sec,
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
            next(reader, None)  # skip header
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

    start_unix = float(ts_sec[0]) if ts_sec[0] > 946_684_800 else None
    if metadata and metadata.get("start_time_unix"):
        start_unix = float(metadata["start_time_unix"])

    return {
        "mode": "dc",
        "time_rel": rel_time,
        "time_unix": ts_sec,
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


class LogViewerWindow(QMainWindow):
    """Interactive PyQt6 + pyqtgraph offline viewer for recorded AC and DC logs."""

    def __init__(self, initial_filepath: str | None = None, parent=None) -> None:
        super().__init__(parent)
        self.setWindowTitle("SENSYS Offline Log Viewer & Analyzer")
        self.resize(1150, 820)
        self._data: dict[str, Any] | None = None

        central = QWidget()
        layout = QVBoxLayout(central)

        # --- Top Toolbar ---
        top_bar = QHBoxLayout()
        self.btn_open = QPushButton("Open Log File (.bin / .csv / _meta.json)...")
        self.btn_open.clicked.connect(self.open_file_dialog)
        top_bar.addWidget(self.btn_open)

        top_bar.addSpacing(12)
        top_bar.addWidget(QLabel("Spectrum Mode:"))
        self.combo_spec_mode = QComboBox()
        self.combo_spec_mode.addItems(["Welch ASD (Gauss/√Hz)", "FFT Amplitude (Gauss)"])
        self.combo_spec_mode.currentIndexChanged.connect(self._update_spectrum_plot)
        top_bar.addWidget(self.combo_spec_mode)

        top_bar.addSpacing(12)
        top_bar.addWidget(QLabel("Spectrum Channel:"))
        self.combo_spec_ch = QComboBox()
        self.combo_spec_ch.addItems(["All (Bx, By, Bz)", "Bx", "By", "Bz", "B_total"])
        self.combo_spec_ch.currentIndexChanged.connect(self._update_spectrum_plot)
        top_bar.addWidget(self.combo_spec_ch)
        top_bar.addStretch()
        layout.addLayout(top_bar)

        # --- Info Summary ---
        self.info_label = QLabel("No log loaded. Click 'Open Log File...' to inspect a recording.")
        self.info_label.setStyleSheet("padding: 4px; font-weight: bold;")
        layout.addWidget(self.info_label)

        # --- Time-Domain Plot ---
        self.plot_time = pg.PlotWidget()
        self.plot_time.setBackground("#121212")
        self.plot_time.setTitle("Time Domain")
        self.plot_time.setLabel("left", "Magnetic Induction (Gauss)")
        self.plot_time.setLabel("bottom", "Elapsed Time (s)")
        self.plot_time.showGrid(x=True, y=True, alpha=0.35)
        self.plot_time.addLegend(offset=(10, 10))
        self.curve_tx = self.plot_time.plot(pen=pg.mkPen("#ff5555", width=1.2), name="Bx")
        self.curve_ty = self.plot_time.plot(pen=pg.mkPen("#50fa7b", width=1.2), name="By")
        self.curve_tz = self.plot_time.plot(pen=pg.mkPen("#55aaff", width=1.2), name="Bz")
        self.curve_tb = self.plot_time.plot(pen=pg.mkPen("#ff79c6", width=1.6), name="B_total")
        layout.addWidget(self.plot_time, stretch=1)

        chk_bar = QHBoxLayout()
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
        self.plot_spec.setBackground("#121212")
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

        self.setCentralWidget(central)
        self._update_time_visibility()

        if initial_filepath:
            self.load_file(initial_filepath)

    def _update_time_visibility(self) -> None:
        self.curve_tx.setVisible(self.chk_x.isChecked())
        self.curve_ty.setVisible(self.chk_y.isChecked())
        self.curve_tz.setVisible(self.chk_z.isChecked())
        self.curve_tb.setVisible(self.chk_b.isChecked())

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

        # Downsample display if extremely large for snappy interactive panning
        self.plot_time.setDownsampling(auto=True, mode="peak")
        self.plot_time.setClipToView(True)

        t = data["time_rel"]
        self.curve_tx.setData(t, data["Bx"])
        self.curve_ty.setData(t, data["By"])
        self.curve_tz.setData(t, data["Bz"])
        self.curve_tb.setData(t, data["B_total"])
        self.plot_time.autoRange()

        self._update_spectrum_plot()

    def _update_spectrum_plot(self) -> None:
        for curve in (self.curve_sx, self.curve_sy, self.curve_sz, self.curve_sb):
            curve.clear()

        if self._data is None:
            return

        fs = self._data["sample_rate"]
        use_welch = self.combo_spec_mode.currentIndex() == 0
        sel = self.combo_spec_ch.currentText()

        if use_welch:
            self.plot_spec.setTitle(f"Frequency Spectrum — Welch ASD (Fs={fs:.1f} Hz)")
            self.plot_spec.setLabel("left", "ASD (Gauss / √Hz)")
        else:
            self.plot_spec.setTitle(f"Frequency Spectrum — FFT Amplitude (Fs={fs:.1f} Hz)")
            self.plot_spec.setLabel("left", "Amplitude (Gauss)")

        channel_map = [
            ("Bx", self.curve_sx),
            ("By", self.curve_sy),
            ("Bz", self.curve_sz),
            ("B_total", self.curve_sb),
        ]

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
                curve.setData(freqs, vals)

        self.plot_spec.setXRange(0.0, fs / 2.0, padding=0.02)
        self.plot_spec.enableAutoRange(axis="y")


def main() -> int:
    app = QApplication(sys.argv)
    app.setStyle(QStyleFactory.create("Fusion"))
    initial = sys.argv[1] if len(sys.argv) > 1 else None
    viewer = LogViewerWindow(initial_filepath=initial)
    viewer.show()
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
