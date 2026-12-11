"""Read-only Vision comfort settings.

Protocol reference: Aggro600/SwitchBot-Keypad-Manager, docs/PROTOCOL.md
and keypad_settings.py (MIT, copyright 2026 Aggro600). The decoding
and validation here are independent; Vision Pro is the reference hardware.
"""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import Any

SETTINGS_KEYS = (
    "backlight_mode", "backlight_level", "key_tone", "detection_sensitivity",
    "detection_trigger", "deactivation_interval", "voice_volume",
    "signal_tone_volume", "voice_language",
)

# Only documented non-credential settings. No writes or unknown registers.
READS = (
    ("backlight", "570F530104", 4),
    ("sensitivity", "570F530108", 2),
    ("trigger", "570F53010A", 2),
    ("interval", "570F53010B", 2),
    ("volume", "570F53010C", 3),
    ("language", "570F53010D", 2),
)


def _bounded(value: int, lo: int, hi: int) -> int | None:
    return value if lo <= value <= hi else None


def decode_setting(group: str, reply: bytes) -> dict[str, Any]:
    """Decode a successful reply, leaving unrecognised field values unknown.

    Lengths are minima: devices may append padding. Reject non-success status
    rather than treating a generic command success code as valid settings data.
    """
    minimum = next((n for name, _, n in READS if name == group), None)
    if minimum is None:
        raise ValueError("Unknown settings group")
    if len(reply) < minimum or reply[0] != 1:
        raise ValueError("Invalid settings response")
    if group == "backlight":
        return {
            "backlight_mode": {1: "off", 2: "auto", 3: "on"}.get(reply[1]),
            "backlight_level": _bounded(reply[2], 1, 5),
            "key_tone": {1: False, 2: True}.get(reply[3]),
        }
    if group == "sensitivity":
        return {"detection_sensitivity": {1: "low", 2: "medium", 3: "high"}.get(reply[1])}
    if group == "trigger":
        return {"detection_trigger": {1: "auto", 2: "manual", 3: "schedule"}.get(reply[1])}
    if group == "interval":
        return {"deactivation_interval": 0 if reply[1] == 0 else _bounded(reply[1], 5, 60)}
    if group == "volume":
        volumes = {1: "mute", 2: "low", 3: "medium", 4: "high"}
        return {"voice_volume": volumes.get(reply[1]), "signal_tone_volume": volumes.get(reply[2])}
    return {"voice_language": {1: "english", 4: "german"}.get(reply[1])}


@dataclass
class SettingsRead:
    """Results of one attempt only, never a merge with cached settings."""

    values: dict[str, Any] = field(default_factory=dict)
    replies: dict[str, dict[str, Any]] = field(default_factory=dict)
    failed_group: str | None = None
    error: str | None = None

    @property
    def complete(self) -> bool:
        return self.error is None and set(self.values) == set(SETTINGS_KEYS) and None not in self.values.values()


async def read_settings(
    request: Callable[[str], Awaitable[bytes]], *, timeout: float = 20.0,
    result: SettingsRead | None = None,
) -> SettingsRead:
    """Read the fixed allowlist once, stopping on a bad reply or timeout.

    The caller must own the transport workflow and supply a no-retry request;
    it is also responsible for connection cleanup and cancellation. This helper
    does not change connection state or schedule any background polling.
    """
    if result is None:
        result = SettingsRead()
    group = None
    try:
        async with asyncio.timeout(timeout):
            for group, command, minimum in READS:
                reply = await request(command)
                summary = result.replies[group] = {
                    "status": reply[0] if reply else None, "length": len(reply),
                }
                # Only retain the documented field positions of successful
                # settings replies, never trailing bytes or rejected payloads.
                if len(reply) >= minimum and reply[0] == 1:
                    summary["fields"] = list(reply[1:minimum])
                if reply[:1] == b"\x09":
                    result.failed_group, result.error = group, "busy"
                    break
                try:
                    result.values.update(decode_setting(group, reply))
                except ValueError:
                    result.failed_group, result.error = group, "invalid_response"
                    break
    except TimeoutError:
        result.failed_group, result.error = group, "timeout"
    except (Exception, asyncio.CancelledError):
        # Preserve the group for the caller's diagnostic snapshot, without
        # converting transport failures or cancellation into normal success.
        result.failed_group = group
        raise
    return result
