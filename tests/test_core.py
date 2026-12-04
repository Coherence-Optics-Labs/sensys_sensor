"""Unit and end-to-end integration tests for the SENSYS FGM3D controller."""

from __future__ import annotations

import os
import tempfile
import time
import unittest
from queue import Queue

import numpy as np

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt6.QtCore import QCoreApplication
from PyQt6.QtWidgets import QApplication

from config import VIRTUAL_PORT_ID, get_ac_buffer_size
from core.data_logger import DataLoggerThread, build_session_filepath
from core.protocol import (
    ParseStatus,
    compute_nmea_checksum,
    decode_error_flags,
    format_psend_3d,
    format_psene,
    parse_line,
)
from core.sensor_worker import SensorWorker
from core.signal_processing import (
    DcBlockAverager,
    RingBuffer3D,
    compute_fft_amplitude,
    compute_welch_asd,
    find_top_peaks,
    is_overrange_gauss,
)
from core.virtual_sensor import VirtualSensysSerial
from gui.main_window import MainWindow
from gui.themes import APP_THEME_DARK, APP_THEME_LIGHT, APP_THEME_SYSTEM
from tools.data_processor import LogViewerWindow, load_log_file

_APP = QApplication.instance() or QApplication([])


def _pump_events(duration_s: float) -> None:
    deadline = time.monotonic() + duration_s
    while time.monotonic() < deadline:
        QCoreApplication.processEvents()
        time.sleep(0.01)


class TestProtocol(unittest.TestCase):
    def test_manual_examples_checksum_and_parse(self) -> None:
        # Official examples from SENSYS TDS/TDD Manual V1.02, page 15
        temp_res = parse_line("$PSEND,500,0,1,20.0*64")
        self.assertEqual(temp_res.status, ParseStatus.OK_TEMPERATURE)
        self.assertAlmostEqual(temp_res.temperature.temperature_c, 20.0)

        mag_res = parse_line("$PSEND,100,4,1,0.1,0.2,0.3*56")
        self.assertEqual(mag_res.status, ParseStatus.OK_MAGNETIC_3D)
        self.assertEqual(mag_res.magnetic.sensor_timestamp_us, 100)
        self.assertAlmostEqual(mag_res.magnetic.bx_tesla, 0.1)
        self.assertAlmostEqual(mag_res.magnetic.by_tesla, 0.2)
        self.assertAlmostEqual(mag_res.magnetic.bz_tesla, 0.3)

    def test_corrupted_checksum_rejected(self) -> None:
        good = format_psend_3d(4000, 2e-5, -1e-5, 4e-5)
        self.assertEqual(parse_line(good).status, ParseStatus.OK_MAGNETIC_3D)

        # Corrupt a digit inside the magnetic value
        corrupted = good.replace("2.000000000e-05", "9.000000000e-05")
        self.assertEqual(parse_line(corrupted).status, ParseStatus.CHECKSUM_ERROR)

    def test_psene_error_decoding(self) -> None:
        # Bits 0 (ADC1 Data Loss), 5 (Flood Sensor), 20 (+Vsensor Error)
        flags = (1 << 0) | (1 << 5) | (1 << 20)
        line = format_psene(1, flags)
        res = parse_line(line)
        self.assertEqual(res.status, ParseStatus.OK_ERROR_FRAME)
        self.assertEqual(res.error_frame.device_index, 1)
        self.assertIn("ADC1 Data Loss", res.error_frame.descriptions)
        self.assertIn("Flood Sensor", res.error_frame.descriptions)
        self.assertIn("+Vsensor Error", res.error_frame.descriptions)

        self.assertEqual(decode_error_flags(0), ())

    def test_empty_and_nan_fields_rejected(self) -> None:
        payload = "PSEND,1000,4,1,0.00001,,0.00003"
        line = f"${payload}*{compute_nmea_checksum(payload)}"
        self.assertEqual(parse_line(line).status, ParseStatus.INVALID_VALUE)

        payload_nan = "PSEND,1000,4,1,NaN,0.0,0.0"
        line_nan = f"${payload_nan}*{compute_nmea_checksum(payload_nan)}"
        self.assertEqual(parse_line(line_nan).status, ParseStatus.INVALID_VALUE)


