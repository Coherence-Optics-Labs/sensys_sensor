"""Pure NumPy/SciPy signal processing utilities for AC, FFT, Welch ASD, and DC averaging."""

from __future__ import annotations

import math

import numpy as np
from scipy import signal as sp_signal
from scipy.fft import rfft, rfftfreq
from scipy.signal import windows

from config import SENSOR_FULL_SCALE_GAUSS

FFT_FLOOR_GAUSS = 1e-12


class RingBuffer3D:
    """Fixed-capacity NumPy ring buffer for 3-axis magnetic time-series data."""

    def __init__(self, capacity: int) -> None:
        if capacity < 2:
            raise ValueError("RingBuffer3D capacity must be >= 2")
        self.capacity = int(capacity)
        self._t = np.empty(self.capacity, dtype=np.float64)
        self._x = np.empty(self.capacity, dtype=np.float64)
        self._y = np.empty(self.capacity, dtype=np.float64)
        self._z = np.empty(self.capacity, dtype=np.float64)
        self._b = np.empty(self.capacity, dtype=np.float64)
        self._write_pos = 0
        self._count = 0

    def __len__(self) -> int:
        return self._count

    def clear(self) -> None:
        self._write_pos = 0
        self._count = 0

    def append_batch(
        self,
        t: np.ndarray,
        bx: np.ndarray,
        by: np.ndarray,
        bz: np.ndarray,
        btot: np.ndarray,
    ) -> None:
        """Append 1D arrays of equal length in O(len(batch)) without reallocating."""
        n = len(t)
        if n == 0:
            return

        if n >= self.capacity:
            # Keep only the most recent `capacity` samples
            self._t[:] = t[-self.capacity:]
            self._x[:] = bx[-self.capacity:]
            self._y[:] = by[-self.capacity:]
            self._z[:] = bz[-self.capacity:]
            self._b[:] = btot[-self.capacity:]
            self._write_pos = 0
            self._count = self.capacity
            return

        end_pos = self._write_pos + n
        if end_pos <= self.capacity:
            sl = slice(self._write_pos, end_pos)
            self._t[sl] = t
            self._x[sl] = bx
            self._y[sl] = by
            self._z[sl] = bz
            self._b[sl] = btot
        else:
            first = self.capacity - self._write_pos
            second = n - first
            self._t[self._write_pos:] = t[:first]
            self._x[self._write_pos:] = bx[:first]
            self._y[self._write_pos:] = by[:first]
            self._z[self._write_pos:] = bz[:first]
            self._b[self._write_pos:] = btot[:first]

            self._t[:second] = t[first:]
            self._x[:second] = bx[first:]
            self._y[:second] = by[first:]
            self._z[:second] = bz[first:]
            self._b[:second] = btot[first:]

        self._write_pos = end_pos % self.capacity
        self._count = min(self.capacity, self._count + n)

    def _slice_channel(self, buf: np.ndarray, count: int) -> np.ndarray:
        n = min(count, self._count)
        if n == 0:
            return np.empty(0, dtype=np.float64)
        start = (self._write_pos - n) % self.capacity
        if start < self._write_pos:
            return buf[start:self._write_pos].copy()
        return np.concatenate((buf[start:], buf[:self._write_pos]))

    def get_last(
        self, count: int
    ) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
        """Return chronological copies `(t, bx, by, bz, btot)` of the latest `count` samples."""
        return (
            self._slice_channel(self._t, count),
            self._slice_channel(self._x, count),
            self._slice_channel(self._y, count),
            self._slice_channel(self._z, count),
            self._slice_channel(self._b, count),
        )

    def get_last_channel(self, channel: str, count: int) -> np.ndarray:
        """Return chronological copy of a single channel ('Bx', 'By', 'Bz', or 'B')."""
        mapping = {
            "Bx": self._x,
            "By": self._y,
            "Bz": self._z,
            "B": self._b,
        }
        buf = mapping.get(channel, self._x)
        return self._slice_channel(buf, count)


