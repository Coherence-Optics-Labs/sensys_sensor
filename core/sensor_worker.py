"""Dedicated high-priority QThread for reliable SENSYS TDS/TDD communication."""

from __future__ import annotations

import time
from typing import Any

import serial
from PyQt6.QtCore import QThread, pyqtSignal

from config import (
    BAUD_RATE_DEFAULT,
    DEFAULT_SAMPLE_RATE_HZ,
    SAMPLE_RATE_BAUD_MAP,
    VIRTUAL_PORT_ID,
    get_batch_size,
)
from core.protocol import ParseStatus, parse_line
from core.virtual_sensor import VirtualSensysSerial


class SensorWorker(QThread):
    """Connects to a real or virtual SENSYS TDS digitizer, configures it with
    verified ACK/NACK handshaking, and streams validated 3D magnetic samples.

    Signals:
        newDataBatch(list): List of tuples
            `(aligned_unix_us, sensor_timestamp_us, bx_tesla, by_tesla, bz_tesla)`.
        statusMessage(str): Human-readable connection/status messages.
        deviceInfo(str): Device identification from INFO/PROBE commands.
        hardwareError(int, list): Emitted on $PSENE frame `(device_index, descriptions)`.
        linkStats(dict): Periodic diagnostics (`checksum_errors`, `dropped_samples`,
            `parse_errors`, `invalid_values`).
        connectionError(str): Emitted only on unrecoverable communication errors.
        disconnected(): Emitted cleanly when the worker exits after stop or error.
    """

    newDataBatch = pyqtSignal(list)
    statusMessage = pyqtSignal(str)
    deviceInfo = pyqtSignal(str)
    hardwareError = pyqtSignal(int, list)
    linkStats = pyqtSignal(dict)
    connectionError = pyqtSignal(str)
    disconnected = pyqtSignal()

    def __init__(
        self,
        port: str,
        sample_rate_hz: int = DEFAULT_SAMPLE_RATE_HZ,
        parent=None,
    ) -> None:
        super().__init__(parent)
        self.port = port
        self.sample_rate_hz = int(sample_rate_hz)
        self.target_baud = SAMPLE_RATE_BAUD_MAP.get(self.sample_rate_hz, 230400)
        self._running = True
        self._ser: Any = None

    def stop(self) -> None:
        """Request clean shutdown of the streaming loop."""
        self._running = False

    # --- Serial Transport Abstraction ---

    def _open_port(self, baudrate: int, timeout: float = 0.25) -> Any:
        if self.port == VIRTUAL_PORT_ID:
            return VirtualSensysSerial(port=self.port, baudrate=baudrate, timeout=timeout)
        return serial.Serial(self.port, baudrate=baudrate, timeout=timeout)

    def _close_port(self) -> None:
        if self._ser is not None:
            try:
                if getattr(self._ser, "is_open", False):
                    self._ser.close()
            except Exception:
                pass
            self._ser = None

    def _send_command_expect_ack(
        self,
        command: str,
        timeout_s: float = 0.6,
        retries: int = 1,
    ) -> tuple[bool, list[str]]:
        """Send an ASCII command terminated by CRLF and wait for ACK or NACK.

        Returns `(accepted, extra_response_lines)`.
        """
        if self._ser is None or not self._ser.is_open:
            return False, []

        payload = f"{command}\r\n".encode("ascii")

        for _ in range(retries + 1):
            if not self._running:
                return False, []
            try:
                self._ser.reset_input_buffer()
                self._ser.write(payload)
            except Exception:
                return False, []

            extra_lines: list[str] = []
            deadline = time.monotonic() + timeout_s

            while time.monotonic() < deadline and self._running:
                raw = self._ser.readline()
                if not raw:
                    continue
                line = raw.decode("ascii", errors="ignore").strip()
                if not line:
                    continue
                # Skip residual streaming sentences while stopping
                if line.startswith("$PSEND") or line.startswith("$PSENE"):
                    continue
                upper = line.upper()
                if upper == "ACK":
                    return True, extra_lines
                if upper == "NACK":
                    return False, extra_lines
                extra_lines.append(line)

        return False, []

    def _establish_command_link(self) -> bool:
        """Establish a verified command session regardless of current TDS baud rate.

        Order:
        1. Try target baud rate (handles reconnect when TDS already saved high baud).
        2. Try default fallback baud (115200).
        3. Run official Manual Ch. 9.10 RESET recovery at 115200.
        4. Switch UART to target baud if currently on 115200.
        """
        # 1. Try target baud first (fast probe for already-configured TDS)
        if self.target_baud != BAUD_RATE_DEFAULT:
            self.statusMessage.emit(
                f"Probing {self.port} at {self.target_baud} baud..."
            )
            self._ser = self._open_port(self.target_baud, timeout=0.15)
            ok, _ = self._send_command_expect_ack("STOP", timeout_s=0.25, retries=0)
            if ok:
                return True
            self._close_port()

        # 2. Try default 115200 baud
        self.statusMessage.emit(
            f"Connecting to {self.port} at {BAUD_RATE_DEFAULT} baud..."
        )
        self._ser = self._open_port(BAUD_RATE_DEFAULT, timeout=0.2)
        ok, _ = self._send_command_expect_ack("STOP", timeout_s=0.45, retries=1)

        # 3. Recovery via RESET sequence (Manual Ch. 9.10)
        if not ok:
            self.statusMessage.emit(
                "No ACK at 115200 baud — sending TDS RESET recovery sequence..."
            )
            self._ser.reset_input_buffer()
            self._ser.write(b"\r\n\r\n\r\n")
            time.sleep(0.1)
            self._ser.write(b"RESET\r\n")
            time.sleep(0.35)
            ok, _ = self._send_command_expect_ack("STOP", timeout_s=0.6, retries=1)
            if not ok:
                return False

        # 4. Switch from 115200 to target baud if needed
        if self.target_baud != BAUD_RATE_DEFAULT:
            self.statusMessage.emit(
                f"Switching UART baud rate to {self.target_baud}..."
            )
            # Note: TDS switches immediately after UART command; ACK may arrive on old or new baud
            self._ser.write(f"UART;0;{self.target_baud}\r\n".encode("ascii"))
            time.sleep(0.15)
            self._close_port()
            time.sleep(0.35)

            self.statusMessage.emit(
                f"Reconnecting to {self.port} at {self.target_baud} baud..."
            )
            self._ser = self._open_port(self.target_baud, timeout=0.25)
            ok, _ = self._send_command_expect_ack("STOP", timeout_s=0.6, retries=2)
            if not ok:
                return False

        return True

    def _configure_sensor(self) -> bool:
        """Connect, query device info, and apply verified TDS streaming configuration."""
        try:
            if not self._establish_command_link():
                self.connectionError.emit(
                    f"No response (ACK) from SENSYS TDS on {self.port}."
                )
                return False

            # Increase RX buffer on Windows to reduce serial overruns
            try:
                self._ser.set_buffer_size(rx_size=128 * 1024, tx_size=1024)
            except Exception:
                pass

            # Query device identity (informational, non-fatal)
            info_parts: list[str] = []
            ok_info, info_lines = self._send_command_expect_ack("INFO", timeout_s=0.5, retries=0)
            if ok_info and info_lines:
                info_parts.append(" ".join(info_lines))
            ok_probe, probe_lines = self._send_command_expect_ack("PROBE;1", timeout_s=0.5, retries=0)
            if ok_probe and probe_lines:
                info_parts.append(" ".join(probe_lines))
            if info_parts:
                self.deviceInfo.emit(" | ".join(info_parts))

            # Apply core configuration commands and verify each ACK
            commands = [
                f"RATE;{self.sample_rate_hz}",
                "DOWNSAMPLE;0",
                "PROTOCOL;2",
                "SENSYSDATA;4",
            ]
            for cmd in commands:
                ok, _ = self._send_command_expect_ack(cmd, timeout_s=0.6, retries=1)
                if not ok:
                    self.connectionError.emit(
                        f"Sensor rejected or ignored command '{cmd}'."
                    )
                    return False

            self.statusMessage.emit(
                f"Connected to {self.port} ({self.sample_rate_hz} Hz @ {self.target_baud} baud)."
            )
            return True

        except Exception as exc:
            self.connectionError.emit(f"Sensor configuration failed: {exc}")
            return False

    # --- Main Thread Loop ---

    def run(self) -> None:
        """Configure the digitizer and stream validated samples until stopped."""
        # Set thread priority *inside* run(), where Qt actually applies it to the OS thread
        self.setPriority(QThread.Priority.TimeCriticalPriority)

        try:
            if not self._configure_sensor():
                return

            self._ser.reset_input_buffer()
            self._ser.write(b"START\r\n")

            batch_size = get_batch_size(self.sample_rate_hz)
            expected_period_us = 1_000_000.0 / float(self.sample_rate_hz)
            drop_threshold_us = expected_period_us * 1.5

            data_batch: list[tuple[int, int, float, float, float]] = []

            anchor_unix_us: int | None = None
            anchor_sensor_us: int | None = None
            last_sensor_us: int | None = None

            stats = {
                "checksum_errors": 0,
                "parse_errors": 0,
                "invalid_values": 0,
                "dropped_samples": 0,
            }
            last_stats_emit = time.monotonic()

            while self._running:
                try:
                    raw_line = self._ser.readline()
                except serial.SerialException as exc:
                    self.connectionError.emit(f"Serial port error: {exc}")
                    break
                except OSError as exc:
                    self.connectionError.emit(f"Device I/O error: {exc}")
                    break

                if not raw_line:
                    # Periodic stats flush even when idle
                    now = time.monotonic()
                    if now - last_stats_emit >= 1.0:
                        self.linkStats.emit(dict(stats))
                        last_stats_emit = now
                    continue

                try:
                    line = raw_line.decode("ascii")
                except UnicodeDecodeError:
                    stats["parse_errors"] += 1
                    continue

                result = parse_line(line, require_checksum=True)

                if result.status == ParseStatus.OK_MAGNETIC_3D and result.magnetic is not None:
                    sample = result.magnetic
                    sensor_us = sample.sensor_timestamp_us

                    if anchor_unix_us is None or anchor_sensor_us is None:
                        anchor_unix_us = time.time_ns() // 1000
                        anchor_sensor_us = sensor_us
                    elif sensor_us < (last_sensor_us or 0):
                        # Counter reset or rollover: re-anchor cleanly
                        anchor_unix_us = time.time_ns() // 1000
                        anchor_sensor_us = sensor_us
                    elif last_sensor_us is not None:
                        delta_us = sensor_us - last_sensor_us
                        if delta_us > drop_threshold_us:
                            missed = max(1, int(round(delta_us / expected_period_us)) - 1)
                            stats["dropped_samples"] += missed

                    last_sensor_us = sensor_us
                    aligned_unix_us = anchor_unix_us + (sensor_us - anchor_sensor_us)

                    data_batch.append(
                        (
                            aligned_unix_us,
                            sensor_us,
                            sample.bx_tesla,
                            sample.by_tesla,
                            sample.bz_tesla,
                        )
                    )

                    if len(data_batch) >= batch_size:
                        self.newDataBatch.emit(data_batch)
                        data_batch = []

                elif result.status == ParseStatus.OK_ERROR_FRAME and result.error_frame is not None:
                    ef = result.error_frame
                    self.hardwareError.emit(ef.device_index, list(ef.descriptions))

                elif result.status == ParseStatus.CHECKSUM_ERROR:
                    stats["checksum_errors"] += 1
                elif result.status == ParseStatus.PARSE_ERROR:
                    stats["parse_errors"] += 1
                elif result.status == ParseStatus.INVALID_VALUE:
                    stats["invalid_values"] += 1

                now = time.monotonic()
                if now - last_stats_emit >= 1.0:
                    self.linkStats.emit(dict(stats))
                    last_stats_emit = now

            # Flush any remaining samples on clean stop
            if data_batch:
                self.newDataBatch.emit(data_batch)
            self.linkStats.emit(dict(stats))

        finally:
            if self._ser is not None and getattr(self._ser, "is_open", False):
                try:
                    self._ser.write(b"STOP\r\n")
                except Exception:
                    pass
            self._close_port()
            self.statusMessage.emit("Sensor disconnected.")
            self.disconnected.emit()
