"""Reliable background logging thread with queue draining, flushing, and JSON metadata."""

from __future__ import annotations

import csv
import json
import os
import struct
import time
from datetime import datetime
from queue import Empty, Queue
from typing import Any

from PyQt6.QtCore import QThread, pyqtSignal

from config import (
    BINARY_SAMPLE_FORMAT,
    MAX_AC_SAMPLES_PER_FILE,
    MAX_DC_LINES_PER_FILE,
    SENSOR_MODEL_DEFAULT,
)

_STOP_SENTINEL = None


def build_session_filepath(
    directory: str,
    base_name: str,
    extension: str,
    add_timestamp: bool = True,
) -> str:
    """Build a collision-safe target filepath without silently overwriting prior recordings."""
    clean_dir = os.path.abspath(directory or ".")
    clean_base = os.path.splitext(base_name.strip())[0] or "sensys_data"
    ext = extension if extension.startswith(".") else f".{extension}"

    if add_timestamp:
        stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        candidate_base = f"{clean_base}_{stamp}"
    else:
        candidate_base = clean_base

    # Ensure _part_001 does not collide with an existing recording
    suffix = 0
    while True:
        prefix = candidate_base if suffix == 0 else f"{candidate_base}_{suffix:02d}"
        first_part = os.path.join(clean_dir, f"{prefix}_part_001{ext}")
        meta_path = os.path.join(clean_dir, f"{prefix}_meta.json")
        if not os.path.exists(first_part) and not os.path.exists(meta_path):
            return os.path.join(clean_dir, f"{prefix}{ext}")
        suffix += 1


