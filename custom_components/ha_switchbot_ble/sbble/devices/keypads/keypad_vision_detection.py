"""Standard Vision detection settings: one write, verified three-field readback.

Protocol reference: Aggro600/SwitchBot-Keypad-Manager (MIT); see
docs/keypad-vision-detection.md. No schedule changes or automatic retries.
"""
from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from dataclasses import dataclass

from .keypad_vision_settings import decode_setting

OPTIONS = {
    "detection_sensitivity": {"low": 1, "medium": 2, "high": 3},
    "detection_trigger": {"auto": 1, "manual": 2},
    "deactivation_interval": {"0": 0, "5": 5, "15": 15, "30": 30, "60": 60},
}
REGISTERS = {"detection_sensitivity": "08", "detection_trigger": "0A",
             "deactivation_interval": "0B"}
GROUPS = ("sensitivity", "trigger", "interval")


@dataclass
class DetectionAttempt:
    status: str = "pending"
    before: dict[str, str | int] | None = None
    after: dict[str, str | int] | None = None
    write_attempted: bool = False


def detection_command(field: str, option: str) -> str:
    if not isinstance(field, str) or not isinstance(option, str):
        raise ValueError("Unsupported detection field or option")
    if field not in OPTIONS or option not in OPTIONS[field]:
        raise ValueError("Unsupported detection field or option")
    return f"570F5201{REGISTERS[field]}{OPTIONS[field][option]:02X}"


async def read_detection(request: Callable[[str], Awaitable[bytes]]) -> dict[str, str | int] | None:
    values = {}
    for field, group in zip(REGISTERS, GROUPS, strict=True):
        reply = await request(f"570F5301{REGISTERS[field]}")
        try:
            decoded = decode_setting(group, reply)
        except ValueError:
            return None
        value = decoded[field]
        if value is None:
            return None
        # Preserve schedule as a readable value but do not modify it.
        if str(value) not in OPTIONS[field] and not (
            field == "detection_trigger" and value == "schedule"
        ):
            return None
        values[field] = value
    return values


async def change_detection(
    request: Callable[[str], Awaitable[bytes]], field: str, option: str,
    *, timeout: float = 20.0, attempt: DetectionAttempt | None = None,
) -> DetectionAttempt:
    command = detection_command(field, option)
    if attempt is None:
        attempt = DetectionAttempt()
    elif attempt != DetectionAttempt():
        raise ValueError("Detection attempt must be fresh")
    value = OPTIONS[field][option] if field == "deactivation_interval" else option
    try:
        async with asyncio.timeout(timeout):
            attempt.before = await read_detection(request)
            if attempt.before is None:
                attempt.status = "invalid_pre_read"
                return attempt
            if attempt.before["detection_trigger"] == "schedule":
                attempt.status = "schedule_active"
                attempt.after = dict(attempt.before)
                return attempt
            if attempt.before[field] == value:
                attempt.after = dict(attempt.before)
                attempt.status = "unchanged"
                return attempt
            expected = attempt.before | {field: value}
            attempt.write_attempted = True
            reply = await request(command)
            if reply[:1] != bytes((1,)):
                attempt.status = "write_unconfirmed"
                return attempt
            attempt.after = await read_detection(request)
            if attempt.after is None:
                attempt.status = "invalid_readback"
            else:
                attempt.status = "verified" if attempt.after == expected else "mismatch"
    except TimeoutError:
        attempt.status = "timeout"
    except asyncio.CancelledError:
        attempt.status = "cancelled"
        raise
    except Exception:
        attempt.status = "transport_error"
        raise
    return attempt
