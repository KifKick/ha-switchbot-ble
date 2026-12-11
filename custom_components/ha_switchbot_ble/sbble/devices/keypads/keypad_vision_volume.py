"""Single-channel Vision volume transaction with verified readback.

Protocol reference: Aggro600/SwitchBot-Keypad-Manager (MIT, copyright 2026
Aggro600); see docs/keypad-vision-settings.md for notice. The controls
remain opt-in pending physical write validation.
"""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from dataclasses import dataclass

from .keypad_vision_settings import decode_setting

VOLUME_READ = "570F53010C"
VOLUME_LEVELS = ("mute", "low", "medium", "high")
CHANNELS = {"signal_tone_volume": 1, "voice_volume": 2}


@dataclass
class VolumeAttempt:
    """Only one attempt. A dispatched write is potentially applied."""

    status: str = "pending"
    before: dict[str, str] | None = None
    after: dict[str, str] | None = None
    write_attempted: bool = False


def decode_volumes(reply: bytes) -> dict[str, str]:
    values = decode_setting("volume", reply)
    if any(v not in VOLUME_LEVELS for v in values.values()):
        raise ValueError("Unknown volume value")
    return values


def volume_command(channel: str, value: str) -> str:
    """Allowlist exactly two channels and four documented volume values."""
    if channel not in CHANNELS or value not in VOLUME_LEVELS:
        raise ValueError("Unsupported volume channel or level")
    return f"570F52010C{VOLUME_LEVELS.index(value) + 1:02X}{CHANNELS[channel]:02X}"


async def change_volume(
    request: Callable[[str], Awaitable[bytes]], channel: str, value: str,
    *, timeout: float = 20.0, attempt: VolumeAttempt | None = None,
) -> VolumeAttempt:
    """Read both channels, write once if necessary, read back both.

    Caller must own one bounded exclusive encrypted session with no command
    retries and confirmed cleanup. No reconnect or automatic rollback.
    A non-success acknowledgment does not prove the write did not apply.
    Cancellation and transport errors propagate; the caller-owned attempt
    records whether the write may have reached the device.
    """
    command = volume_command(channel, value)
    if attempt is None:
        attempt = VolumeAttempt()
    elif attempt != VolumeAttempt():
        raise ValueError("Volume attempt must be fresh")
    try:
        async with asyncio.timeout(timeout):
            reply = await request(VOLUME_READ)
            try:
                attempt.before = decode_volumes(reply)
            except ValueError:
                attempt.status = "invalid_pre_read"
                return attempt
            if attempt.before[channel] == value:
                attempt.after = dict(attempt.before)
                attempt.status = "unchanged"
                return attempt
            expected = attempt.before | {channel: value}
            attempt.write_attempted = True
            reply = await request(command)
            if reply[:1] != b"\x01":
                attempt.status = "write_unconfirmed"
                return attempt
            reply = await request(VOLUME_READ)
            try:
                attempt.after = decode_volumes(reply)
            except ValueError:
                attempt.status = "invalid_readback"
                return attempt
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
