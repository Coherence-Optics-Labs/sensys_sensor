"""Main application window for the SENSYS FGM3D Magnetic Field Analyzer."""

from __future__ import annotations

import os
from collections import deque
from queue import Queue

import numpy as np
import serial.tools.list_ports
from PyQt6.QtCore import QFile, QSettings, Qt, QTextStream, QTimer
from PyQt6.QtGui import QActionGroup, QIcon
from PyQt6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QFileDialog,
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMainWindow,
    QMenu,
    QPushButton,
    QRadioButton,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)
from scipy.signal import windows

from config import (
    AC_FFT_SMOOTHING_FACTOR,
    AC_FFT_UPDATE_INTERVAL_MS,
    AC_TIME_PLOT_SEC,
    AC_TIME_PLOT_UPDATE_MS,
    APP_TITLE,
    DC_DEFAULT_TIME_WINDOW_SEC,
    DC_TARGET_RATE_HZ,
    DEFAULT_DATA_DIR,
    DEFAULT_FFT_WINDOW_SIZE,
    DEFAULT_SAMPLE_RATE_HZ,
    DEFAULT_UNIT_KEY,
    FFT_WINDOW_SIZES,
    GAUSS_CONVERSION_FACTOR,
    HARD_OUTLIER_GAUSS,
    MAGNETIC_UNITS,
    SAMPLE_RATE_BAUD_MAP,
    SENSOR_FULL_SCALE_GAUSS,
    SETTINGS_APP,
    SETTINGS_ORG,
    SUPPORTED_SAMPLE_RATES,
    VIRTUAL_PORT_ID,
    VIRTUAL_PORT_LABEL,
    get_ac_buffer_size,
    resource_path,
)
from core.data_logger import DataLoggerThread, build_session_filepath
from core.sensor_worker import SensorWorker
from core.signal_processing import (
    DcBlockAverager,
    RingBuffer3D,
    compute_fft_amplitude,
    is_overrange_gauss,
)
from gui.tab_ac_analyzer import AcAnalyzerTab
from gui.tab_dc_monitor import DcMonitorTab
from gui.themes import (
    APP_THEME_DARK,
    APP_THEME_LIGHT,
    APP_THEME_SYSTEM,
    apply_app_theme,
)
from tools.data_processor import LogViewerWidget


