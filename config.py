"""Central configuration and hardware constants for the SENSYS TDS + FGM3D controller."""

import os
import sys

# --- Application Identity ---
APP_TITLE = "SENSYS FGM3D Magnetic Field Analyzer"
SETTINGS_ORG = "MySensorApp"
SETTINGS_APP = "AC_DC_Analyzer"

# --- Virtual Sensor Identifier ---
VIRTUAL_PORT_ID = "VIRTUAL"
VIRTUAL_PORT_LABEL = "VIRTUAL (FGM3D/100 Test)"

# --- SENSYS TDS/TDD Serial Defaults (Manual V1.02) ---
BAUD_RATE_DEFAULT = 115200

# Supported sampling rates (Hz) mapped to recommended UART baud rates (Manual Ch. 8)
SAMPLE_RATE_BAUD_MAP: dict[int, int] = {
    200: 230400,
    250: 230400,
    500: 460800,
    1000: 921600,
}

DEFAULT_SAMPLE_RATE_HZ = 250
SUPPORTED_SAMPLE_RATES = tuple(SAMPLE_RATE_BAUD_MAP.keys())

# --- FGM3D/100 Sensor Specifications (Manual V2.01) ---
SENSOR_MODEL_DEFAULT = "FGM3D/100"
GAUSS_CONVERSION_FACTOR = 10_000.0  # 1 Tesla = 10,000 Gauss
SENSOR_FULL_SCALE_GAUSS = 1.0       # +/-100,000 nT = +/-1.0 G (guaranteed accuracy range)
SENSOR_SATURATION_GAUSS = 1.4       # Approx. +/-14 V analog rail limit
HARD_OUTLIER_GAUSS = 20.0           # Sanity ceiling for corrupted/impossible values

# --- Display Units (internal storage & logs remain in Gauss) ---
# unit_key -> (display_symbol, scale_from_gauss, decimal_places)
MAGNETIC_UNITS: dict[str, tuple[str, float, int]] = {
    "G": ("Gauss", 1.0, 5),
    "mG": ("mG", 1_000.0, 2),
    "uG": ("µG", 1_000_000.0, 1),
    "uT": ("µT", 100.0, 3),
    "nT": ("nT", 100_000.0, 1),
}
DEFAULT_UNIT_KEY = "G"

# --- AC / FFT Configuration ---
FFT_WINDOW_SIZES = (512, 1024, 2048, 4096)
DEFAULT_FFT_WINDOW_SIZE = 1024
AC_TIME_PLOT_SEC = 2.0
AC_TIME_PLOT_UPDATE_MS = 100        # 10 Hz redraw
AC_FFT_UPDATE_INTERVAL_MS = 500     # 2 Hz redraw
AC_FFT_SMOOTHING_FACTOR = 0.3

# --- DC Configuration ---
DC_TARGET_RATE_HZ = 10.0            # 10 Hz (at 250/500/1000 Hz, exact multiple of 50 Hz mains period)
DC_DEFAULT_TIME_WINDOW_SEC = 60
DC_MIN_TIME_WINDOW_SEC = 10
DC_MAX_TIME_WINDOW_SEC = 300

# --- Logging Configuration ---
BINARY_SAMPLE_FORMAT = "<Qdddd"     # Little-endian: uint64 timestamp_us + 4x float64 (Bx, By, Bz, B_total)
MAX_AC_SAMPLES_PER_FILE = 5_000_000
MAX_DC_LINES_PER_FILE = 500_000
DEFAULT_DATA_DIR = "data"


def get_ac_buffer_size(sample_rate_hz: float) -> int:
    """Return an AC ring-buffer capacity guaranteed to fit both max FFT window and time plot."""
    min_for_fft = max(FFT_WINDOW_SIZES) + 512
    min_for_plot = int(AC_TIME_PLOT_SEC * sample_rate_hz) + 512
    return max(min_for_fft, min_for_plot)


def get_batch_size(sample_rate_hz: float) -> int:
    """Return sensor read batch size targeting ~20 updates/sec (~50 ms latency)."""
    return max(5, int(round(sample_rate_hz / 20.0)))


def resource_path(relative_path: str) -> str:
    """Resolve absolute path to a bundled resource (works in dev and PyInstaller)."""
    try:
        base_path = sys._MEIPASS  # type: ignore[attr-defined]
    except AttributeError:
        base_path = os.path.dirname(os.path.abspath(__file__))
    return os.path.join(base_path, relative_path)


def get_default_data_dir() -> str:
    """Return default writable directory for log files (safe even if .exe is in Program Files)."""
    local_dir = os.path.abspath(DEFAULT_DATA_DIR)
    try:
        parent = os.path.dirname(local_dir) or "."
        if os.access(parent, os.W_OK):
            return local_dir
    except OSError:
        pass
    return os.path.join(os.path.expanduser("~"), "Documents", "SensysAnalyzer_Data")