class TestVirtualSensor(unittest.TestCase):
    def setUp(self) -> None:
        VirtualSensysSerial.reset_device_state("TEST_VIRT")

    def tearDown(self) -> None:
        VirtualSensysSerial.reset_device_state("TEST_VIRT")

    def test_baud_switch_and_reset_recovery(self) -> None:
        ser = VirtualSensysSerial("TEST_VIRT", baudrate=115200, timeout=0.1, seed=42)
        ser.write(b"STOP\r\n")
        self.assertEqual(ser.readline().decode().strip(), "ACK")

        ser.write(b"UART;0;230400\r\n")
        ser.close()

        # Reopen at wrong baud (115200): STOP gets no response
        ser_wrong = VirtualSensysSerial("TEST_VIRT", baudrate=115200, timeout=0.05, seed=42)
        ser_wrong.write(b"STOP\r\n")
        self.assertEqual(ser_wrong.readline(), b"")

        # Recovery with RESET at 115200 restores 115200 communication
        ser_wrong.write(b"\r\n\r\n\r\nRESET\r\n")
        self.assertEqual(ser_wrong.readline().decode().strip(), "ACK")
        ser_wrong.close()

    def test_streaming_and_fault_injection(self) -> None:
        ser = VirtualSensysSerial("TEST_VIRT", baudrate=115200, timeout=0.2, seed=7)
        ser.write(b"RATE;250\r\n")
        self.assertEqual(ser.readline().decode().strip(), "ACK")
        ser.write(b"START\r\n")
        self.assertEqual(ser.readline().decode().strip(), "ACK")

        # Read 3 valid frames
        timestamps = []
        for _ in range(3):
            res = parse_line(ser.readline().decode())
            self.assertEqual(res.status, ParseStatus.OK_MAGNETIC_3D)
            timestamps.append(res.magnetic.sensor_timestamp_us)
        self.assertEqual(timestamps[1] - timestamps[0], 4000)
        self.assertEqual(timestamps[2] - timestamps[1], 4000)

        # Fault injection: bad checksum
        ser.inject_bad_checksum(1)
        res_bad = parse_line(ser.readline().decode())
        self.assertEqual(res_bad.status, ParseStatus.CHECKSUM_ERROR)

        # Fault injection: hardware error frame
        ser.inject_hardware_error(1 << 5)
        res_err = parse_line(ser.readline().decode())
        self.assertEqual(res_err.status, ParseStatus.OK_ERROR_FRAME)
        self.assertIn("Flood Sensor", res_err.error_frame.descriptions)
        ser.close()


class TestSignalProcessing(unittest.TestCase):
    def test_ring_buffer_wraparound(self) -> None:
        buf = RingBuffer3D(capacity=10)
        for start in (0, 6, 12):
            arr = np.arange(start, start + 6, dtype=np.float64)
            buf.append_batch(arr, arr * 2, arr * 3, arr * 4, arr * 5)

        self.assertEqual(len(buf), 10)
        t, bx, _, _, _ = buf.get_last(4)
        np.testing.assert_array_equal(t, np.array([14.0, 15.0, 16.0, 17.0]))
        np.testing.assert_array_equal(bx, np.array([28.0, 30.0, 32.0, 34.0]))

    def test_fft_hann_coherent_gain_exact_amplitude(self) -> None:
        fs = 250.0
        n = 1024
        # Pick an exact FFT bin near 50 Hz so there is zero scalloping loss
        bin_idx = 205
        f_sig = bin_idx * (fs / n)
        true_amp = 0.0080  # Gauss
        t = np.arange(n) / fs
        sig = 0.35 + true_amp * np.sin(2.0 * np.pi * f_sig * t)

        freqs, amps = compute_fft_amplitude(sig, fs)
        peak_idx = int(np.argmax(amps))
        self.assertAlmostEqual(freqs[peak_idx], f_sig, places=6)
        self.assertAlmostEqual(amps[peak_idx], true_amp, places=5)

    def test_welch_asd_positive_finite(self) -> None:
        fs = 250.0
        t = np.arange(2048) / fs
        sig = 0.01 * np.sin(2.0 * np.pi * 50.0 * t)
        freqs, asd = compute_welch_asd(sig, fs, nperseg=512)
        self.assertGreater(len(freqs), 10)
        self.assertTrue(np.all(np.isfinite(asd)))
        self.assertTrue(np.all(asd > 0))

    def test_dc_block_averager_suppresses_50hz(self) -> None:
        fs = 250.0
        averager = DcBlockAverager(sample_rate_hz=fs, target_rate_hz=10.0)
        self.assertEqual(averager.block_size, 25)  # 100 ms = 5 full cycles of 50 Hz

        t = np.arange(100) / fs
        bx = 0.25 + 0.05 * np.sin(2.0 * np.pi * 50.0 * t)
        by = np.full_like(t, -0.10)
        bz = np.full_like(t, 0.40)

        pts = averager.push_batch(t, bx, by, bz)
        self.assertEqual(len(pts), 4)
        for _, ax, ay, az, _ in pts:
            self.assertAlmostEqual(ax, 0.25, places=12)
            self.assertAlmostEqual(ay, -0.10, places=12)
            self.assertAlmostEqual(az, 0.40, places=12)

    def test_buffer_capacity_supports_4096_fft_at_250hz(self) -> None:
        self.assertGreaterEqual(get_ac_buffer_size(250.0), 4096)
        self.assertTrue(is_overrange_gauss(1.05, 0.1, 0.2))
        self.assertFalse(is_overrange_gauss(0.5, -0.8, 0.99))

    def test_find_top_peaks_orders_dominant_frequencies(self) -> None:
        fs = 250.0
        n = 1024
        t = np.arange(n) / fs
        sig = 0.008 * np.sin(2.0 * np.pi * 50.0 * t) + 0.003 * np.sin(2.0 * np.pi * 17.0 * t)
        freqs, amps = compute_fft_amplitude(sig, fs)
        peaks = find_top_peaks(freqs, amps, top_k=2)
        self.assertEqual(len(peaks), 2)
        self.assertAlmostEqual(peaks[0][0], 50.0, delta=0.5)
        self.assertAlmostEqual(peaks[1][0], 17.0, delta=0.5)