class MainWindow(QMainWindow):
    """Primary controller window orchestrating sensor worker, processing, logging, and GUI tabs."""

    def __init__(self) -> None:
        super().__init__()
        self.setWindowTitle(APP_TITLE)
        icon_path = resource_path(os.path.join("img", "icon.ico"))
        if os.path.exists(icon_path):
            self.setWindowIcon(QIcon(icon_path))
        self.resize(1220, 880)

        # --- Connection & Worker State ---
        self.sensor_worker: SensorWorker | None = None
        self.connected = False
        self._disconnecting = False
        self._current_port = ""
        self._device_info_text = ""
        self.sample_rate_hz = DEFAULT_SAMPLE_RATE_HZ
        self._samples_this_sec = 0
        self._link_stats = {
            "checksum_errors": 0,
            "parse_errors": 0,
            "invalid_values": 0,
            "dropped_samples": 0,
        }
        self._overrange_active = False
        self._hw_error_text = ""

        # --- Logging State ---
        self.log_thread: DataLoggerThread | None = None
        self.log_queue: Queue | None = None
        self.is_logging = False
        self._stopping_log = False
        self.log_mode = "dc"
        self.log_directory = os.path.abspath(DEFAULT_DATA_DIR)
        self._last_meta_path: str | None = None

        # --- Appearance & Unit State ---
        self.app_theme_mode = APP_THEME_SYSTEM
        self.current_stylesheet_path = ""
        self.display_unit_key = DEFAULT_UNIT_KEY
        self.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.customContextMenuRequested.connect(self.show_style_context_menu)

        # --- Signal Buffers & Processing ---
        self.ac_buffer = RingBuffer3D(get_ac_buffer_size(self.sample_rate_hz))
        self.ac_fft_window_size = DEFAULT_FFT_WINDOW_SIZE
        self.ac_fft_window = windows.hann(self.ac_fft_window_size, sym=False)
        self.ac_avg_fft_data: np.ndarray | None = None
        self._fft_x_ranges: list[tuple[str, float, float]] = []

        self.dc_averager = DcBlockAverager(self.sample_rate_hz, DC_TARGET_RATE_HZ)
        dc_maxlen = int(DC_DEFAULT_TIME_WINDOW_SEC * self.dc_averager.effective_rate_hz) + 10
        self.dc_plot_time: deque[float] = deque(maxlen=dc_maxlen)
        self.dc_plot_x: deque[float] = deque(maxlen=dc_maxlen)
        self.dc_plot_y: deque[float] = deque(maxlen=dc_maxlen)
        self.dc_plot_z: deque[float] = deque(maxlen=dc_maxlen)
        self.dc_plot_b: deque[float] = deque(maxlen=dc_maxlen)
        self._dc_dirty = False

        # --- Timers ---
        self.ac_time_plot_timer = QTimer(self)
        self.ac_time_plot_timer.setInterval(AC_TIME_PLOT_UPDATE_MS)
        self.ac_time_plot_timer.timeout.connect(self.update_ac_time_plot)

        self.ac_fft_plot_timer = QTimer(self)
        self.ac_fft_plot_timer.setInterval(AC_FFT_UPDATE_INTERVAL_MS)
        self.ac_fft_plot_timer.timeout.connect(self.update_ac_fft_plot)

        self.dc_plot_timer = QTimer(self)
        self.dc_plot_timer.setInterval(100)
        self.dc_plot_timer.timeout.connect(self.refresh_dc_plot)

        self.diag_timer = QTimer(self)
        self.diag_timer.setInterval(1000)
        self.diag_timer.timeout.connect(self.update_diagnostics_bar)

        # --- Build UI & Load Persisted Settings ---
        self._init_ui()
        self._init_status_diagnostics()
        self.populate_com_ports()
        self._rebuild_rate_dependent_ui()
        self.load_settings()
        self.apply_graph_theme()

        if self.chk_auto_connect.isChecked():
            QTimer.singleShot(150, self.toggle_connection)

    # ------------------------------------------------------------------
    # UI Construction
    # ------------------------------------------------------------------

    def _init_ui(self) -> None:
        main_widget = QWidget()
        main_layout = QVBoxLayout(main_widget)

        top_control_layout = QHBoxLayout()

        # --- Connection Settings ---
        connection_group = QGroupBox("Connection Settings")
        connection_layout = QFormLayout()

        com_layout = QHBoxLayout()
        self.com_combo = QComboBox()
        self.com_combo.setMinimumWidth(180)
        self.refresh_ports_button = QPushButton("Refresh")
        self.refresh_ports_button.setFixedWidth(72)
        self.refresh_ports_button.clicked.connect(self.populate_com_ports)
        com_layout.addWidget(self.com_combo)
        com_layout.addWidget(self.refresh_ports_button)
        connection_layout.addRow("Port:", com_layout)

        self.sample_rate_combo = QComboBox()
        for rate in SUPPORTED_SAMPLE_RATES:
            baud = SAMPLE_RATE_BAUD_MAP[rate]
            self.sample_rate_combo.addItem(f"{rate} Hz ({baud} baud)", userData=rate)
        self.sample_rate_combo.currentIndexChanged.connect(self.on_sample_rate_changed)
        connection_layout.addRow("Sample Rate:", self.sample_rate_combo)

        connect_layout = QHBoxLayout()
        self.connect_button = QPushButton("Connect")
        self.connect_button.clicked.connect(self.toggle_connection)
        self.chk_auto_connect = QCheckBox("Auto-connect")
        connect_layout.addWidget(self.connect_button)
        connect_layout.addWidget(self.chk_auto_connect)
        connection_layout.addRow(connect_layout)

        connection_group.setLayout(connection_layout)
        top_control_layout.addWidget(connection_group)

        # --- Display Settings ---
        display_group = QGroupBox("Display Settings")
        display_layout = QFormLayout()

        theme_layout = QHBoxLayout()
        self.radio_dark = QRadioButton("Dark")
        self.radio_light = QRadioButton("Light")
        self.radio_dark.setChecked(True)
        theme_layout.addWidget(self.radio_dark)
        theme_layout.addWidget(self.radio_light)
        theme_layout.addStretch()
        self.radio_dark.toggled.connect(self.apply_graph_theme)
        display_layout.addRow("Graph Theme:", theme_layout)

        self.unit_combo = QComboBox()
        for key, (symbol, _, _) in MAGNETIC_UNITS.items():
            self.unit_combo.addItem(symbol, userData=key)
        self.unit_combo.currentIndexChanged.connect(self.on_unit_changed)
        display_layout.addRow("Units:", self.unit_combo)

        self.fft_window_combo = QComboBox()
        self.fft_window_combo.currentIndexChanged.connect(self.on_fft_window_changed)
        display_layout.addRow("FFT Window:", self.fft_window_combo)

        self.fft_x_range_combo = QComboBox()
        self.fft_x_range_combo.currentIndexChanged.connect(self.on_fft_x_range_changed)
        display_layout.addRow("FFT X-Range:", self.fft_x_range_combo)

        display_group.setLayout(display_layout)
        top_control_layout.addWidget(display_group)

        # --- Data Logging ---
        logging_group = QGroupBox("Data Logging")
        logging_layout = QFormLayout()

        file_layout = QHBoxLayout()
        self.log_file_edit = QLineEdit("sensys_data")
        self.log_file_edit.setMinimumWidth(140)
        self.log_browse_button = QPushButton("Folder / Name...")
        self.log_browse_button.clicked.connect(self.browse_log_file)
        file_layout.addWidget(self.log_file_edit)
        file_layout.addWidget(self.log_browse_button)
        logging_layout.addRow("Base Name:", file_layout)

        self.log_notes_edit = QLineEdit()
        self.log_notes_edit.setPlaceholderText("Optional note saved in _meta.json...")
        logging_layout.addRow("Notes:", self.log_notes_edit)

        self.chk_log_timestamp = QCheckBox("Append timestamp (prevent overwrite)")
        self.chk_log_timestamp.setChecked(True)
        logging_layout.addRow("", self.chk_log_timestamp)

        mode_btn_layout = QHBoxLayout()
        self.log_mode_dc = QRadioButton("DC (10 Hz, .csv)")
        self.log_mode_ac = QRadioButton(f"AC ({self.sample_rate_hz} Hz, .bin)")
        self.log_mode_dc.setChecked(True)
        self.log_start_button = QPushButton("Start Logging")
        self.log_start_button.clicked.connect(self.toggle_logging)
        self.log_start_button.setEnabled(False)
        mode_btn_layout.addWidget(self.log_mode_dc)
        mode_btn_layout.addWidget(self.log_mode_ac)
        mode_btn_layout.addWidget(self.log_start_button)
        logging_layout.addRow("Mode:", mode_btn_layout)

        logging_group.setLayout(logging_layout)
        top_control_layout.addWidget(logging_group)

        top_control_layout.addStretch()
        main_layout.addLayout(top_control_layout)

        # --- Tabs (AC, DC, Offline Log Viewer) ---
        self.tabs = QTabWidget()
        self.ac_tab = AcAnalyzerTab()
        self.dc_tab = DcMonitorTab()
        self.log_viewer_tab = LogViewerWidget()

        self.tabs.addTab(self.ac_tab, f"AC Analyzer ({self.sample_rate_hz} Hz)")
        self.tabs.addTab(self.dc_tab, f"DC Monitor ({DC_TARGET_RATE_HZ:.0f} Hz)")
        self.tabs.addTab(self.log_viewer_tab, "Log Viewer")

        self.ac_tab.ac_fft_source_combo.currentTextChanged.connect(self.on_ac_fft_source_changed)
        self.dc_tab.dc_time_window_spinbox.valueChanged.connect(self.update_dc_buffer_window)

        main_layout.addWidget(self.tabs)
        self.setCentralWidget(main_widget)
        self.statusBar().showMessage(
            "Ready. Right-click window for UI theme (System / Dark / Light / CSS)."
        )

    def _init_status_diagnostics(self) -> None:
        sb = self.statusBar()

        self.lbl_diag_rate = QLabel("Rate: -- Hz")
        self.lbl_diag_drops = QLabel("Dropped: 0")
        self.lbl_diag_crc = QLabel("CRC Err: 0")
        self.lbl_diag_range = QLabel("Range: OK")
        self.lbl_diag_hw = QLabel("HW: OK")
        self.lbl_diag_log = QLabel("Log: Idle")

        for lbl in (
            self.lbl_diag_rate,
            self.lbl_diag_drops,
            self.lbl_diag_crc,
            self.lbl_diag_range,
            self.lbl_diag_hw,
            self.lbl_diag_log,
        ):
            lbl.setStyleSheet("padding: 0 8px; border-left: 1px solid #666;")
            sb.addPermanentWidget(lbl)

    # ------------------------------------------------------------------
    # Dynamic Sample-Rate & Unit Configuration
    # ------------------------------------------------------------------

    def _rebuild_rate_dependent_ui(self) -> None:
        fs = float(self.sample_rate_hz)
        nyquist = fs / 2.0

        self.ac_buffer = RingBuffer3D(get_ac_buffer_size(fs))
        self.ac_avg_fft_data = None
        self.dc_averager = DcBlockAverager(fs, DC_TARGET_RATE_HZ)
        self.update_dc_buffer_window()

        self.tabs.setTabText(0, f"AC Analyzer ({self.sample_rate_hz} Hz)")
        self.tabs.setTabText(1, f"DC Monitor ({self.dc_averager.effective_rate_hz:.0f} Hz)")
        self.log_mode_dc.setText(f"DC ({self.dc_averager.effective_rate_hz:.0f} Hz, .csv)")
        self.log_mode_ac.setText(f"AC ({self.sample_rate_hz} Hz, .bin)")

        prev_win = self.ac_fft_window_size
        self.fft_window_combo.blockSignals(True)
        self.fft_window_combo.clear()
        selected_idx = 0
        for idx, n in enumerate(FFT_WINDOW_SIZES):
            df = fs / float(n)
            self.fft_window_combo.addItem(f"{n} (Δf ≈ {df:.2f} Hz)", userData=n)
            if n == prev_win:
                selected_idx = idx
        self.fft_window_combo.setCurrentIndex(selected_idx)
        self.fft_window_combo.blockSignals(False)
        self.on_fft_window_changed()

        prev_range_idx = max(0, self.fft_x_range_combo.currentIndex())
        ranges: list[tuple[str, float, float]] = [
            (f"Full (0–{nyquist:.0f} Hz)", 0.0, nyquist),
            ("Low (0–50 Hz)", 0.0, min(50.0, nyquist)),
            ("Mains (40–60 Hz)", 40.0, min(60.0, nyquist)),
        ]
        if nyquist > 200.0:
            ranges.append(("Mid (50–200 Hz)", 50.0, 200.0))
            ranges.append((f"High (200–{nyquist:.0f} Hz)", 200.0, nyquist))
        elif nyquist > 50.0:
            ranges.append((f"High (50–{nyquist:.0f} Hz)", 50.0, nyquist))

        self._fft_x_ranges = ranges
        self.fft_x_range_combo.blockSignals(True)
        self.fft_x_range_combo.clear()
        for label, _, _ in ranges:
            self.fft_x_range_combo.addItem(label)
        self.fft_x_range_combo.setCurrentIndex(min(prev_range_idx, len(ranges) - 1))
        self.fft_x_range_combo.blockSignals(False)
        self.on_fft_x_range_changed()

    def on_sample_rate_changed(self) -> None:
        rate = self.sample_rate_combo.currentData()
        if rate is None:
            return
        self.sample_rate_hz = int(rate)
        self._rebuild_rate_dependent_ui()

    def on_unit_changed(self) -> None:
        unit_key = self.unit_combo.currentData()
        if not unit_key or unit_key not in MAGNETIC_UNITS:
            return
        self.display_unit_key = str(unit_key)
        self.ac_tab.set_unit(self.display_unit_key)
        self.dc_tab.set_unit(self.display_unit_key)
        self.log_viewer_tab.set_unit(self.display_unit_key)
        self._dc_dirty = True
        self.update_ac_time_plot()
        self.update_ac_fft_plot()
        self.refresh_dc_plot()

    # ------------------------------------------------------------------
    # Ports & Settings
    # ------------------------------------------------------------------

    def populate_com_ports(self) -> None:
        prev_port_id = self.com_combo.currentData()
        self.com_combo.clear()
        self.com_combo.addItem(VIRTUAL_PORT_LABEL, userData=VIRTUAL_PORT_ID)

        for port in sorted(serial.tools.list_ports.comports(), key=lambda p: p.device):
            desc = port.description or "Serial Port"
            label = f"{port.device} — {desc}"
            self.com_combo.addItem(label, userData=port.device)

        if prev_port_id:
            idx = self.com_combo.findData(prev_port_id)
            if idx != -1:
                self.com_combo.setCurrentIndex(idx)

    def load_settings(self) -> None:
        settings = QSettings(SETTINGS_ORG, SETTINGS_APP)

        saved_rate = settings.value("sample_rate_hz", DEFAULT_SAMPLE_RATE_HZ, type=int)
        rate_idx = self.sample_rate_combo.findData(saved_rate)
        if rate_idx != -1:
            self.sample_rate_combo.setCurrentIndex(rate_idx)

        last_port = settings.value("last_com_port", VIRTUAL_PORT_ID)
        port_idx = self.com_combo.findData(last_port)
        if port_idx != -1:
            self.com_combo.setCurrentIndex(port_idx)

        self.chk_auto_connect.setChecked(settings.value("auto_connect", False, type=bool))

        graph_theme = settings.value("theme", "dark")
        if graph_theme == "light":
            self.radio_light.setChecked(True)
        else:
            self.radio_dark.setChecked(True)

        saved_unit = settings.value("display_unit", DEFAULT_UNIT_KEY)
        unit_idx = self.unit_combo.findData(saved_unit)
        if unit_idx != -1:
            self.unit_combo.setCurrentIndex(unit_idx)
        self.on_unit_changed()

        dc_window = settings.value("dc_time_window", DC_DEFAULT_TIME_WINDOW_SEC, type=int)
        self.dc_tab.dc_time_window_spinbox.setValue(dc_window)
        self.update_dc_buffer_window(dc_window)

        self.log_file_edit.setText(settings.value("log_file", "sensys_data"))
        self.log_notes_edit.setText(settings.value("log_notes", ""))
        saved_dir = settings.value("log_directory", os.path.abspath(DEFAULT_DATA_DIR))
        if saved_dir:
            self.log_directory = str(saved_dir)
        self.log_file_edit.setToolTip(f"Target folder: {self.log_directory}")

        self.chk_log_timestamp.setChecked(settings.value("log_add_timestamp", True, type=bool))

        if settings.value("log_mode", "dc") == "ac":
            self.log_mode_ac.setChecked(True)
        else:
            self.log_mode_dc.setChecked(True)

        fft_win_val = settings.value("fft_window_size", DEFAULT_FFT_WINDOW_SIZE, type=int)
        win_idx = self.fft_window_combo.findData(fft_win_val)
        if win_idx != -1:
            self.fft_window_combo.setCurrentIndex(win_idx)

        fft_range_idx = settings.value("fft_x_range_index", 0, type=int)
        if 0 <= fft_range_idx < self.fft_x_range_combo.count():
            self.fft_x_range_combo.setCurrentIndex(fft_range_idx)

        # App UI theme (System / Dark / Light) or custom CSS
        saved_app_theme = settings.value("app_theme", APP_THEME_SYSTEM)
        self.set_app_theme(str(saved_app_theme), save=False)

        stylesheet_path = settings.value("stylesheet_path", "")
        if stylesheet_path and os.path.exists(stylesheet_path):
            self.load_stylesheet(stylesheet_path, save=False)

    def save_settings(self) -> None:
        settings = QSettings(SETTINGS_ORG, SETTINGS_APP)
        settings.setValue("last_com_port", self.com_combo.currentData() or VIRTUAL_PORT_ID)
        settings.setValue("sample_rate_hz", self.sample_rate_hz)
        settings.setValue("auto_connect", self.chk_auto_connect.isChecked())
        settings.setValue("theme", "light" if self.radio_light.isChecked() else "dark")
        settings.setValue("app_theme", self.app_theme_mode)
        settings.setValue("display_unit", self.display_unit_key)
        settings.setValue("stylesheet_path", self.current_stylesheet_path)
        settings.setValue("dc_time_window", self.dc_tab.dc_time_window_spinbox.value())
        settings.setValue("log_file", self.log_file_edit.text())
        settings.setValue("log_notes", self.log_notes_edit.text())
        settings.setValue("log_directory", self.log_directory)
        settings.setValue("log_add_timestamp", self.chk_log_timestamp.isChecked())
        settings.setValue("log_mode", "ac" if self.log_mode_ac.isChecked() else "dc")
        settings.setValue("fft_window_size", self.ac_fft_window_size)
        settings.setValue("fft_x_range_index", self.fft_x_range_combo.currentIndex())

    def apply_graph_theme(self, *args) -> None:
        """Apply Dark / Light background palette independently to all graphs."""
        is_light = self.radio_light.isChecked()
        self.ac_tab.set_theme(is_light)
        self.dc_tab.set_theme(is_light)
        self.log_viewer_tab.set_theme(is_light)

    def set_app_theme(self, mode: str, save: bool = True) -> None:
        """Apply Fusion UI theme (system / dark / light) to the whole window."""
        if mode not in (APP_THEME_SYSTEM, APP_THEME_DARK, APP_THEME_LIGHT):
            mode = APP_THEME_SYSTEM
        self.app_theme_mode = mode
        self.current_stylesheet_path = ""
        self.setStyleSheet("")
        apply_app_theme(mode)
        if save:
            self.save_settings()

    # ------------------------------------------------------------------
    # Connection Lifecycle
    # ------------------------------------------------------------------

    def toggle_connection(self) -> None:
        if self._disconnecting:
            return

        if not self.connected:
            port_id = self.com_combo.currentData()
            if not port_id:
                self.statusBar().showMessage("Error: No port selected.", 5000)
                return

            self.save_settings()
            self._reset_session_buffers()

            self._current_port = str(port_id)
            self._device_info_text = ""
            self.sensor_worker = SensorWorker(
                port=self._current_port,
                sample_rate_hz=self.sample_rate_hz,
                parent=self,
            )
            self.sensor_worker.newDataBatch.connect(self.on_new_data)
            self.sensor_worker.statusMessage.connect(self._on_status_message)
            self.sensor_worker.deviceInfo.connect(self._on_device_info)
            self.sensor_worker.hardwareError.connect(self._on_hardware_error)
            self.sensor_worker.linkStats.connect(self._on_link_stats)
            self.sensor_worker.connectionError.connect(self._on_connection_error)
            self.sensor_worker.disconnected.connect(self._on_worker_disconnected)

            self.sensor_worker.start()

            self.ac_time_plot_timer.start()
            self.ac_fft_plot_timer.start()
            self.dc_plot_timer.start()
            self.diag_timer.start()

            self.connected = True
            self.connect_button.setText("Disconnect")
            self.com_combo.setEnabled(False)
            self.refresh_ports_button.setEnabled(False)
            self.sample_rate_combo.setEnabled(False)
            self.log_start_button.setEnabled(True)
        else:
            if self.is_logging and not self._stopping_log:
                self.toggle_logging()

            self._disconnecting = True
            self.connect_button.setEnabled(False)
            self.connect_button.setText("Disconnecting...")

            self.ac_time_plot_timer.stop()
            self.ac_fft_plot_timer.stop()
            self.dc_plot_timer.stop()
            self.diag_timer.stop()

            if self.sensor_worker is not None:
                self.sensor_worker.stop()
            else:
                self._on_worker_disconnected()

    def _reset_session_buffers(self) -> None:
        self.ac_buffer.clear()
        self.ac_avg_fft_data = None
        self.dc_averager.reset()
        self.dc_plot_time.clear()
        self.dc_plot_x.clear()
        self.dc_plot_y.clear()
        self.dc_plot_z.clear()
        self.dc_plot_b.clear()
        self._dc_dirty = False

        self.ac_tab.clear()
        self.dc_tab.clear_plot()
        self.dc_tab.reset_display()

        self._samples_this_sec = 0
        self._overrange_active = False
        self._hw_error_text = ""
        self._link_stats = {
            "checksum_errors": 0,
            "parse_errors": 0,
            "invalid_values": 0,
            "dropped_samples": 0,
        }
        self._refresh_diag_labels(0)

    def _on_status_message(self, msg: str) -> None:
        self.statusBar().showMessage(msg)

    def _on_device_info(self, info: str) -> None:
        self._device_info_text = info
        self.statusBar().showMessage(f"Device: {info}", 8000)

    def _on_hardware_error(self, device_idx: int, descriptions: list[str]) -> None:
        summary = ", ".join(descriptions) if descriptions else "Unknown error"
        self._hw_error_text = f"Dev {device_idx}: {summary}"
        self.lbl_diag_hw.setText(f"HW ERR: {summary}")
        self.lbl_diag_hw.setStyleSheet(
            "padding: 0 8px; border-left: 1px solid #666; color: #ffffff; background-color: #c9302c; font-weight: bold;"
        )
        self.statusBar().showMessage(f"TDS Hardware Error (port {device_idx}): {summary}", 8000)

    def _on_link_stats(self, stats: dict) -> None:
        self._link_stats.update(stats)

    def _on_connection_error(self, message: str) -> None:
        self.statusBar().showMessage(f"Connection Error: {message}", 8000)

    def _on_worker_disconnected(self) -> None:
        if self.is_logging and not self._stopping_log:
            self.toggle_logging()

        self.ac_time_plot_timer.stop()
        self.ac_fft_plot_timer.stop()
        self.dc_plot_timer.stop()
        self.diag_timer.stop()

        self.connected = False
        self._disconnecting = False
        self.sensor_worker = None
        self.ac_avg_fft_data = None

        self.connect_button.setText("Connect")
        self.connect_button.setEnabled(True)
        self.com_combo.setEnabled(True)
        self.refresh_ports_button.setEnabled(True)
        self.sample_rate_combo.setEnabled(True)
        self.log_start_button.setEnabled(False)

        self.dc_tab.reset_display()
        self.lbl_diag_rate.setText("Rate: -- Hz")

    # ------------------------------------------------------------------
    # Data Ingestion (from SensorWorker)
    # ------------------------------------------------------------------

    def on_new_data(self, data_batch: list[tuple[int, int, float, float, float]]) -> None:
        if not data_batch:
            return

        self._samples_this_sec += len(data_batch)

        t_list: list[float] = []
        bx_list: list[float] = []
        by_list: list[float] = []
        bz_list: list[float] = []
        b_list: list[float] = []
        ac_log_batch: list[tuple[int, float, float, float, float]] = []

        overrange_in_batch = False

        for aligned_unix_us, _sensor_us, bx_t, by_t, bz_t in data_batch:
            bx_g = bx_t * GAUSS_CONVERSION_FACTOR
            by_g = by_t * GAUSS_CONVERSION_FACTOR
            bz_g = bz_t * GAUSS_CONVERSION_FACTOR

            if (
                abs(bx_g) > HARD_OUTLIER_GAUSS
                or abs(by_g) > HARD_OUTLIER_GAUSS
                or abs(bz_g) > HARD_OUTLIER_GAUSS
            ):
                continue

            if is_overrange_gauss(bx_g, by_g, bz_g, SENSOR_FULL_SCALE_GAUSS):
                overrange_in_batch = True

            b_g = float(np.sqrt(bx_g * bx_g + by_g * by_g + bz_g * bz_g))
            t_sec = aligned_unix_us / 1_000_000.0

            t_list.append(t_sec)
            bx_list.append(bx_g)
            by_list.append(by_g)
            bz_list.append(bz_g)
            b_list.append(b_g)

            if self.is_logging and not self._stopping_log and self.log_mode == "ac":
                ac_log_batch.append((aligned_unix_us, bx_g, by_g, bz_g, b_g))

        if not t_list:
            return

        self._overrange_active = overrange_in_batch

        t_arr = np.asarray(t_list, dtype=np.float64)
        bx_arr = np.asarray(bx_list, dtype=np.float64)
        by_arr = np.asarray(by_list, dtype=np.float64)
        bz_arr = np.asarray(bz_list, dtype=np.float64)
        b_arr = np.asarray(b_list, dtype=np.float64)

        self.ac_buffer.append_batch(t_arr, bx_arr, by_arr, bz_arr, b_arr)

        if ac_log_batch and self.log_queue is not None:
            self.log_queue.put(ac_log_batch)

        dc_points = self.dc_averager.push_batch(t_arr, bx_arr, by_arr, bz_arr)
        if dc_points:
            for pt_t, pt_x, pt_y, pt_z, pt_b in dc_points:
                self.dc_plot_time.append(pt_t)
                self.dc_plot_x.append(pt_x)
                self.dc_plot_y.append(pt_y)
                self.dc_plot_z.append(pt_z)
                self.dc_plot_b.append(pt_b)

            _, last_x, last_y, last_z, last_b = dc_points[-1]
            self.dc_tab.update_values(last_x, last_y, last_z, last_b)
            self._dc_dirty = True

            if (
                self.is_logging
                and not self._stopping_log
                and self.log_mode == "dc"
                and self.log_queue is not None
            ):
                self.log_queue.put(dc_points)

    # ------------------------------------------------------------------
    # Plot Updates
    # ------------------------------------------------------------------

    def on_fft_window_changed(self) -> None:
        win_size = self.fft_window_combo.currentData()
        if win_size is None:
            return
        self.ac_fft_window_size = int(win_size)
        self.ac_fft_window = windows.hann(self.ac_fft_window_size, sym=False)
        self.ac_avg_fft_data = None
        if self.connected:
            self.update_ac_fft_plot()

    def _get_current_fft_x_range(self) -> tuple[float, float]:
        idx = self.fft_x_range_combo.currentIndex()
        if 0 <= idx < len(self._fft_x_ranges):
            _, f_min, f_max = self._fft_x_ranges[idx]
            return f_min, f_max
        return 0.0, self.sample_rate_hz / 2.0

    def on_fft_x_range_changed(self) -> None:
        f_min, f_max = self._get_current_fft_x_range()
        self.ac_tab.set_fft_x_range(f_min, f_max)

    def on_ac_fft_source_changed(self) -> None:
        self.ac_avg_fft_data = None
        if self.connected:
            self.update_ac_fft_plot()

    def update_ac_time_plot(self) -> None:
        if len(self.ac_buffer) < 2:
            return
        plot_samples = int(AC_TIME_PLOT_SEC * self.sample_rate_hz)
        t, bx, by, bz, btot = self.ac_buffer.get_last(plot_samples)
        self.ac_tab.update_time_plot(
            t, bx, by, bz, btot, AC_TIME_PLOT_SEC, float(self.sample_rate_hz)
        )

    def update_ac_fft_plot(self) -> None:
        source = self.ac_tab.ac_fft_source_combo.currentText()
        have = len(self.ac_buffer)
        need = self.ac_fft_window_size

        if have < need:
            self.ac_tab.show_fft_buffering(source, have, need)
            return

        y_data = self.ac_buffer.get_last_channel(source, need)
        if not np.all(np.isfinite(y_data)):
            return

        freqs, amps = compute_fft_amplitude(
            y_data, float(self.sample_rate_hz), window=self.ac_fft_window
        )
        if len(freqs) == 0:
            return

        if self.ac_avg_fft_data is None or len(self.ac_avg_fft_data) != len(amps):
            self.ac_avg_fft_data = amps
        else:
            blended = (
                self.ac_avg_fft_data * (1.0 - AC_FFT_SMOOTHING_FACTOR)
                + amps * AC_FFT_SMOOTHING_FACTOR
            )
            if np.all(np.isfinite(blended)):
                self.ac_avg_fft_data = blended
            else:
                self.ac_avg_fft_data = amps

        self.ac_tab.update_fft_plot(
            freqs=freqs,
            amplitudes_gauss=self.ac_avg_fft_data,
            source=source,
            window_size=need,
            sample_rate_hz=float(self.sample_rate_hz),
            x_range=self._get_current_fft_x_range(),
            is_light=self.radio_light.isChecked(),
        )

    def update_dc_buffer_window(self, value: int | None = None) -> None:
        if value is None:
            value = self.dc_tab.dc_time_window_spinbox.value()
        new_maxlen = int(value * self.dc_averager.effective_rate_hz) + 10
        self.dc_plot_time = deque(self.dc_plot_time, maxlen=new_maxlen)
        self.dc_plot_x = deque(self.dc_plot_x, maxlen=new_maxlen)
        self.dc_plot_y = deque(self.dc_plot_y, maxlen=new_maxlen)
        self.dc_plot_z = deque(self.dc_plot_z, maxlen=new_maxlen)
        self.dc_plot_b = deque(self.dc_plot_b, maxlen=new_maxlen)
        self._dc_dirty = True
        self.refresh_dc_plot()

    def refresh_dc_plot(self) -> None:
        if not self._dc_dirty or len(self.dc_plot_time) < 2:
            return
        self._dc_dirty = False
        window_sec = self.dc_tab.dc_time_window_spinbox.value()
        self.dc_tab.update_plot(
            t=np.asarray(self.dc_plot_time, dtype=np.float64),
            bx=np.asarray(self.dc_plot_x, dtype=np.float64),
            by=np.asarray(self.dc_plot_y, dtype=np.float64),
            bz=np.asarray(self.dc_plot_z, dtype=np.float64),
            btot=np.asarray(self.dc_plot_b, dtype=np.float64),
            window_sec=window_sec,
            dc_rate_hz=self.dc_averager.effective_rate_hz,
        )

    # ------------------------------------------------------------------
    # Diagnostics Bar
    # ------------------------------------------------------------------

    def update_diagnostics_bar(self) -> None:
        rate_actual = self._samples_this_sec
        self._samples_this_sec = 0
        self._refresh_diag_labels(rate_actual)

    def _refresh_diag_labels(self, actual_hz: int) -> None:
        base_style = "padding: 0 8px; border-left: 1px solid #666;"
        warn_style = "padding: 0 8px; border-left: 1px solid #666; color: #ffffff; background-color: #d9534f; font-weight: bold;"

        if self.connected:
            self.lbl_diag_rate.setText(f"Rate: {actual_hz} / {self.sample_rate_hz} Hz")
        else:
            self.lbl_diag_rate.setText("Rate: -- Hz")

        drops = self._link_stats.get("dropped_samples", 0)
        self.lbl_diag_drops.setText(f"Dropped: {drops}")
        self.lbl_diag_drops.setStyleSheet(warn_style if drops > 0 else base_style)

        crc = self._link_stats.get("checksum_errors", 0)
        self.lbl_diag_crc.setText(f"CRC Err: {crc}")
        self.lbl_diag_crc.setStyleSheet(warn_style if crc > 0 else base_style)

        if self._overrange_active:
            unit_sym, scale, _ = MAGNETIC_UNITS[self.display_unit_key]
            limit_val = SENSOR_FULL_SCALE_GAUSS * scale
            self.lbl_diag_range.setText(f"OVERRANGE (>±{limit_val:g} {unit_sym})")
            self.lbl_diag_range.setStyleSheet(warn_style)
        else:
            self.lbl_diag_range.setText("Range: OK")
            self.lbl_diag_range.setStyleSheet(base_style)

        if not self._hw_error_text:
            self.lbl_diag_hw.setText("HW: OK")
            self.lbl_diag_hw.setStyleSheet(base_style)

    # ------------------------------------------------------------------
    # Data Logging
    # ------------------------------------------------------------------

    def browse_log_file(self) -> None:
        if self.log_mode_ac.isChecked():
            suffix = ".bin"
            file_filter = "Binary Data (*.bin);;All Files (*)"
        else:
            suffix = ".csv"
            file_filter = "CSV Data (*.csv);;All Files (*)"

        os.makedirs(self.log_directory, exist_ok=True)
        default_path = os.path.join(self.log_directory, self.log_file_edit.text() + suffix)

        filepath, _ = QFileDialog.getSaveFileName(
            self, "Select Log Folder & Base Name", default_path, file_filter
        )
        if filepath:
            chosen_dir, chosen_name = os.path.split(filepath)
            self.log_directory = os.path.abspath(chosen_dir)
            base_name = os.path.splitext(chosen_name)[0]
            self.log_file_edit.setText(base_name)
            self.log_file_edit.setToolTip(f"Target folder: {self.log_directory}")

    def toggle_logging(self) -> None:
        if self._stopping_log:
            return

        if not self.is_logging:
            base_name = self.log_file_edit.text().strip()
            if not base_name:
                self.statusBar().showMessage("Error: Log base name cannot be empty.", 5000)
                return

            if self.log_mode_ac.isChecked():
                self.log_mode = "ac"
                ext = ".bin"
            else:
                self.log_mode = "dc"
                ext = ".csv"

            target_path = build_session_filepath(
                directory=self.log_directory,
                base_name=base_name,
                extension=ext,
                add_timestamp=self.chk_log_timestamp.isChecked(),
            )

            self.log_queue = Queue()
            self.log_thread = DataLoggerThread(
                data_queue=self.log_queue,
                filepath=target_path,
                mode=self.log_mode,
                sample_rate_hz=float(self.sample_rate_hz),
                dc_rate_hz=self.dc_averager.effective_rate_hz,
                port=self._current_port,
                device_info=self._device_info_text,
                notes=self.log_notes_edit.text(),
                parent=self,
            )
            self._last_meta_path = self.log_thread.meta_filepath
            self.log_thread.loggingError.connect(
                lambda msg: self.statusBar().showMessage(f"Log Error: {msg}", 8000)
            )
            self.log_thread.loggingStats.connect(self._on_logging_stats)
            self.log_thread.sessionStarted.connect(
                lambda p: self.statusBar().showMessage(f"Logging to: {p}", 6000)
            )
            self.log_thread.finished.connect(self.on_logging_finished)

            self.is_logging = True
            self._stopping_log = False
            self.log_thread.start()

            self.log_start_button.setText("Stop Logging")
            self.log_start_button.setStyleSheet("background-color: #d9534f; color: white; font-weight: bold;")
            self.log_file_edit.setEnabled(False)
            self.log_browse_button.setEnabled(False)
            self.log_notes_edit.setEnabled(False)
            self.chk_log_timestamp.setEnabled(False)
            self.log_mode_ac.setEnabled(False)
            self.log_mode_dc.setEnabled(False)
            self.lbl_diag_log.setText(f"Log: REC ({self.log_mode.upper()})")
        else:
            self._stopping_log = True
            self.log_start_button.setEnabled(False)
            self.log_start_button.setText("Flushing...")
            if self.log_thread is not None:
                self.log_thread.stop()

    def _on_logging_stats(self, total_samples: int, segments: int) -> None:
        if self.is_logging:
            self.lbl_diag_log.setText(f"Log: {total_samples:,} smp (#{segments})")

    def on_logging_finished(self) -> None:
        self.is_logging = False
        self._stopping_log = False
        self.log_thread = None
        self.log_queue = None

        self.log_start_button.setText("Start Logging")
        self.log_start_button.setStyleSheet("")
        self.log_start_button.setEnabled(self.connected)
        self.log_file_edit.setEnabled(True)
        self.log_browse_button.setEnabled(True)
        self.log_notes_edit.setEnabled(True)
        self.chk_log_timestamp.setEnabled(True)
        self.log_mode_ac.setEnabled(True)
        self.log_mode_dc.setEnabled(True)
        self.lbl_diag_log.setText("Log: Idle")

        if self._last_meta_path and os.path.exists(self._last_meta_path):
            self.log_viewer_tab.set_last_recorded_file(self._last_meta_path)

        self.statusBar().showMessage("Logging stopped and flushed safely.", 5000)

    # ------------------------------------------------------------------
    # Right-Click UI Theme & Stylesheet Menu
    # ------------------------------------------------------------------

    def show_style_context_menu(self, position) -> None:
        context_menu = QMenu(self)

        theme_group = QActionGroup(context_menu)
        theme_group.setExclusive(True)

        theme_entries = [
            ("UI Theme: System (Fusion)", APP_THEME_SYSTEM),
            ("UI Theme: Dark", APP_THEME_DARK),
            ("UI Theme: Light", APP_THEME_LIGHT),
        ]
        for label, mode in theme_entries:
            act = context_menu.addAction(label)
            act.setCheckable(True)
            act.setChecked(not self.current_stylesheet_path and self.app_theme_mode == mode)
            theme_group.addAction(act)
            act.triggered.connect(lambda checked, m=mode: self.set_app_theme(m))

        context_menu.addSeparator()

        load_custom_action = context_menu.addAction("Load Custom .css...")
        load_custom_action.triggered.connect(self.load_custom_style_file)

        design_dir = resource_path("design")
        if os.path.isdir(design_dir):
            css_files = [f for f in os.listdir(design_dir) if f.lower().endswith(".css")]
            if css_files:
                context_menu.addSeparator()
                for filename in sorted(css_files):
                    style_name = os.path.splitext(filename)[0].replace("_", " ").capitalize()
                    full_path = os.path.join(design_dir, filename)
                    action = context_menu.addAction(f"CSS: {style_name}")
                    action.setCheckable(True)
                    action.setChecked(self.current_stylesheet_path == full_path)
                    action.triggered.connect(
                        lambda checked, path=full_path: self.load_stylesheet(path)
                    )

        context_menu.exec(self.mapToGlobal(position))

    def load_custom_style_file(self) -> None:
        filepath, _ = QFileDialog.getOpenFileName(
            self, "Load Stylesheet", "", "Stylesheet Files (*.css *.qss);;All Files (*.*)"
        )
        if filepath:
            self.load_stylesheet(filepath)

    def load_stylesheet(self, file_path: str, save: bool = True) -> None:
        if not file_path:
            self.set_app_theme(APP_THEME_SYSTEM, save=save)
            return

        css_file = QFile(file_path)
        if not css_file.open(QFile.OpenModeFlag.ReadOnly | QFile.OpenModeFlag.Text):
            self.statusBar().showMessage(f"Error: Cannot open style file {file_path}", 5000)
            return
        stream = QTextStream(css_file)
        self.setStyleSheet(stream.readAll())
        css_file.close()
        self.current_stylesheet_path = file_path
        if save:
            self.save_settings()

    def closeEvent(self, event) -> None:
        self.statusBar().showMessage("Closing application, please wait...")
        self.save_settings()

        self.ac_time_plot_timer.stop()
        self.ac_fft_plot_timer.stop()
        self.dc_plot_timer.stop()
        self.diag_timer.stop()

        if self.log_thread is not None and self.log_thread.isRunning():
            self.log_thread.stop()
            self.log_thread.wait(3000)

        if self.sensor_worker is not None and self.sensor_worker.isRunning():
            self.sensor_worker.stop()
            self.sensor_worker.wait(2500)

        event.accept()