class DataLoggerThread(QThread):
    """Background file writer for AC (.bin) and DC (.csv) streams.

    Guarantees:
    - Drains every item queued before `stop()` is processed (no trailing data loss).
    - Uses explicit little-endian `<Qdddd` binary layout.
    - Flushes periodically to limit potential data loss on power failure.
    - Writes a companion `<base>_meta.json` recording exact sample rate and segments.
    """

    loggingError = pyqtSignal(str)
    loggingStats = pyqtSignal(int, int)  # (total_samples_written, segment_count)
    sessionStarted = pyqtSignal(str)     # first segment path

    def __init__(
        self,
        data_queue: Queue,
        filepath: str,
        mode: str,
        sample_rate_hz: float,
        dc_rate_hz: float = 10.0,
        port: str = "",
        device_info: str = "",
        sensor_model: str = SENSOR_MODEL_DEFAULT,
        notes: str = "",
        max_ac_samples_per_file: int = MAX_AC_SAMPLES_PER_FILE,
        max_dc_lines_per_file: int = MAX_DC_LINES_PER_FILE,
        parent=None,
    ) -> None:
        super().__init__(parent)
        self.queue = data_queue
        self.filepath = os.path.abspath(filepath)
        self.mode = mode.lower()
        self.sample_rate_hz = float(sample_rate_hz)
        self.dc_rate_hz = float(dc_rate_hz)
        self.port = port
        self.device_info = device_info
        self.sensor_model = sensor_model
        self.notes = notes.strip()

        self.base_prefix, self.file_ext = os.path.splitext(self.filepath)
        self.meta_filepath = f"{self.base_prefix}_meta.json"

        self.max_ac_samples_per_file = int(max_ac_samples_per_file)
        self.max_dc_lines_per_file = int(max_dc_lines_per_file)

        self._file_obj: Any = None
        self._csv_writer: Any = None
        self._packer = struct.Struct(BINARY_SAMPLE_FORMAT)

        self._segment_sample_count = 0
        self._total_sample_count = 0
        self._segment_index = 0
        self._segment_files: list[str] = []
        self._start_time_unix = time.time()
        self._stop_requested = False

    def stop(self) -> None:
        """Signal the writer to drain remaining queued items and finish cleanly."""
        if not self._stop_requested:
            self._stop_requested = True
            self.queue.put(_STOP_SENTINEL)

    def _write_metadata(self, finished: bool = False) -> None:
        now = time.time()
        meta = {
            "format_version": 2,
            "mode": self.mode,
            "sample_rate_hz": self.sample_rate_hz if self.mode == "ac" else self.dc_rate_hz,
            "ac_sample_rate_hz": self.sample_rate_hz,
            "dc_sample_rate_hz": self.dc_rate_hz,
            "sensor_model": self.sensor_model,
            "port": self.port,
            "device_info": self.device_info,
            "notes": self.notes,
            "units": "Gauss",
            "binary_format": BINARY_SAMPLE_FORMAT if self.mode == "ac" else None,
            "fields": (
                ["timestamp_us", "Bx_Gauss", "By_Gauss", "Bz_Gauss", "B_Total_Gauss"]
                if self.mode == "ac"
                else ["Timestamp_s", "Bx_Gauss", "By_Gauss", "Bz_Gauss", "B_Total_Gauss"]
            ),
            "start_time_unix": self._start_time_unix,
            "start_time_iso": datetime.fromtimestamp(self._start_time_unix).isoformat(timespec="milliseconds"),
            "end_time_unix": now if finished else None,
            "total_samples": self._total_sample_count,
            "segments": [os.path.basename(p) for p in self._segment_files],
            "completed": finished,
        }
        try:
            with open(self.meta_filepath, "w", encoding="utf-8") as mf:
                json.dump(meta, mf, indent=2)
        except Exception as exc:
            self.loggingError.emit(f"Failed to write metadata file: {exc}")

    def _open_new_segment(self) -> bool:
        if self._file_obj is not None:
            try:
                self._file_obj.flush()
                self._file_obj.close()
            except Exception:
                pass
            self._file_obj = None
            self._csv_writer = None

        self._segment_index += 1
        seg_path = f"{self.base_prefix}_part_{self._segment_index:03d}{self.file_ext}"

        try:
            if self.mode == "ac":
                self._file_obj = open(seg_path, "wb")
            else:
                self._file_obj = open(seg_path, "w", encoding="utf-8", newline="")
                self._csv_writer = csv.writer(self._file_obj)
                self._csv_writer.writerow(
                    ["Timestamp", "Bx_Gauss", "By_Gauss", "Bz_Gauss", "B_Total_Gauss"]
                )

            self._segment_sample_count = 0
            self._segment_files.append(seg_path)
            self._write_metadata(finished=False)
            if self._segment_index == 1:
                self.sessionStarted.emit(seg_path)
            return True
        except Exception as exc:
            self.loggingError.emit(f"Cannot open log segment {seg_path}: {exc}")
            return False

    def run(self) -> None:
        try:
            parent_dir = os.path.dirname(self.filepath)
            if parent_dir:
                os.makedirs(parent_dir, exist_ok=True)

            if not self._open_new_segment():
                return

            if self.mode == "dc":
                self._run_dc_loop()
            else:
                self._run_ac_loop()

        except Exception as exc:
            self.loggingError.emit(f"Logging error: {exc}")
        finally:
            if self._file_obj is not None:
                try:
                    self._file_obj.flush()
                    self._file_obj.close()
                except Exception:
                    pass
                self._file_obj = None
            self._write_metadata(finished=True)
            self.loggingStats.emit(self._total_sample_count, len(self._segment_files))

    def _run_dc_loop(self) -> None:
        last_flush = time.monotonic()

        while True:
            try:
                item = self.queue.get(timeout=0.5)
            except Empty:
                if self._file_obj is not None:
                    self._file_obj.flush()
                continue

            if item is _STOP_SENTINEL:
                break

            # Support both single point tuple and list of point tuples
            points = item if isinstance(item, list) else [item]
            for pt in points:
                if self._segment_sample_count >= self.max_dc_lines_per_file:
                    if not self._open_new_segment():
                        return
                self._csv_writer.writerow(pt)
                self._segment_sample_count += 1
                self._total_sample_count += 1

            now = time.monotonic()
            if now - last_flush >= 1.0:
                self._file_obj.flush()
                self.loggingStats.emit(self._total_sample_count, len(self._segment_files))
                last_flush = now

    def _run_ac_loop(self) -> None:
        last_flush = time.monotonic()
        pack = self._packer.pack

        while True:
            try:
                batch = self.queue.get(timeout=0.5)
            except Empty:
                if self._file_obj is not None:
                    self._file_obj.flush()
                continue

            if batch is _STOP_SENTINEL:
                break

            batch_len = len(batch)
            if batch_len == 0:
                continue

            if (
                self._segment_sample_count + batch_len > self.max_ac_samples_per_file
                and self._segment_sample_count > 0
            ):
                if not self._open_new_segment():
                    return

            buf = bytearray()
            written = 0
            for point in batch:
                try:
                    buf.extend(pack(*point))
                    written += 1
                except (struct.error, TypeError) as exc:
                    self.loggingError.emit(f"Binary pack error: {exc}")

            if buf:
                self._file_obj.write(buf)
                self._segment_sample_count += written
                self._total_sample_count += written

            now = time.monotonic()
            if now - last_flush >= 1.0:
                self._file_obj.flush()
                self.loggingStats.emit(self._total_sample_count, len(self._segment_files))
                last_flush = now