class DcBlockAverager:
    """Exact sample-count block averager for jitter-free DC downsampling.

    At 250/500/1000 Hz with target 10 Hz, each block spans exactly 100 ms
    (5 full cycles of 50 Hz mains), naturally suppressing 50 Hz interference.
    """

    def __init__(self, sample_rate_hz: float, target_rate_hz: float = 10.0) -> None:
        self.sample_rate_hz = float(sample_rate_hz)
        self.target_rate_hz = float(target_rate_hz)
        self.block_size = max(1, int(round(self.sample_rate_hz / self.target_rate_hz)))
        self.effective_rate_hz = self.sample_rate_hz / self.block_size
        self._sum_t = 0.0
        self._sum_x = 0.0
        self._sum_y = 0.0
        self._sum_z = 0.0
        self._count = 0

    def reset(self) -> None:
        self._sum_t = 0.0
        self._sum_x = 0.0
        self._sum_y = 0.0
        self._sum_z = 0.0
        self._count = 0

    def push_batch(
        self,
        t_sec: np.ndarray,
        bx: np.ndarray,
        by: np.ndarray,
        bz: np.ndarray,
    ) -> list[tuple[float, float, float, float, float]]:
        """Consume AC samples and return any completed `(t_sec, bx, by, bz, b_total)` DC points."""
        completed: list[tuple[float, float, float, float, float]] = []
        n = len(t_sec)
        idx = 0

        while idx < n:
            needed = self.block_size - self._count
            take = min(needed, n - idx)
            sl = slice(idx, idx + take)
            self._sum_t += float(np.sum(t_sec[sl]))
            self._sum_x += float(np.sum(bx[sl]))
            self._sum_y += float(np.sum(by[sl]))
            self._sum_z += float(np.sum(bz[sl]))
            self._count += take
            idx += take

            if self._count >= self.block_size:
                inv = 1.0 / self._count
                avg_t = self._sum_t * inv
                avg_x = self._sum_x * inv
                avg_y = self._sum_y * inv
                avg_z = self._sum_z * inv
                avg_b = math.sqrt(avg_x * avg_x + avg_y * avg_y + avg_z * avg_z)
                completed.append((avg_t, avg_x, avg_y, avg_z, avg_b))
                self.reset()

        return completed


def compute_fft_amplitude(
    samples: np.ndarray,
    sample_rate_hz: float,
    window: np.ndarray | None = None,
) -> tuple[np.ndarray, np.ndarray]:
    """Compute single-sided amplitude spectrum (Gauss) with coherent window-gain correction.

    Skips the 0 Hz DC bin so the spectrum is safe for logarithmic Y plotting.
    """
    n = len(samples)
    if n < 4 or sample_rate_hz <= 0:
        return np.empty(0, dtype=np.float64), np.empty(0, dtype=np.float64)

    if window is None or len(window) != n:
        win = windows.hann(n, sym=False)
    else:
        win = window

    ac = samples - np.mean(samples)
    windowed = ac * win

    yf = rfft(windowed)
    xf = rfftfreq(n, d=1.0 / sample_rate_hz)

    # Coherent gain normalization: recovers exact peak amplitude for sinusoidal components
    win_sum = float(np.sum(win))
    if win_sum <= 0.0:
        return np.empty(0, dtype=np.float64), np.empty(0, dtype=np.float64)

    amplitudes = (2.0 / win_sum) * np.abs(yf)
    # Nyquist bin (for even N) is not doubled
    if n % 2 == 0 and len(amplitudes) > 1:
        amplitudes[-1] *= 0.5

    # Skip DC bin (index 0) and apply positive floor for log plots
    freqs = xf[1:]
    amps = np.maximum(amplitudes[1:], FFT_FLOOR_GAUSS)
    return freqs, amps


def compute_welch_asd(
    samples: np.ndarray,
    sample_rate_hz: float,
    nperseg: int = 4096,
) -> tuple[np.ndarray, np.ndarray]:
    """Compute Amplitude Spectral Density (Gauss / sqrt(Hz)) using Welch's method."""
    n = len(samples)
    if n < 4 or sample_rate_hz <= 0:
        return np.empty(0, dtype=np.float64), np.empty(0, dtype=np.float64)

    seg = min(n, int(nperseg))
    freqs, psd = sp_signal.welch(
        samples,
        fs=sample_rate_hz,
        window="hann",
        nperseg=seg,
        noverlap=seg // 2,
        detrend="linear",
        scaling="density",
    )
    asd = np.maximum(np.sqrt(np.maximum(psd, 0.0)), FFT_FLOOR_GAUSS)
    if len(freqs) > 1 and freqs[0] == 0.0:
        return freqs[1:], asd[1:]
    return freqs, asd


def is_overrange_gauss(
    bx: float,
    by: float,
    bz: float,
    full_scale_gauss: float = SENSOR_FULL_SCALE_GAUSS,
) -> bool:
    """Return True if any axis exceeds the FGM3D/100 guaranteed full-scale range (+/-1.0 G)."""
    return (
        abs(bx) > full_scale_gauss
        or abs(by) > full_scale_gauss
        or abs(bz) > full_scale_gauss
    )


def find_top_peaks(
    freqs: np.ndarray,
    values: np.ndarray,
    top_k: int = 3,
    min_distance_bins: int = 3,
) -> list[tuple[float, float]]:
    """Find up to `top_k` highest local spectral peaks as `(frequency_hz, amplitude)`."""
    if len(freqs) < 3 or len(values) != len(freqs) or top_k <= 0:
        return []

    peaks, _ = sp_signal.find_peaks(values, distance=max(1, int(min_distance_bins)))
    if len(peaks) == 0:
        idx = int(np.argmax(values))
        return [(float(freqs[idx]), float(values[idx]))]

    order = np.argsort(values[peaks])[::-1][:top_k]
    return [(float(freqs[peaks[i]]), float(values[peaks[i]])) for i in order]
