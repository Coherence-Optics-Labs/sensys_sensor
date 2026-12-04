"""Virtual SENSYS TDS + FGM3D/100 serial emulator for hardware-free testing.

Implements the pyserial-compatible interface and speaks the authentic SENSYS TDS
command/response protocol (ACK/NACK, UART, RATE, PROTOCOL, SENSYSDATA, START, STOP,
INFO, PROBE, RESET) and streams real NMEA-0183 $PSEND sentences with valid checksums.
"""

from __future__ import annotations

import math
import random
import threading
import time
from collections import deque
from dataclasses import dataclass

from config import BAUD_RATE_DEFAULT, GAUSS_CONVERSION_FACTOR
from core.protocol import format_psend_3d, format_psene


@dataclass
class VirtualSignalProfile:
    """Realistic FGM3D/100 magnetic signal parameters (in Gauss)."""
    dc_bx_gauss: float = 0.2100
    dc_by_gauss: float = -0.1450
    dc_bz_gauss: float = 0.4200
    drift_amp_gauss: float = 0.0040
    drift_freq_hz: float = 0.08
    mains_freq_hz: float = 50.0
    mains_amp_x_gauss: float = 0.0080
    mains_amp_y_gauss: float = 0.0050
    mains_amp_z_gauss: float = 0.0030
    harmonic3_amp_gauss: float = 0.0020   # 150 Hz
    vibration_freq_hz: float = 17.0
    vibration_amp_gauss: float = 0.0015
    noise_rms_gauss: float = 0.00018


