import sys
import os
import serial.tools.list_ports
import numpy as np
from collections import deque
from scipy.fft import fft, fftfreq
from scipy.signal import windows
import math
import time
from queue import Queue  # OPRAVA: Chybějící import

from PyQt6.QtWidgets import (
    QApplication, QMainWindow, QWidget, QVBoxLayout, QHBoxLayout,
    QPushButton, QComboBox, QLabel, QGridLayout, QCheckBox, QGroupBox,
    QFormLayout, QTabWidget, QSpacerItem, QSizePolicy, QStyleFactory,
    QSpinBox, QRadioButton, QLineEdit, QFileDialog, QMenu
)
from PyQt6.QtCore import QTimer, Qt, QSettings, QSize, QFile, QTextStream
from PyQt6.QtGui import QFont, QPalette, QColor, QIcon

import pyqtgraph as pg

# Import třídy senzoru z lokálního souboru
try:
    from sensor_ac import SensorThread
except ImportError:
    print("ERROR: File 'sensor_ac.py' not found.")
    sys.exit(1)

# Import třídy pro logování
try:
    from logging_thread import LoggingThread
except ImportError:
    print("ERROR: File 'logging_thread.py' not found.")
    sys.exit(1)

# --- Konfigurace pro AC Režim ---
# AC_SAMPLE_RATE = 1000.0
AC_SAMPLE_RATE = 250.0
# Velikost bufferu musí být VĚTŠÍ než největší FFT okno (4096)
AC_BUFFER_MAX_SEC = 5  # 5 sekund = 5000 vzorků
AC_BUFFER_SIZE = int(AC_BUFFER_MAX_SEC * AC_SAMPLE_RATE)
# Velikost okna pro vykreslení časového grafu (nezávisle na bufferu)
AC_TIME_PLOT_SEC = 2
AC_TIME_PLOT_UPDATE_MS = 100  # Jak často překreslit časový graf (10 Hz)
AC_FFT_UPDATE_INTERVAL_MS = 500  # Jak často počítat FFT (2 Hz)
AC_FFT_SMOOTHING_FACTOR = 0.3

# --- Konfigurace pro DC Režim ---
DC_TARGET_RATE = 10.0
DC_DEFAULT_TIME_WINDOW_SEC = 60
DC_UPDATE_INTERVAL_MS = int(1000 / DC_TARGET_RATE)

# --- Obecné ---
GAUSS_CONVERSION_FACTOR = 10000.0
OUTLIER_THRESHOLD_GAUSS = 10.0


def resource_path(relative_path):
    """ Získá absolutní cestu k zdroji, funguje pro dev i pro PyInstaller """
    try:
        base_path = sys._MEIPASS
    except Exception:
        base_path = os.path.abspath(".")

    return os.path.join(base_path, relative_path)


class MainWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("SENSYS AC/DC Magnetic Field Analyzer (Software-transform)")
        self.setWindowIcon(QIcon(resource_path(os.path.join("img", "icon.ico"))))
        self.resize(1100, 850)

        self.sensor_thread = None
        self.connected = False
        self.samples_last_sec = 0

        # --- Logika pro logování ---
        self.log_thread = None
        self.log_queue = None
        self.is_logging = False

        # --- Logika pro styly ---
        self.current_stylesheet_path = ""  # Pro ukládání cesty k CSS
        self.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.customContextMenuRequested.connect(self.show_style_context_menu)

        # --- AC Buffery ---
        # Velký buffer (5000) pro analýzu
        self.ac_data_time = deque(maxlen=AC_BUFFER_SIZE)
        self.ac_data_x = deque(maxlen=AC_BUFFER_SIZE)
        self.ac_data_y = deque(maxlen=AC_BUFFER_SIZE)
        self.ac_data_z = deque(maxlen=AC_BUFFER_SIZE)
        self.ac_data_b = deque(maxlen=AC_BUFFER_SIZE)

        # --- Dynamické FFT Okno ---
        self.ac_fft_window_size = 1024  # Výchozí
        self.ac_fft_window = windows.hann(self.ac_fft_window_size)
        self.ac_avg_fft_data = None

        # --- DC Buffery ---
        self.dc_avg_pool_x = []
        self.dc_avg_pool_y = []
        self.dc_avg_pool_z = []
        self.dc_time_window_size = DC_DEFAULT_TIME_WINDOW_SEC * int(DC_TARGET_RATE)
        self.dc_plot_time = deque(maxlen=self.dc_time_window_size)
        self.dc_plot_x = deque(maxlen=self.dc_time_window_size)
        self.dc_plot_y = deque(maxlen=self.dc_time_window_size)
        self.dc_plot_z = deque(maxlen=self.dc_time_window_size)
        self.dc_plot_b = deque(maxlen=self.dc_time_window_size)
        self.dc_last_bx = 0.0
        self.dc_last_by = 0.0
        self.dc_last_bz = 0.0
        self.dc_last_b = 0.0

        # --- Timery ---
        self.ac_time_plot_timer = QTimer(self)
        self.ac_time_plot_timer.setInterval(AC_TIME_PLOT_UPDATE_MS)  # Pevná hodnota
        self.ac_time_plot_timer.timeout.connect(self.update_ac_time_plot)

        self.ac_fft_plot_timer = QTimer(self)
        self.ac_fft_plot_timer.setInterval(AC_FFT_UPDATE_INTERVAL_MS)  # Pevná hodnota
        self.ac_fft_plot_timer.timeout.connect(self.update_ac_fft_plot)

        self.dc_plot_timer = QTimer(self)
        self.dc_plot_timer.setInterval(DC_UPDATE_INTERVAL_MS)
        self.dc_plot_timer.timeout.connect(self.update_dc_tab)

        self.status_print_timer = QTimer(self)
        self.status_print_timer.setInterval(1000)
        self.status_print_timer.timeout.connect(self.print_status)

        self.init_ui()
        self.populate_com_ports()
        self.load_settings()

        self.apply_theme()

        if self.chk_auto_connect.isChecked():
            QTimer.singleShot(100, self.toggle_connection)

    def init_ui(self):
        """Vytvoří uživatelské rozhraní."""
        main_widget = QWidget()
        main_layout = QVBoxLayout(main_widget)

        # --- Horní ovládací panel ---
        top_control_layout = QHBoxLayout()

        # Connection Settings
        connection_group = QGroupBox("Connection Settings")
        connection_layout = QFormLayout()
        com_layout = QHBoxLayout()
        self.com_combo = QComboBox()
        self.com_combo.setFixedWidth(100)
        self.refresh_ports_button = QPushButton("Refresh")
        self.refresh_ports_button.setFixedWidth(80)
        self.refresh_ports_button.clicked.connect(self.populate_com_ports)
        com_layout.addWidget(self.com_combo)
        com_layout.addWidget(self.refresh_ports_button)
        connect_layout = QHBoxLayout()
        self.connect_button = QPushButton("Connect")
        self.chk_auto_connect = QCheckBox("Auto-connect")
        connect_layout.addWidget(self.connect_button)
        connect_layout.addWidget(self.chk_auto_connect)
        connection_layout.addRow("COM Port:", com_layout)
        connection_layout.addRow(connect_layout)
        connection_group.setLayout(connection_layout)
        top_control_layout.addWidget(connection_group)

        # Display Settings
        display_group = QGroupBox("Display Settings")
        display_layout = QFormLayout()

        theme_layout = QHBoxLayout()
        theme_layout.addWidget(QLabel("Graph Theme:"))
        self.radio_dark = QRadioButton("Dark")
        self.radio_light = QRadioButton("Light")
        theme_layout.addWidget(self.radio_dark)
        theme_layout.addWidget(self.radio_light)
        self.radio_dark.toggled.connect(self.apply_theme)
        display_layout.addRow(theme_layout)

        # Nastavení FFT Okna
        self.fft_window_combo = QComboBox()
        self.fft_window_combo.addItems(["1024 (Standard, ~1.0 Hz Res)", "2048 (High Res, ~0.5 Hz Res)", "4096 (Very High Res, ~0.25 Hz Res)"])
        self.fft_window_combo.currentTextChanged.connect(self.on_fft_window_changed)
        display_layout.addRow("FFT Window Size:", self.fft_window_combo)

        # Nastavení FFT X-Axis Zoom
        self.fft_x_range_combo = QComboBox()
        self.fft_x_range_combo.addItems(["Full (0-500 Hz)", "Low (0-50 Hz)", "Mains (40-60 Hz)", "Mid (50-200 Hz)", "High (200-500 Hz)"])
        self.fft_x_range_combo.currentTextChanged.connect(self.on_fft_x_range_changed)
        display_layout.addRow("FFT X-Axis Range:", self.fft_x_range_combo)

        display_group.setLayout(display_layout)
        top_control_layout.addWidget(display_group)

        # Data Logging
        logging_group = QGroupBox("Data Logging")
        logging_layout = QFormLayout()
        file_layout = QHBoxLayout()
        self.log_file_edit = QLineEdit("sensys_data")
        self.log_browse_button = QPushButton("Browse...")
        self.log_browse_button.clicked.connect(self.browse_log_file)
        file_layout.addWidget(self.log_file_edit)
        file_layout.addWidget(self.log_browse_button)
        logging_layout.addRow("File Name:", file_layout)
        self.log_mode_dc = QRadioButton("Log DC (10 Hz, .csv)")
        self.log_mode_ac = QRadioButton("Log AC (1000 Hz, .bin)")
        self.log_mode_dc.setChecked(True)
        logging_layout.addRow("Mode:", self.log_mode_dc)
        logging_layout.addRow("", self.log_mode_ac)
        self.log_start_button = QPushButton("Start Logging")
        self.log_start_button.clicked.connect(self.toggle_logging)
        self.log_start_button.setEnabled(False)
        logging_layout.addRow(self.log_start_button)
        logging_group.setLayout(logging_layout)
        top_control_layout.addWidget(logging_group)

        top_control_layout.addStretch()
        main_layout.addLayout(top_control_layout)

        self.connect_button.clicked.connect(self.toggle_connection)

        # --- Záložky (Tabs) ---
        self.tabs = QTabWidget()
        self.ac_tab = QWidget()
        self.dc_tab = QWidget()

        self.tabs.addTab(self.ac_tab, "AC Analyzer (1000 Hz)")
        self.tabs.addTab(self.dc_tab, "DC Monitor (10 Hz)")

        self.init_ac_tab()
        self.init_dc_tab()

        main_layout.addWidget(self.tabs)
        self.setCentralWidget(main_widget)
        self.statusBar().showMessage("Ready.")

    def init_ac_tab(self):
        """Vytvoří obsah pro AC záložku."""
        layout = QGridLayout(self.ac_tab)

        self.plot_ac_time = pg.PlotWidget()
        self.plot_ac_time.setTitle(f"AC Time-Domain (last {AC_TIME_PLOT_SEC}s)")
        self.plot_ac_time.setLabel('left', 'Magnetic Induction (Gauss)')
        self.plot_ac_time.setLabel('bottom', 'Time (s)')
        self.plot_ac_time.showGrid(x=True, y=True)
        self.curve_ac_time_x = self.plot_ac_time.plot(pen='r', name='Bx')
        self.curve_ac_time_y = self.plot_ac_time.plot(pen='g', name='By')
        self.curve_ac_time_z = self.plot_ac_time.plot(pen='b', name='Bz')
        self.curve_ac_time_b = self.plot_ac_time.plot(pen=pg.mkPen('m', width=2), name='B')
        layout.addWidget(self.plot_ac_time, 0, 0)

        time_chk_layout = QHBoxLayout()
        self.chk_ac_time_x = QCheckBox("Bx")
        self.chk_ac_time_x.setChecked(True)
        self.chk_ac_time_y = QCheckBox("By")
        self.chk_ac_time_y.setChecked(True)
        self.chk_ac_time_z = QCheckBox("Bz")
        self.chk_ac_time_z.setChecked(True)
        self.chk_ac_time_b = QCheckBox("B (Total)")
        self.chk_ac_time_b.setChecked(False)
        time_chk_layout.addStretch()
        time_chk_layout.addWidget(QLabel("Show in time plot:"))
        time_chk_layout.addWidget(self.chk_ac_time_x)
        time_chk_layout.addWidget(self.chk_ac_time_y)
        time_chk_layout.addWidget(self.chk_ac_time_z)
        time_chk_layout.addWidget(self.chk_ac_time_b)
        time_chk_layout.addStretch()
        self.chk_ac_time_x.stateChanged.connect(self.update_ac_time_plot_visibility)
        self.chk_ac_time_y.stateChanged.connect(self.update_ac_time_plot_visibility)
        self.chk_ac_time_z.stateChanged.connect(self.update_ac_time_plot_visibility)
        self.chk_ac_time_b.stateChanged.connect(self.update_ac_time_plot_visibility)
        layout.addLayout(time_chk_layout, 1, 0)

        self.plot_ac_fft = pg.PlotWidget()
        self.plot_ac_fft.setTitle("Frequency Spectrum (FFT)")  # Titulek se nastaví v update
        self.plot_ac_fft.setLabel('left', 'Amplitude (Gauss)')
        self.plot_ac_fft.setLabel('bottom', 'Frequency (Hz)')
        self.plot_ac_fft.showGrid(x=True, y=True)
        self.plot_ac_fft.setLogMode(x=False, y=True)
        self.curve_ac_fft_x = self.plot_ac_fft.plot(pen='r', name='FFT(Bx)')
        layout.addWidget(self.plot_ac_fft, 2, 0)

        fft_control_layout = QHBoxLayout()
        self.ac_fft_source_combo = QComboBox()
        self.ac_fft_source_combo.addItems(["Bx", "By", "Bz"])
        self.ac_fft_source_combo.currentTextChanged.connect(self.on_ac_fft_source_changed)
        fft_control_layout.addStretch()
        fft_control_layout.addWidget(QLabel("FFT Source:"))
        fft_control_layout.addWidget(self.ac_fft_source_combo)
        fft_control_layout.addStretch()
        layout.addLayout(fft_control_layout, 3, 0)

        self.update_ac_time_plot_visibility()

    def init_dc_tab(self):
        """Vytvoří obsah pro DC záložku."""
        layout = QVBoxLayout(self.dc_tab)

        value_layout = QGridLayout()
        font = QFont("Arial", 24, QFont.Weight.Bold)

        self.label_dc_bx_val = QLabel("---")
        self.label_dc_bx_val.setFont(font)
        self.label_dc_bx_val.setStyleSheet("color: red;")
        self.label_dc_bx_val.setAlignment(Qt.AlignmentFlag.AlignCenter)

        self.label_dc_by_val = QLabel("---")
        self.label_dc_by_val.setFont(font)
        self.label_dc_by_val.setStyleSheet("color: green;")
        self.label_dc_by_val.setAlignment(Qt.AlignmentFlag.AlignCenter)

        self.label_dc_bz_val = QLabel("---")
        self.label_dc_bz_val.setFont(font)
        self.label_dc_bz_val.setStyleSheet("color: blue;")
        self.label_dc_bz_val.setAlignment(Qt.AlignmentFlag.AlignCenter)

        self.label_dc_b_val = QLabel("---")
        self.label_dc_b_val.setFont(font)
        self.label_dc_b_val.setStyleSheet("color: magenta;")  # Pevně purpurová
        self.label_dc_b_val.setAlignment(Qt.AlignmentFlag.AlignCenter)

        value_layout.addWidget(QLabel("Bx (Gauss)"), 0, 0, alignment=Qt.AlignmentFlag.AlignCenter)
        value_layout.addWidget(QLabel("By (Gauss)"), 0, 1, alignment=Qt.AlignmentFlag.AlignCenter)
        value_layout.addWidget(QLabel("Bz (Gauss)"), 0, 2, alignment=Qt.AlignmentFlag.AlignCenter)
        value_layout.addWidget(QLabel("B (Gauss)"), 0, 3, alignment=Qt.AlignmentFlag.AlignCenter)
        value_layout.addWidget(self.label_dc_bx_val, 1, 0)
        value_layout.addWidget(self.label_dc_by_val, 1, 1)
        value_layout.addWidget(self.label_dc_bz_val, 1, 2)
        value_layout.addWidget(self.label_dc_b_val, 1, 3)

        layout.addLayout(value_layout)

        layout.addSpacerItem(QSpacerItem(20, 10, QSizePolicy.Policy.Minimum, QSizePolicy.Policy.Fixed))

        self.plot_dc_time = pg.PlotWidget()
        self.plot_dc_time.setLabel('left', 'Magnetic Induction (Gauss)')
        self.plot_dc_time.setLabel('bottom', 'Time (s)')
        self.plot_dc_time.showGrid(x=True, y=True)
        self.plot_dc_time.setMinimumSize(QSize(0, 200))
        self.plot_dc_time.setMouseEnabled(x=False, y=True)

        self.curve_dc_time_x = self.plot_dc_time.plot(pen='r', name='Bx')
        self.curve_dc_time_y = self.plot_dc_time.plot(pen='g', name='By')
        self.curve_dc_time_z = self.plot_dc_time.plot(pen='b', name='Bz')
        self.curve_dc_time_b = self.plot_dc_time.plot(pen=pg.mkPen('m', width=2), name='B')

        layout.addWidget(self.plot_dc_time)

        dc_control_layout = QHBoxLayout()

        self.chk_dc_x = QCheckBox("Bx")
        self.chk_dc_x.setChecked(True)
        self.chk_dc_y = QCheckBox("By")
        self.chk_dc_y.setChecked(True)
        self.chk_dc_z = QCheckBox("Bz")
        self.chk_dc_z.setChecked(True)
        self.chk_dc_b = QCheckBox("B (Total)")
        self.chk_dc_b.setChecked(True)

        dc_control_layout.addStretch()
        dc_control_layout.addWidget(QLabel("Show in DC plot:"))
        dc_control_layout.addWidget(self.chk_dc_x)
        dc_control_layout.addWidget(self.chk_dc_y)
        dc_control_layout.addWidget(self.chk_dc_z)
        dc_control_layout.addWidget(self.chk_dc_b)
        dc_control_layout.addSpacing(20)

        dc_control_layout.addWidget(QLabel("Time Window (s):"))
        self.dc_time_window_spinbox = QSpinBox()
        self.dc_time_window_spinbox.setMinimum(10)
        self.dc_time_window_spinbox.setMaximum(300)
        self.dc_time_window_spinbox.setValue(DC_DEFAULT_TIME_WINDOW_SEC)
        self.dc_time_window_spinbox.setSuffix(" s")
        self.dc_time_window_spinbox.valueChanged.connect(self.update_dc_x_range_and_buffer)
        dc_control_layout.addWidget(self.dc_time_window_spinbox)
        dc_control_layout.addStretch()

        self.chk_dc_x.stateChanged.connect(self.update_dc_plot_visibility)
        self.chk_dc_y.stateChanged.connect(self.update_dc_plot_visibility)
        self.chk_dc_z.stateChanged.connect(self.update_dc_plot_visibility)
        self.chk_dc_b.stateChanged.connect(self.update_dc_plot_visibility)

        layout.addLayout(dc_control_layout)
        self.update_dc_plot_visibility()
        self.update_dc_x_range_and_buffer()

    def apply_theme(self):
        """Aplikuje zvolený motiv (světlý/tmavý) na grafy."""
        if self.radio_light.isChecked():
            bg_color = 'w'  # Bílá
        else:
            bg_color = 'k'  # Černá

        self.plot_ac_time.setBackground(bg_color)
        self.plot_ac_fft.setBackground(bg_color)
        self.plot_dc_time.setBackground(bg_color)

        self.update_ac_time_plot()
        self.update_ac_fft_plot()
        self.update_dc_tab()

    def populate_com_ports(self):
        current_port = self.com_combo.currentText()
        self.com_combo.clear()
        ports = serial.tools.list_ports.comports()
        for port in ports:
            self.com_combo.addItem(port.device)
        index = self.com_combo.findText(current_port)
        if index != -1:
            self.com_combo.setCurrentIndex(index)

    def load_settings(self):
        settings = QSettings("MySensorApp", "AC_DC_Analyzer")
        last_port = settings.value("last_com_port", "")
        if last_port:
            index = self.com_combo.findText(last_port)
            if index != -1:
                self.com_combo.setCurrentIndex(index)
        auto_connect = settings.value("auto_connect", False, type=bool)
        self.chk_auto_connect.setChecked(auto_connect)
        theme = settings.value("theme", "dark")
        if theme == "light":
            self.radio_light.setChecked(True)
        else:
            self.radio_dark.setChecked(True)
        dc_window = settings.value("dc_time_window", DC_DEFAULT_TIME_WINDOW_SEC, type=int)
        self.dc_time_window_spinbox.setValue(dc_window)
        self.update_dc_x_range_and_buffer(dc_window)
        log_file = settings.value("log_file", "sensys_data")
        self.log_file_edit.setText(log_file)
        log_mode = settings.value("log_mode", "dc")
        if log_mode == "ac":
            self.log_mode_ac.setChecked(True)
        else:
            self.log_mode_dc.setChecked(True)
        fft_window_index = settings.value("fft_window_index", 0, type=int)
        self.fft_window_combo.setCurrentIndex(fft_window_index)
        self.on_fft_window_changed()
        fft_x_range_index = settings.value("fft_x_range_index", 0, type=int)
        self.fft_x_range_combo.setCurrentIndex(fft_x_range_index)

        # Načtení stylu CSS
        stylesheet_path = settings.value("stylesheet_path", "")
        if stylesheet_path and os.path.exists(stylesheet_path):
            self.load_stylesheet(stylesheet_path)

    def save_settings(self):
        settings = QSettings("MySensorApp", "AC_DC_Analyzer")
        settings.setValue("last_com_port", self.com_combo.currentText())
        settings.setValue("auto_connect", self.chk_auto_connect.isChecked())
        settings.setValue("theme", "light" if self.radio_light.isChecked() else "dark")
        settings.setValue("dc_time_window", self.dc_time_window_spinbox.value())
        settings.setValue("log_file", self.log_file_edit.text())
        settings.setValue("log_mode", "ac" if self.log_mode_ac.isChecked() else "dc")
        settings.setValue("fft_window_index", self.fft_window_combo.currentIndex())
        settings.setValue("fft_x_range_index", self.fft_x_range_combo.currentIndex())
        # Uložení stylu CSS
        settings.setValue("stylesheet_path", self.current_stylesheet_path)

    def toggle_connection(self):
        """Připojí nebo odpojí senzor."""
        if not self.connected:
            port = self.com_combo.currentText()
            if not port:
                self.statusBar().showMessage("Error: No COM port selected.", 5000)
                return

            self.save_settings()

            self.sensor_thread = SensorThread(port, self)
            self.sensor_thread.newDataBatch.connect(self.on_new_data)
            self.sensor_thread.statusMessage.connect(self.statusBar().showMessage)
            self.sensor_thread.connectionError.connect(self.on_connection_error)
            self.sensor_thread.finished.connect(self.on_connection_error)

            self.sensor_thread.start()

            # Spustit VŠECHNY timery s pevnými hodnotami
            self.ac_time_plot_timer.start(AC_TIME_PLOT_UPDATE_MS)
            self.ac_fft_plot_timer.start(AC_FFT_UPDATE_INTERVAL_MS)

            self.dc_plot_timer.start()
            self.status_print_timer.start()
            self.samples_last_sec = 0

            self.connect_button.setText("Disconnect")
            self.com_combo.setEnabled(False)
            self.refresh_ports_button.setEnabled(False)
            self.log_start_button.setEnabled(True)

            self.connected = True
        else:
            if self.is_logging:
                self.toggle_logging()

            if self.sensor_thread:
                self.sensor_thread.stop()

            self.ac_time_plot_timer.stop()
            self.ac_fft_plot_timer.stop()
            self.dc_plot_timer.stop()
            self.status_print_timer.stop()

            self.connect_button.setText("Connect")
            self.com_combo.setEnabled(True)
            self.refresh_ports_button.setEnabled(True)
            self.log_start_button.setEnabled(False)

            self.connected = False
            self.ac_avg_fft_data = None

    def browse_log_file(self):
        """Otevře dialog pro výběr souboru."""
        if self.log_mode_ac.isChecked():
            default_suffix = ".bin"
            file_filter = "Binary Data (*.bin);;All Files (*)"
        else:
            default_suffix = ".csv"
            file_filter = "CSV Data (*.csv);;All Files (*)"

        data_dir = os.path.join(os.getcwd(), "data")
        os.makedirs(data_dir, exist_ok=True)

        default_name = os.path.join(data_dir, self.log_file_edit.text() + default_suffix)

        filepath, _ = QFileDialog.getSaveFileName(
            self,
            "Save Log File",
            default_name,
            file_filter
        )

        if filepath:
            dirname, basename = os.path.split(filepath)
            self.log_file_edit.setText(basename.split('.')[0])

    def toggle_logging(self):
        """Spustí nebo zastaví logovací vlákno."""
        if not self.is_logging:
            # --- Spuštění logování ---
            filename_base = self.log_file_edit.text()
            if not filename_base:
                self.statusBar().showMessage("Error: Log file name cannot be empty.", 5000)
                return

            if self.log_mode_ac.isChecked():
                self.log_mode = 'ac'
                filename = filename_base + ".bin"
            else:
                self.log_mode = 'dc'
                filename = filename_base + ".csv"

            data_dir = os.path.join(os.getcwd(), "data")
            full_filepath = os.path.join(data_dir, filename)

            self.log_queue = Queue()  # OPRAVA: Použití importované Queue
            self.log_thread = LoggingThread(self.log_queue, full_filepath, self.log_mode, self)
            self.log_thread.loggingError.connect(
                lambda msg: self.statusBar().showMessage(f"Log Error: {msg}", 5000)
            )
            self.log_thread.finished.connect(self.on_logging_finished)

            self.log_thread.start()
            self.is_logging = True

            self.log_start_button.setText("Stop Logging")
            self.log_start_button.setStyleSheet("background-color: #FF8888;")
            self.log_file_edit.setEnabled(False)
            self.log_browse_button.setEnabled(False)
            self.log_mode_ac.setEnabled(False)
            self.log_mode_dc.setEnabled(False)
            self.statusBar().showMessage(f"Logging started to {full_filepath} (Mode: {self.log_mode.upper()})", 5000)

        else:
            # --- Zastavení logování ---
            if self.log_thread:
                self.log_thread.stop()

    def on_logging_finished(self):
        """Slot, který se zavolá po bezpečném ukončení logovacího vlákna."""
        self.is_logging = False
        self.log_thread = None
        self.log_queue = None

        self.log_start_button.setText("Start Logging")
        self.log_start_button.setStyleSheet("")
        self.log_file_edit.setEnabled(True)
        self.log_browse_button.setEnabled(True)
        self.log_mode_ac.setEnabled(True)
        self.log_mode_dc.setEnabled(True)
        self.statusBar().showMessage("Logging stopped.", 5000)

    def on_new_data(self, data_batch):
        """
        Slot pro příjem nových 1000Hz dat.
        Rozděluje data do AC bufferů (pro rychlé zobrazení)
        a DC průměrovacích "poolů".
        """
        self.samples_last_sec += len(data_batch)

        ac_log_batch = []

        for ts, bx_tesla, by_tesla, bz_tesla in data_batch:

            bx_gauss = bx_tesla * GAUSS_CONVERSION_FACTOR
            by_gauss = by_tesla * GAUSS_CONVERSION_FACTOR
            bz_gauss = bz_tesla * GAUSS_CONVERSION_FACTOR

            if not (abs(bx_gauss) < OUTLIER_THRESHOLD_GAUSS and
                    abs(by_gauss) < OUTLIER_THRESHOLD_GAUSS and
                    abs(bz_gauss) < OUTLIER_THRESHOLD_GAUSS and
                    math.isfinite(bx_gauss) and
                    math.isfinite(by_gauss) and
                    math.isfinite(bz_gauss)):
                continue

            b_gauss = math.sqrt(bx_gauss ** 2 + by_gauss ** 2 + bz_gauss ** 2)
            timestamp_sec = ts / 1_000_000.0

            # 1. Plnění AC bufferů (rychlých)
            self.ac_data_time.append(timestamp_sec)
            self.ac_data_x.append(bx_gauss)
            self.ac_data_y.append(by_gauss)
            self.ac_data_z.append(bz_gauss)
            self.ac_data_b.append(b_gauss)

            # 2. Plnění DC průměrovacích poolů
            self.dc_avg_pool_x.append(bx_gauss)
            self.dc_avg_pool_y.append(by_gauss)
            self.dc_avg_pool_z.append(bz_gauss)

            # 3. Příprava dat pro AC logování (pokud běží)
            if self.is_logging and self.log_mode == 'ac':
                ac_log_batch.append((ts, bx_gauss, by_gauss, bz_gauss, b_gauss))

        # 4. Odeslání AC logovací dávky do fronty (pokud logujeme AC)
        if self.is_logging and self.log_mode == 'ac' and ac_log_batch:
            self.log_queue.put(ac_log_batch)

    # --- AC Režim - Funkce pro Update ---

    def on_fft_window_changed(self):
        """Slot pro změnu velikosti FFT okna."""
        try:
            text = self.fft_window_combo.currentText()
            self.ac_fft_window_size = int(text.split(' ')[0])
            self.ac_fft_window = windows.hann(self.ac_fft_window_size)
            self.ac_avg_fft_data = None  # Reset průměru
            self.update_ac_fft_plot()  # Okamžitě překreslit
        except Exception as e:
            print(f"Error changing FFT window: {e}")

    def on_fft_x_range_changed(self):
        """Slot pro změnu X-ového rozsahu (zoom) FFT grafu."""
        text = self.fft_x_range_combo.currentText()
        if "Full" in text:
            self.plot_ac_fft.setXRange(0, AC_SAMPLE_RATE / 2)
        elif "Low" in text:
            self.plot_ac_fft.setXRange(0, 50)
        elif "Mains" in text:
            self.plot_ac_fft.setXRange(40, 60)
        elif "Mid" in text:
            self.plot_ac_fft.setXRange(50, 200)
        elif "High" in text:
            self.plot_ac_fft.setXRange(200, 500)

    def update_ac_time_plot_visibility(self):
        """Aktualizuje viditelnost křivek v AC časovém grafu."""
        self.curve_ac_time_x.setVisible(self.chk_ac_time_x.isChecked())
        self.curve_ac_time_y.setVisible(self.chk_ac_time_y.isChecked())
        self.curve_ac_time_z.setVisible(self.chk_ac_time_z.isChecked())
        self.curve_ac_time_b.setVisible(self.chk_ac_time_b.isChecked())

    def update_ac_time_plot(self):
        """Aktualizuje pouze AC časový graf (voláno rychle)."""
        if len(self.ac_data_x) < 2:
            return
        times = np.array(self.ac_data_time)
        times_rel = times - times[0]

        # Vykreslit pouze poslední 2 sekundy dat, i když je buffer větší
        plot_window_samples = int(AC_TIME_PLOT_SEC * AC_SAMPLE_RATE)
        start_idx = max(0, len(times_rel) - plot_window_samples)

        self.curve_ac_time_x.setData(times_rel[start_idx:], np.array(self.ac_data_x)[start_idx:])
        self.curve_ac_time_y.setData(times_rel[start_idx:], np.array(self.ac_data_y)[start_idx:])
        self.curve_ac_time_z.setData(times_rel[start_idx:], np.array(self.ac_data_z)[start_idx:])
        self.curve_ac_time_b.setData(times_rel[start_idx:], np.array(self.ac_data_b)[start_idx:])

        if times_rel.size > 0:
            last_time = times_rel[-1]
            start_time = max(0.0, last_time - AC_TIME_PLOT_SEC)
            self.plot_ac_time.setXRange(start_time, last_time)

        self.plot_ac_time.enableAutoRange(axis='y')

    def on_ac_fft_source_changed(self):
        self.ac_avg_fft_data = None
        self.update_ac_fft_plot()

    def update_ac_fft_plot(self):
        """Aktualizuje pouze FFT graf (voláno pomalu a průměrováno)."""
        source_text = self.ac_fft_source_combo.currentText()
        if source_text == "By":
            data_deque = self.ac_data_y
        elif source_text == "Bz":
            data_deque = self.ac_data_z
        else:
            data_deque = self.ac_data_x

        self.plot_ac_fft.setTitle(f"Frequency Spectrum ({source_text}, Window {self.ac_fft_window_size}, Averaged)")

        if len(data_deque) < self.ac_fft_window_size:
            return

        y_data = np.array(list(data_deque)[-self.ac_fft_window_size:])

        if not np.all(np.isfinite(y_data)):
            return

        y_data_ac = y_data - np.mean(y_data)
        y_windowed = y_data_ac * self.ac_fft_window

        yf = fft(y_windowed)
        xf = fftfreq(self.ac_fft_window_size, 1.0 / AC_SAMPLE_RATE)

        N_half = self.ac_fft_window_size // 2
        xf_half = xf[:N_half]
        y_amplitude = (2.0 / self.ac_fft_window_size) * np.abs(yf[:N_half])

        if self.ac_avg_fft_data is None or len(self.ac_avg_fft_data) != len(y_amplitude):
            self.ac_avg_fft_data = y_amplitude
        else:
            temp_avg = (self.ac_avg_fft_data * (1 - AC_FFT_SMOOTHING_FACTOR)) + \
                       (y_amplitude * AC_FFT_SMOOTHING_FACTOR)
            if np.all(np.isfinite(temp_avg)):
                self.ac_avg_fft_data = temp_avg
            else:
                self.ac_avg_fft_data = None
                return

        if self.ac_avg_fft_data is not None:
            self.curve_ac_fft_x.setData(xf_half, self.ac_avg_fft_data)

        # Aplikovat zoom
        self.on_fft_x_range_changed()
        self.plot_ac_fft.enableAutoRange(axis='y')

        # --- DC Režim - Funkce pro Update ---

    def update_dc_plot_visibility(self):
        """Viditelnost DC křivek."""
        self.curve_dc_time_x.setVisible(self.chk_dc_x.isChecked())
        self.curve_dc_time_y.setVisible(self.chk_dc_y.isChecked())
        self.curve_dc_time_z.setVisible(self.chk_dc_z.isChecked())
        self.curve_dc_time_b.setVisible(self.chk_dc_b.isChecked())

    def update_dc_x_range_and_buffer(self, value=None):
        """Aktualizuje časové okno a velikost bufferu pro DC graf."""
        if value is None:
            value = self.dc_time_window_spinbox.value()

        self.plot_dc_time.setTitle(f"DC Time-Domain (last {value}s, 10 Hz)")

        new_maxlen = value * int(DC_TARGET_RATE)

        self.dc_plot_time = deque(self.dc_plot_time, maxlen=new_maxlen)
        self.dc_plot_x = deque(self.dc_plot_x, maxlen=new_maxlen)
        self.dc_plot_y = deque(self.dc_plot_y, maxlen=new_maxlen)
        self.dc_plot_z = deque(self.dc_plot_z, maxlen=new_maxlen)
        self.dc_plot_b = deque(self.dc_plot_b, maxlen=new_maxlen)

        if self.dc_plot_timer.isActive():
            self.update_dc_tab()

    def update_dc_tab(self):
        """
        Aktualizuje celou DC záložku (voláno pomalu, 10x/s).
        Provádí softwarové průměrování 1000Hz dat.
        """

        if not self.dc_avg_pool_x:
            if not self.connected:
                self.label_dc_bx_val.setText("---")
                self.label_dc_by_val.setText("---")
                self.label_dc_bz_val.setText("---")
                self.label_dc_b_val.setText("---")
            return

        avg_x = np.mean(self.dc_avg_pool_x)
        avg_y = np.mean(self.dc_avg_pool_y)
        avg_z = np.mean(self.dc_avg_pool_z)

        if not (math.isfinite(avg_x) and math.isfinite(avg_y) and math.isfinite(avg_z)):
            self.dc_avg_pool_x.clear()
            self.dc_avg_pool_y.clear()
            self.dc_avg_pool_z.clear()
            return

        avg_b = math.sqrt(avg_x ** 2 + avg_y ** 2 + avg_z ** 2)

        self.dc_avg_pool_x.clear()
        self.dc_avg_pool_y.clear()
        self.dc_avg_pool_z.clear()

        self.dc_last_bx = avg_x
        self.dc_last_by = avg_y
        self.dc_last_bz = avg_z
        self.dc_last_b = avg_b

        # 1. Aktualizace labelů
        self.label_dc_bx_val.setText(f"{self.dc_last_bx:+.4f}")
        self.label_dc_by_val.setText(f"{self.dc_last_by:+.4f}")
        self.label_dc_bz_val.setText(f"{self.dc_last_bz:+.4f}")
        self.label_dc_b_val.setText(f"{self.dc_last_b:+.4f}")

        # 2. Přidání nových DC hodnot do grafu
        current_time = time.time()

        self.dc_plot_time.append(current_time)
        self.dc_plot_x.append(self.dc_last_bx)
        self.dc_plot_y.append(self.dc_last_by)
        self.dc_plot_z.append(self.dc_last_bz)
        self.dc_plot_b.append(self.dc_last_b)

        # 3. Odeslání DC dat do logovací fronty (pokud logujeme DC)
        if self.is_logging and self.log_mode == 'dc':
            dc_data_point = (current_time, avg_x, avg_y, avg_z, avg_b)
            self.log_queue.put(dc_data_point)

        # 4. Aktualizace grafu
        if len(self.dc_plot_time) < 2:
            return

        times = np.array(self.dc_plot_time)
        times_rel = times - times[0]

        dc_window_sec = self.dc_time_window_spinbox.value()
        start_idx = 0
        if times_rel.size > 0:
            cutoff_time = times_rel[-1] - dc_window_sec
            start_idx = np.searchsorted(times_rel, cutoff_time)

        self.curve_dc_time_x.setData(times_rel[start_idx:], np.array(self.dc_plot_x)[start_idx:])
        self.curve_dc_time_y.setData(times_rel[start_idx:], np.array(self.dc_plot_y)[start_idx:])
        self.curve_dc_time_z.setData(times_rel[start_idx:], np.array(self.dc_plot_z)[start_idx:])
        self.curve_dc_time_b.setData(times_rel[start_idx:], np.array(self.dc_plot_b)[start_idx:])

        if times_rel.size > 0:
            last_time = times_rel[-1]
            start_time = max(0.0, last_time - dc_window_sec)
            self.plot_dc_time.setXRange(start_time, last_time)

        self.plot_dc_time.enableAutoRange(axis='y')

    # --- Obecné funkce ---

    def print_status(self):
        """Tiskne stav do konzole."""
        now = time.strftime("%H:%M:%S")
        if self.connected:
            bx_val = self.dc_last_bx
            by_val = self.dc_last_by
            bz_val = self.dc_last_bz
            log_status = "Logging" if self.is_logging else "Not Logging"
            log_info = f"({self.log_mode.upper()})" if self.is_logging else ""

            status_msg = (
                f"[{now} | Status] Connected. "
                f"Samples/s received: {self.samples_last_sec}. "
                f"Log: {log_status} {log_info}. "
                f"Last DC (Gauss): Bx={bx_val:+.4f}, By={by_val:+.4f}, Bz={bz_val:+.4f}"
            )
            print(status_msg)
        else:
            print(f"[{now} | Status] Disconnected.")
        self.samples_last_sec = 0

    def on_connection_error(self, message=""):
        """Zpracuje chybu nebo ukončení vlákna."""
        if message:
            self.statusBar().showMessage(f"Error: {message}", 5000)

        if self.is_logging:
            self.toggle_logging()

        self.ac_time_plot_timer.stop()
        self.ac_fft_plot_timer.stop()
        self.dc_plot_timer.stop()
        self.status_print_timer.stop()

        self.connect_button.setText("Connect")
        self.com_combo.setEnabled(True)
        self.refresh_ports_button.setEnabled(True)
        self.log_start_button.setEnabled(False)

        self.connected = False
        self.sensor_thread = None
        self.ac_avg_fft_data = None

        self.label_dc_bx_val.setText("---")
        self.label_dc_by_val.setText("---")
        self.label_dc_bz_val.setText("---")
        self.label_dc_b_val.setText("---")

    def closeEvent(self, event):
        """Zajišťuje bezpečné ukončení vlákna a uložení nastavení."""
        self.statusBar().showMessage("Closing application, please wait...")
        self.save_settings()

        if self.is_logging:
            self.log_thread.stop()
            self.log_thread.wait(1000)

        if self.sensor_thread:
            self.sensor_thread.stop()
            self.sensor_thread.wait(2000)
        event.accept()

    # --- Nové funkce pro stylování ---

    def show_style_context_menu(self, position):
        """Zobrazí kontextové menu pro výběr stylu."""
        context_menu = QMenu(self)

        # 1. Výchozí styl (bez CSS)
        default_action = context_menu.addAction("Default (Fusion)")
        default_action.triggered.connect(lambda: self.load_stylesheet(""))

        context_menu.addSeparator()

        # 2. Hledání CSS souborů ve složce 'design'
        design_dir = resource_path("design")
        if os.path.exists(design_dir) and os.path.isdir(design_dir):
            for filename in os.listdir(design_dir):
                if filename.lower().endswith(".css"):
                    style_name = os.path.splitext(filename)[0].replace("_", " ").capitalize()
                    full_path = os.path.join(design_dir, filename)

                    action = context_menu.addAction(style_name)
                    # Použít lambda pro předání cesty k souboru
                    action.triggered.connect(lambda checked, path=full_path: self.load_stylesheet(path))
        else:
            no_css_action = context_menu.addAction("('design' folder not found)")
            no_css_action.setEnabled(False)

        context_menu.exec(self.mapToGlobal(position))

    def load_stylesheet(self, file_path):
        """Načte a aplikuje CSS soubor nebo resetuje styl."""
        if not file_path:
            # Reset na výchozí styl (Fusion)
            self.setStyleSheet("")
            self.current_stylesheet_path = ""
            print("Style reset to default (Fusion).")
        else:
            # Načtení CSS ze souboru
            css_file = QFile(file_path)
            if not css_file.open(QFile.OpenModeFlag.ReadOnly | QFile.OpenModeFlag.Text):
                self.statusBar().showMessage(f"Error: Cannot open style file {file_path}", 5000)
                return

            stream = QTextStream(css_file)
            stylesheet_content = stream.readAll()
            css_file.close()

            self.setStyleSheet(stylesheet_content)
            self.current_stylesheet_path = file_path
            print(f"Applied style from {file_path}")

        # Uložit změnu stylu (i reset)
        self.save_settings()


if __name__ == "__main__":
    app = QApplication(sys.argv)

    app.setStyle(QStyleFactory.create("Fusion"))

    window = MainWindow()
    window.show()
    sys.exit(app.exec())

