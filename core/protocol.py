"""SENSYS TDS/TDD ASCII NMEA-0183 protocol parser, formatter, and error decoder.

Reference: SENSYS TDS/TDD Manual Version 1.02, Chapters 7.3 and 11.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from enum import Enum
from typing import Optional

# Error flag bit definitions from SENSYS TDS/TDD Manual V1.02, Chapter 11 (page 24)
TDS_ERROR_BITS: dict[int, str] = {
    0: "ADC1 Data Loss",
    1: "ADC2 Data Loss",
    2: "ACC1 Data Loss",
    3: "ACC2 Data Loss",
    4: "SYNC Data Loss",
    5: "Flood Sensor",
    6: "Pressure Sensor Data Loss",
    16: "Power Supply Error 3.3 V",
    17: "Power Supply Error 1.8 V",
    18: "Power Supply Error 2.5 V",
    19: "Power Supply Error 6.0 V",
    20: "+Vsensor Error",
    21: "-Vsensor Error",
    22: "Supply Voltage Error",
}

# STYPE values from Manual V1.02, Chapter 7.3 (page 14)
STYPE_TEMPERATURE = 0
STYPE_TMI = 3
STYPE_MAGNETIC_3D = 4


class ParseStatus(Enum):
    OK_MAGNETIC_3D = "ok_magnetic_3d"
    OK_TEMPERATURE = "ok_temperature"
    OK_TMI = "ok_tmi"
    OK_ERROR_FRAME = "ok_error_frame"
    IGNORED = "ignored"
    CHECKSUM_ERROR = "checksum_error"
    PARSE_ERROR = "parse_error"
    INVALID_VALUE = "invalid_value"


@dataclass(frozen=True, slots=True)
class MagneticSample:
    """Single 3-axis magnetic sample from a $PSEND (STYPE=4) sentence."""
    sensor_timestamp_us: int
    bx_tesla: float
    by_tesla: float
    bz_tesla: float
    sensor_index: int = 1


@dataclass(frozen=True, slots=True)
class TemperatureSample:
    """Single temperature sample from a $PSEND (STYPE=0) sentence."""
    sensor_timestamp_us: int
    temperature_c: float
    sensor_index: int = 1


@dataclass(frozen=True, slots=True)
class ErrorFrame:
    """Decoded $PSENE hardware error report."""
    device_index: int
    error_flags: int
    descriptions: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class ParseResult:
    status: ParseStatus
    magnetic: Optional[MagneticSample] = None
    temperature: Optional[TemperatureSample] = None
    error_frame: Optional[ErrorFrame] = None
    detail: str = ""


def compute_nmea_checksum(payload: str) -> str:
    """Compute standard NMEA-0183 XOR checksum over the payload between '$' and '*'."""
    xor_val = 0
    for ch in payload:
        xor_val ^= ord(ch)
    return f"{xor_val:02X}"


def verify_nmea_checksum(sentence: str) -> tuple[bool, str]:
    """Validate an NMEA sentence of the form '$<payload>*<CHK>'.

    Returns (is_valid, payload_without_dollar_and_checksum).
    """
    stripped = sentence.strip()
    if not stripped.startswith("$"):
        return False, ""

    star_idx = stripped.rfind("*")
    if star_idx == -1 or star_idx + 3 > len(stripped):
        return False, ""

    payload = stripped[1:star_idx]
    checksum_str = stripped[star_idx + 1:star_idx + 3].upper()
    if len(checksum_str) != 2:
        return False, ""

    try:
        int(checksum_str, 16)
    except ValueError:
        return False, ""

    expected = compute_nmea_checksum(payload)
    return checksum_str == expected, payload


def format_psend_3d(
    timestamp_us: int,
    bx_tesla: float,
    by_tesla: float,
    bz_tesla: float,
    sensor_index: int = 1,
) -> str:
    """Format a spec-compliant SENSYS ASCII $PSEND 3D-magnetic sentence with checksum."""
    payload = (
        f"PSEND,{int(timestamp_us)},{STYPE_MAGNETIC_3D},{int(sensor_index)},"
        f"{bx_tesla:.9e},{by_tesla:.9e},{bz_tesla:.9e}"
    )
    chk = compute_nmea_checksum(payload)
    return f"${payload}*{chk}\r\n"


def format_psene(device_index: int, error_flags: int) -> str:
    """Format a spec-compliant SENSYS ASCII $PSENE error sentence with checksum."""
    payload = f"PSENE,{int(device_index)},{int(error_flags):X}"
    chk = compute_nmea_checksum(payload)
    return f"${payload}*{chk}\r\n"


def decode_error_flags(error_flags: int) -> tuple[str, ...]:
    """Decode a 32-bit TDS error bitmask into human-readable descriptions."""
    if error_flags == 0:
        return ()

    messages: list[str] = []
    for bit in range(32):
        if error_flags & (1 << bit):
            desc = TDS_ERROR_BITS.get(bit, f"Unknown Error Bit {bit}")
            messages.append(desc)
    return tuple(messages)


def parse_line(line: str, require_checksum: bool = True) -> ParseResult:
    """Parse one ASCII line from SENSYS TDS/TDD."""
    stripped = line.strip()
    if not stripped:
        return ParseResult(ParseStatus.IGNORED)

    if not stripped.startswith("$PSEND") and not stripped.startswith("$PSENE"):
        return ParseResult(ParseStatus.IGNORED, detail=stripped)

    if require_checksum:
        ok, payload = verify_nmea_checksum(stripped)
        if not ok:
            return ParseResult(ParseStatus.CHECKSUM_ERROR, detail=stripped)
    else:
        payload = stripped[1:].split("*", 1)[0]

    parts = payload.split(",")
    header = parts[0]

    if header == "PSENE":
        if len(parts) < 3:
            return ParseResult(ParseStatus.PARSE_ERROR, detail=stripped)
        try:
            device_index = int(parts[1])
            flags = int(parts[2], 16)
        except ValueError:
            return ParseResult(ParseStatus.PARSE_ERROR, detail=stripped)
        descriptions = decode_error_flags(flags)
        return ParseResult(
            ParseStatus.OK_ERROR_FRAME,
            error_frame=ErrorFrame(device_index, flags, descriptions),
        )

    if header == "PSEND":
        if len(parts) < 5:
            return ParseResult(ParseStatus.PARSE_ERROR, detail=stripped)
        try:
            timestamp_us = int(parts[1])
            stype = int(parts[2])
            sindex = int(parts[3])
        except ValueError:
            return ParseResult(ParseStatus.PARSE_ERROR, detail=stripped)

        if stype == STYPE_MAGNETIC_3D:
            if len(parts) < 7:
                return ParseResult(ParseStatus.PARSE_ERROR, detail=stripped)
            # Empty fields mean invalid sample per manual page 14
            if not parts[4] or not parts[5] or not parts[6]:
                return ParseResult(ParseStatus.INVALID_VALUE, detail=stripped)
            try:
                bx = float(parts[4])
                by = float(parts[5])
                bz = float(parts[6])
            except ValueError:
                return ParseResult(ParseStatus.PARSE_ERROR, detail=stripped)

            if not (math.isfinite(bx) and math.isfinite(by) and math.isfinite(bz)):
                return ParseResult(ParseStatus.INVALID_VALUE, detail=stripped)

            return ParseResult(
                ParseStatus.OK_MAGNETIC_3D,
                magnetic=MagneticSample(
                    sensor_timestamp_us=timestamp_us,
                    bx_tesla=bx,
                    by_tesla=by,
                    bz_tesla=bz,
                    sensor_index=sindex,
                ),
            )

        if stype == STYPE_TEMPERATURE:
            if not parts[4]:
                return ParseResult(ParseStatus.INVALID_VALUE, detail=stripped)
            try:
                temp_c = float(parts[4])
            except ValueError:
                return ParseResult(ParseStatus.PARSE_ERROR, detail=stripped)
            if not math.isfinite(temp_c):
                return ParseResult(ParseStatus.INVALID_VALUE, detail=stripped)
            return ParseResult(
                ParseStatus.OK_TEMPERATURE,
                temperature=TemperatureSample(timestamp_us, temp_c, sindex),
            )

        if stype == STYPE_TMI:
            return ParseResult(ParseStatus.OK_TMI, detail=stripped)

        return ParseResult(ParseStatus.IGNORED, detail=stripped)

    return ParseResult(ParseStatus.IGNORED, detail=stripped)