class VirtualSensysSerial:
    """In-memory serial-compatible SENSYS TDS + FGM3D/100 device emulator.

    Maintains device state across close/reopen via a shared state dictionary keyed by
    port name (so baud-rate switching `UART;0;<baud>` + close + reopen behaves like
    the real hardware!).
    """

    # Shared simulated hardware state per virtual port (persists across close/reopen)
    _device_states: dict[str, dict] = {}

    @classmethod
    def reset_device_state(cls, port: str = "VIRTUAL") -> None:
        """Reset persisted simulated hardware state (useful for clean tests)."""
        cls._device_states.pop(port, None)

    def __init__(
        self,
        port: str = "VIRTUAL",
        baudrate: int = BAUD_RATE_DEFAULT,
        timeout: float = 0.25,
        profile: VirtualSignalProfile | None = None,
        seed: int | None = None,
    ) -> None:
        self.port = port
        self.baudrate = int(baudrate)
        self.timeout = float(timeout)
        self.is_open = True
        self.profile = profile or VirtualSignalProfile()
        self._rng = random.Random(seed)
        self._lock = threading.Lock()
        self._rx_queue: deque[bytes] = deque()

        # Load or initialize persisted hardware state for this virtual unit
        state = self._device_states.setdefault(
            port,
            {
                "device_baud": BAUD_RATE_DEFAULT,
                "sample_rate": 250,
                "protocol": 2,
                "sensysdata": [4],
                "downsample": 0,
                "streaming": False,
                "sample_index": 0,
                "stream_start_monotonic": time.monotonic(),
                "probe_type": "FGM3D/100",
                # Optional fault injection counters/flags
                "inject_bad_checksum_count": 0,
                "inject_drop_count": 0,
                "inject_error_flags": 0,
                "inject_saturation_samples": 0,
            },
        )
        self._state = state
        self._cmd_buffer = ""

    # --- Fault Injection Helpers (for testing robustness) ---

    def inject_bad_checksum(self, count: int = 1) -> None:
        self._state["inject_bad_checksum_count"] += count

    def inject_sample_drop(self, count: int = 1) -> None:
        self._state["inject_drop_count"] += count

    def inject_hardware_error(self, error_flags: int) -> None:
        self._state["inject_error_flags"] = error_flags

    def inject_saturation(self, samples: int = 10) -> None:
        self._state["inject_saturation_samples"] += samples

    # --- pyserial-Compatible Interface ---

    def set_buffer_size(self, rx_size: int = 4096, tx_size: int = 4096) -> None:
        """No-op mirror of Windows pyserial set_buffer_size."""
        return None

    def reset_input_buffer(self) -> None:
        with self._lock:
            self._rx_queue.clear()

    def reset_output_buffer(self) -> None:
        return None

    def flushInput(self) -> None:
        self.reset_input_buffer()

    def close(self) -> None:
        self.is_open = False

    def write(self, data: bytes) -> int:
        if not self.is_open:
            raise OSError("Virtual serial port is closed")

        text = data.decode("ascii", errors="ignore")
        with self._lock:
            self._cmd_buffer += text
            while "\n" in self._cmd_buffer or "\r" in self._cmd_buffer:
                # Split on first CR or LF
                sep_idx = min(
                    idx
                    for idx in (self._cmd_buffer.find("\r"), self._cmd_buffer.find("\n"))
                    if idx != -1
                )
                cmd = self._cmd_buffer[:sep_idx].strip()
                # Consume trailing \r\n
                rest = self._cmd_buffer[sep_idx + 1:]
                if rest.startswith("\n") or rest.startswith("\r"):
                    rest = rest[1:]
                self._cmd_buffer = rest
                if cmd:
                    self._handle_command(cmd)
        return len(data)

    def read_all(self) -> bytes:
        if not self.is_open:
            return b""
        with self._lock:
            if not self._rx_queue:
                return b""
            chunks = list(self._rx_queue)
            self._rx_queue.clear()
            return b"".join(chunks)

    def readline(self) -> bytes:
        if not self.is_open:
            return b""

        deadline = time.monotonic() + self.timeout

        while self.is_open:
            with self._lock:
                if self._rx_queue:
                    return self._rx_queue.popleft()

                streaming = self._state["streaming"]
                baud_matches = self.baudrate == self._state["device_baud"]
                protocol = self._state["protocol"]

            if streaming and baud_matches and protocol == 2:
                # Emit one pending hardware error frame if injected
                if self._state["inject_error_flags"]:
                    flags = self._state["inject_error_flags"]
                    self._state["inject_error_flags"] = 0
                    return format_psene(1, flags).encode("ascii")

                sample_rate = self._state["sample_rate"]
                period_s = 1.0 / sample_rate
                next_idx = self._state["sample_index"]
                target_time = self._state["stream_start_monotonic"] + next_idx * period_s
                now = time.monotonic()
                wait_s = target_time - now

                if wait_s > 0:
                    remaining = deadline - now
                    if remaining <= 0:
                        return b""
                    time.sleep(min(wait_s, remaining, 0.02))
                    continue

                # If system lagged far behind (e.g. debugger pause), re-anchor smoothly
                if now - target_time > 0.5:
                    self._state["stream_start_monotonic"] = now - next_idx * period_s

                return self._generate_next_sample_line()

            remaining = deadline - time.monotonic()
            if remaining <= 0:
                return b""
            time.sleep(min(remaining, 0.01))

        return b""

    # --- Internal Protocol Simulation ---

    def _enqueue(self, text: str) -> None:
        self._rx_queue.append(text.encode("ascii"))

    def _handle_command(self, cmd: str) -> None:
        upper = cmd.upper()

        # Per Manual 9.10: RESET works at 115200 regardless of current TDS baud setting
        if upper == "RESET" and self.baudrate == BAUD_RATE_DEFAULT:
            self._state["device_baud"] = BAUD_RATE_DEFAULT
            self._enqueue("ACK\r\n")
            return

        # If host baud does not match simulated TDS baud, device cannot decode command
        if self.baudrate != self._state["device_baud"]:
            return

        parts = upper.split(";")
        verb = parts[0]

        if verb == "STOP":
            self._state["streaming"] = False
            self._enqueue("ACK\r\n")
        elif verb == "START":
            self._state["streaming"] = True
            self._state["sample_index"] = 0
            self._state["stream_start_monotonic"] = time.monotonic()
            self._enqueue("ACK\r\n")
        elif verb == "INFO":
            self._enqueue("SENSYS TDS-Virtual SN:VIRT-0001 FW:1.02\r\n")
            self._enqueue("ACK\r\n")
        elif verb == "PROBE":
            self._enqueue(f"PROBE;1;{self._state['probe_type']}\r\n")
            self._enqueue("ACK\r\n")
        elif verb == "UART":
            if len(parts) >= 3:
                try:
                    new_baud = int(parts[2])
                    if new_baud <= 0:
                        raise ValueError
                    self._state["device_baud"] = new_baud
                    self._enqueue("ACK\r\n")
                except ValueError:
                    self._enqueue("NACK\r\n")
            else:
                self._enqueue(f"UART;0;{self._state['device_baud']};N;1\r\n")
                self._enqueue("ACK\r\n")
        elif verb == "RATE":
            if len(parts) >= 2:
                try:
                    rate = int(parts[1])
                    if 200 <= rate <= 1000:
                        self._state["sample_rate"] = rate
                        self._enqueue("ACK\r\n")
                    else:
                        self._enqueue("NACK\r\n")
                except ValueError:
                    self._enqueue("NACK\r\n")
            else:
                self._enqueue(f"RATE;{self._state['sample_rate']}\r\n")
                self._enqueue("ACK\r\n")
        elif verb == "DOWNSAMPLE":
            if len(parts) >= 2:
                try:
                    self._state["downsample"] = int(parts[1])
                    self._enqueue("ACK\r\n")
                except ValueError:
                    self._enqueue("NACK\r\n")
            else:
                self._enqueue(f"DOWNSAMPLE;{self._state['downsample']}\r\n")
                self._enqueue("ACK\r\n")
        elif verb == "PROTOCOL":
            if len(parts) >= 2:
                try:
                    proto = int(parts[1])
                    if proto in (0, 2, 3):
                        self._state["protocol"] = proto
                        self._enqueue("ACK\r\n")
                    else:
                        self._enqueue("NACK\r\n")
                except ValueError:
                    self._enqueue("NACK\r\n")
            else:
                self._enqueue(f"PROTOCOL;{self._state['protocol']}\r\n")
                self._enqueue("ACK\r\n")
        elif verb == "SENSYSDATA":
            if len(parts) >= 2:
                try:
                    types = [int(x) for x in parts[1:] if x]
                    self._state["sensysdata"] = types
                    self._enqueue("ACK\r\n")
                except ValueError:
                    self._enqueue("NACK\r\n")
            else:
                joined = ";".join(str(x) for x in self._state["sensysdata"])
                self._enqueue(f"SENSYSDATA;{joined}\r\n")
                self._enqueue("ACK\r\n")
        else:
            self._enqueue("NACK\r\n")

    def _generate_next_sample_line(self) -> bytes:
        # Simulate dropped samples if fault injection requested
        if self._state["inject_drop_count"] > 0:
            drop_n = self._state["inject_drop_count"]
            self._state["inject_drop_count"] = 0
            self._state["sample_index"] += drop_n

        idx = self._state["sample_index"]
        self._state["sample_index"] = idx + 1

        rate = self._state["sample_rate"]
        t_sec = idx / float(rate)
        timestamp_us = int(round(t_sec * 1_000_000.0))

        p = self.profile
        two_pi = 2.0 * math.pi

        drift = p.drift_amp_gauss * math.sin(two_pi * p.drift_freq_hz * t_sec)
        mains_sin = math.sin(two_pi * p.mains_freq_hz * t_sec)
        mains_cos = math.cos(two_pi * p.mains_freq_hz * t_sec)
        harm3 = p.harmonic3_amp_gauss * math.sin(two_pi * 3.0 * p.mains_freq_hz * t_sec + 0.4)
        vib = p.vibration_amp_gauss * math.sin(two_pi * p.vibration_freq_hz * t_sec)

        bx_g = (
            p.dc_bx_gauss
            + drift
            + p.mains_amp_x_gauss * mains_sin
            + harm3
            + vib
            + self._rng.gauss(0.0, p.noise_rms_gauss)
        )
        by_g = (
            p.dc_by_gauss
            - 0.6 * drift
            + p.mains_amp_y_gauss * mains_cos
            + 0.5 * harm3
            + self._rng.gauss(0.0, p.noise_rms_gauss)
        )
        bz_g = (
            p.dc_bz_gauss
            + 0.3 * drift
            + p.mains_amp_z_gauss * math.sin(two_pi * p.mains_freq_hz * t_sec + 1.1)
            + self._rng.gauss(0.0, p.noise_rms_gauss)
        )

        # Optional overrange / saturation pulse injection
        if self._state["inject_saturation_samples"] > 0:
            self._state["inject_saturation_samples"] -= 1
            bx_g = 1.25  # Exceeds FGM3D/100 +/-1.0 G guaranteed range

        bx_t = bx_g / GAUSS_CONVERSION_FACTOR
        by_t = by_g / GAUSS_CONVERSION_FACTOR
        bz_t = bz_g / GAUSS_CONVERSION_FACTOR

        sentence = format_psend_3d(timestamp_us, bx_t, by_t, bz_t, sensor_index=1)

        # Optional corrupted checksum injection
        if self._state["inject_bad_checksum_count"] > 0:
            self._state["inject_bad_checksum_count"] -= 1
            # Flip last checksum character so verification fails
            star = sentence.rfind("*")
            bad_hex = "00" if sentence[star + 1:star + 3] != "00" else "FF"
            sentence = sentence[:star + 1] + bad_hex + "\r\n"

        return sentence.encode("ascii")