class TestLoggerAndLoader(unittest.TestCase):
    def test_ac_logger_drains_queue_rotates_and_reloads(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            target = build_session_filepath(tmpdir, "test_ac", ".bin", add_timestamp=False)
            q: Queue = Queue()
            logger = DataLoggerThread(
                data_queue=q,
                filepath=target,
                mode="ac",
                sample_rate_hz=500.0,
                port=VIRTUAL_PORT_ID,
                max_ac_samples_per_file=100,
            )
            logger.start()

            # Push 250 samples in 25 batches, then stop IMMEDIATELY to test full queue draining
            total_expected = 250
            base_us = 1_700_000_000_000_000
            for b in range(25):
                batch = [
                    (base_us + (b * 10 + i) * 2000, 0.2 + i * 0.001, -0.1, 0.4, 0.45)
                    for i in range(10)
                ]
                q.put(batch)

            logger.stop()
            self.assertTrue(logger.wait(3000))

            # Reload via tools.data_processor using _part_001.bin
            part1 = os.path.join(tmpdir, "test_ac_part_001.bin")
            self.assertTrue(os.path.exists(part1))
            self.assertTrue(os.path.exists(os.path.join(tmpdir, "test_ac_part_003.bin")))

            loaded = load_log_file(part1)
            self.assertIsNotNone(loaded)
            self.assertEqual(len(loaded["Bx"]), total_expected)
            self.assertAlmostEqual(loaded["sample_rate"], 500.0)
            self.assertEqual(len(loaded["files"]), 3)

            # Collision-safe helper must pick a new non-colliding filename
            next_target = build_session_filepath(tmpdir, "test_ac", ".bin", add_timestamp=False)
            self.assertNotEqual(next_target, target)

    def test_dc_logger_drains_and_reloads_csv(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            target = build_session_filepath(tmpdir, "test_dc", ".csv", add_timestamp=False)
            q: Queue = Queue()
            logger = DataLoggerThread(
                data_queue=q,
                filepath=target,
                mode="dc",
                sample_rate_hz=250.0,
                dc_rate_hz=10.0,
            )
            logger.start()
            t0 = 1_700_000_000.0
            for i in range(30):
                q.put((t0 + i * 0.1, 0.2, -0.15, 0.42, 0.489))
            logger.stop()
            self.assertTrue(logger.wait(3000))

            part1 = os.path.join(tmpdir, "test_dc_part_001.csv")
            loaded = load_log_file(part1)
            self.assertIsNotNone(loaded)
            self.assertEqual(len(loaded["Bx"]), 30)
            self.assertAlmostEqual(loaded["sample_rate"], 10.0)


class TestEndToEndGuiAndWorker(unittest.TestCase):
    def setUp(self) -> None:
        VirtualSensysSerial.reset_device_state(VIRTUAL_PORT_ID)

    def tearDown(self) -> None:
        VirtualSensysSerial.reset_device_state(VIRTUAL_PORT_ID)

    def test_mainwindow_connects_virtual_streams_and_logs(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            win = MainWindow()
            viewer = None
            try:
                win.chk_auto_connect.setChecked(False)
                win.log_directory = tmpdir
                win.log_file_edit.setText("e2e_run")
                win.log_notes_edit.setText("Test measurement near bench")
                win.chk_log_timestamp.setChecked(False)

                # Verify 3 tabs including embedded Log Viewer (renamed without '(Offline)')
                self.assertEqual(win.tabs.count(), 3)
                self.assertEqual(win.tabs.tabText(2), "Log Viewer")

                # Verify UI theme switching works cleanly (independent of graph theme)
                win.set_app_theme(APP_THEME_DARK, save=False)
                win.set_app_theme(APP_THEME_LIGHT, save=False)
                win.set_app_theme(APP_THEME_SYSTEM, save=False)

                # Verify unit switching (Gauss, mG, µG, µT, nT)
                for key, expected_sym in (("mG", "mG"), ("uG", "µG"), ("uT", "µT"), ("nT", "nT")):
                    idx = win.unit_combo.findData(key)
                    self.assertNotEqual(idx, -1)
                    win.unit_combo.setCurrentIndex(idx)
                    self.assertIn(expected_sym, win.dc_tab.lbl_hdr_bx.text())

                # Verify VIRTUAL port is present and select it
                virt_idx = win.com_combo.findData(VIRTUAL_PORT_ID)
                self.assertNotEqual(virt_idx, -1)
                win.com_combo.setCurrentIndex(virt_idx)

                # Use 500 Hz and 512 FFT window so FFT completes quickly
                rate_idx = win.sample_rate_combo.findData(500)
                self.assertNotEqual(rate_idx, -1)
                win.sample_rate_combo.setCurrentIndex(rate_idx)
                win_idx = win.fft_window_combo.findData(512)
                win.fft_window_combo.setCurrentIndex(win_idx)

                # Connect and start AC logging
                win.toggle_connection()
                self.assertTrue(win.connected)
                win.log_mode_ac.setChecked(True)
                win.toggle_logging()
                self.assertTrue(win.is_logging)

                # Pump Qt event loop until >= 512 samples arrive (up to 4 s)
                deadline = time.monotonic() + 4.0
                while len(win.ac_buffer) < 512 and time.monotonic() < deadline:
                    QCoreApplication.processEvents()
                    time.sleep(0.01)

                self.assertGreaterEqual(len(win.ac_buffer), 512)
                self.assertNotEqual(win.dc_tab.label_dc_bx_val.text(), "---")

                # Trigger FFT update and check spectrum + peaks computed
                win.update_ac_fft_plot()
                self.assertIsNotNone(win.ac_avg_fft_data)
                self.assertGreater(len(win.ac_avg_fft_data), 100)
                self.assertIn("Hz", win.ac_tab.lbl_fft_peaks.text())

                # Stop logging and disconnect cleanly
                win.toggle_logging()
                _pump_events(0.4)
                self.assertFalse(win.is_logging)

                win.toggle_connection()
                _pump_events(0.5)
                self.assertFalse(win.connected)
                self.assertIsNone(win.sensor_worker)

                # Verify embedded Log Viewer tab loads last recording, notes, and both time axis modes
                self.assertTrue(win.log_viewer_tab.btn_load_last.isEnabled())
                win.log_viewer_tab._load_last_recording()
                self.assertIsNotNone(win.log_viewer_tab._data)
                self.assertGreater(len(win.log_viewer_tab._data["Bx"]), 100)
                self.assertAlmostEqual(win.log_viewer_tab._data["sample_rate"], 500.0)
                self.assertIn("Test measurement near bench", win.log_viewer_tab.notes_label.text())

                # Switch between Real Time (Clock) and Elapsed (s) axes
                win.log_viewer_tab.combo_time_axis.setCurrentIndex(0)
                self.assertTrue(win.log_viewer_tab._using_real_time_axis)
                win.log_viewer_tab.combo_time_axis.setCurrentIndex(1)
                self.assertFalse(win.log_viewer_tab._using_real_time_axis)

                # Standalone wrapper still works too
                meta_file = os.path.join(tmpdir, "e2e_run_meta.json")
                self.assertTrue(os.path.exists(meta_file))
                viewer = LogViewerWindow(initial_filepath=meta_file)
                self.assertIsNotNone(viewer._data)
                self.assertEqual(viewer._data["metadata"].get("notes"), "Test measurement near bench")
            finally:
                if viewer is not None:
                    viewer.close()
                win.close()
                _pump_events(0.1)


if __name__ == "__main__":
    unittest.main()
