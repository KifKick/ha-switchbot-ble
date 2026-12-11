"""What Keypad Vision and Keypad Vision Pro share (encrypted like a lock).

Advertisement, manufacturer data (13+ bytes): 6 sequence number (changes with
every event), 7 bit 7 charging / bits 0-6 battery, 8 bit 0 lockout, bit 1
tamper, bit 2 duress, bit 6 high / bit 7 low temperature, 12 bit 3 doorbell,
bits 0-2 doorbell counter; 13 the motion sensor (per model).

``5702`` basic info: 1 battery, 2 firmware, 9 tamper alarm on, 11 backlight
level, 14 charging bits (per model). Passcodes are added like on the Keypad
(``570f5202 02``, payload ``FF 00 <length> <digits>``).
"""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime
import logging
from typing import Any, ClassVar

from ...core.connection import RETRY_ERRORS, ReadCleanupError
from ...core.const import Model
from ...core.device import EncryptedDevice
from ...core.errors import OperationError
from .keypad_base import PASSCODE, PASSCODE_RE, packets
from .keypad_vision_detection import (
    OPTIONS as DETECTION_OPTIONS,
    DetectionAttempt,
    change_detection,
    detection_command,
)
from .keypad_vision_settings import SETTINGS_KEYS, SettingsRead, read_settings
from .keypad_vision_volume import CHANNELS, VolumeAttempt, change_volume, volume_command

_LOGGER = logging.getLogger(__name__)


def parse_vision_common(mfr: bytes | None) -> dict[str, Any]:
    if mfr is None or len(mfr) < 14:
        return {}
    return {
        "sequence_number": mfr[6],
        "battery_charging": bool(mfr[7] & 0x80),
        "battery": mfr[7] & 0x7F,
        "lockout_alarm": bool(mfr[8] & 0x01),
        "tamper_alarm": bool(mfr[8] & 0x02),
        "duress_alarm": bool(mfr[8] & 0x04),
        "low_temperature": bool(mfr[8] & 0x80),
        "high_temperature": bool(mfr[8] & 0x40),
        "doorbell": bool(mfr[12] & 0x08),
        "doorbell_seq": mfr[12] & 0x07,
    }


class KeypadVisionBase(EncryptedDevice):
    """Keypad Vision / Vision Pro."""

    refresh_on_sequence = True

    charging_mask: ClassVar[int]  # basic info byte 14

    _vision_reading = False
    _vision_read_report: dict[str, Any] | None = None
    _vision_volume_report: dict[str, Any] | None = None
    _vision_detection_report: dict[str, Any] | None = None

    def _publish_vision_settings(self, status: str, result: SettingsRead | None = None) -> None:
        # Separate keys from basic info and deliberately replace missing values.
        # Device.merge preserves old values on None, which is wrong here.
        values = result.values if result is not None else {}
        self.data = {
            **self.data,
            **{f"vision_{key}": values.get(key) for key in SETTINGS_KEYS},
            "vision_settings_status": status,
            "vision_settings_last_attempt": (
                datetime.now(UTC) if status != "reading" else self.data.get("vision_settings_last_attempt")
            ),
        }
        self._vision_read_report = {
            "status": status,
            "failed_group": result.failed_group if result else None,
            "replies": result.replies if result else {},
        }
        self.notify()

    @property
    def vision_read_report(self) -> dict[str, Any] | None:
        """Latest bounded settings diagnostic; never credentials or full packets."""
        return self._vision_read_report

    async def read_vision_settings(self) -> None:
        """Explicit read only; no additional startup or advertisement polling."""
        if self._vision_reading:
            raise OperationError("Settings read or write already in progress")
        self._vision_reading = True
        status, result = "transport_error", None
        try:
            self._publish_vision_settings("reading")
            async with self._conn.exclusive_read() as acquired:
                if not acquired:
                    status = "busy"
                    return
                async def request(command: str) -> bytes:
                    # We already own the connection lock for the entire sequence.
                    return await self._exchange(bytes.fromhex(command))
                result = SettingsRead()
                await read_settings(request, result=result)
                status = result.error or ("complete" if result.complete else "partial")
        except ReadCleanupError:
            status = "cleanup_failed"
            raise
        except asyncio.CancelledError:
            status = "cancelled"
            raise
        except (*RETRY_ERRORS, OperationError, OSError) as err:
            status = "transport_error"
            raise OperationError("Keypad settings transport failed") from err
        finally:
            self._vision_reading = False
            self._publish_vision_settings(status, result)

    @property
    def vision_volume_report(self) -> dict[str, Any] | None:
        """Last explicit volume operation, separate from the full read report."""
        return self._vision_volume_report

    async def set_vision_volume(self, channel: str, value: str) -> None:
        """Explicit targeted write, with fresh pre-read and verified readback."""
        volume_command(channel, value)  # validate before acquiring any resources
        if self._vision_reading:
            raise OperationError("Settings read or write already in progress")
        self._vision_reading = True
        attempt = VolumeAttempt()
        status = "transport_error"
        values: dict[str, str] | None = None
        preserve = False
        try:
            async with self._conn.exclusive_read() as acquired:
                if not acquired:
                    status = "busy"
                    preserve = True
                    raise OperationError("Keypad busy; finish other Bluetooth activity first")

                async def request(command: str) -> bytes:
                    return await self._exchange(bytes.fromhex(command))

                await change_volume(request, channel, value, attempt=attempt)
            # The context manager must finish cleanup before values are published.
            status = attempt.status
            if status in ("verified", "unchanged", "mismatch"):
                values = attempt.after
            if status not in ("verified", "unchanged"):
                raise OperationError(
                    f"Volume change not verified ({status}); return the SwitchBot app "
                    "to its main screen and refresh settings before trying again"
                )
        except ReadCleanupError:
            status = "cleanup_failed"
            raise
        except asyncio.CancelledError:
            status = "cancelled"
            raise
        except OperationError:
            # Transport OperationErrors may arise before any acknowledgement.
            raise
        except (*RETRY_ERRORS, OSError, ValueError) as err:
            status = "transport_error"
            raise OperationError("Keypad volume transport failed; refresh settings first") from err
        finally:
            self._vision_volume_report = {
                "status": status,
                "channel": channel,
                "requested": value,
                "write_attempted": attempt.write_attempted,
                "before": attempt.before,
                "after": attempt.after,
            }
            if not preserve:
                self.data = {
                    **self.data,
                    **{f"vision_{key}": values.get(key) if values else None for key in CHANNELS},
                }
            self._vision_reading = False
            self.notify()

    @property
    def vision_detection_report(self) -> dict[str, Any] | None:
        """Last explicit detection setting transaction."""
        return self._vision_detection_report

    async def set_vision_detection(self, field: str, option: str) -> None:
        """Standard Vision only; no writes when scheduled recognition is active."""
        detection_command(field, option)
        if self.model != Model.KEYPAD_VISION:
            raise OperationError("Detection controls not validated for this model")
        if self._vision_reading:
            raise OperationError("Settings read or write already in progress")
        self._vision_reading = True
        attempt = DetectionAttempt()
        status = "transport_error"
        values: dict[str, str | int] | None = None
        preserve = False
        try:
            async with self._conn.exclusive_read() as acquired:
                if not acquired:
                    status = "busy"
                    preserve = True
                    raise OperationError("Keypad busy; finish other Bluetooth activity first")

                async def request(command: str) -> bytes:
                    return await self._exchange(bytes.fromhex(command))

                await change_detection(request, field, option, attempt=attempt)
            status = attempt.status
            if status in ("verified", "unchanged", "mismatch", "schedule_active"):
                values = attempt.after
            if status == "schedule_active":
                raise OperationError("Custom recognition schedule active; use the SwitchBot app")
            if status not in ("verified", "unchanged"):
                raise OperationError(
                    f"Detection change not verified ({status}); return the SwitchBot app "
                    "to its main screen and refresh settings before trying again"
                )
        except ReadCleanupError:
            status = "cleanup_failed"
            raise
        except asyncio.CancelledError:
            status = "cancelled"
            raise
        except OperationError:
            raise
        except (*RETRY_ERRORS, OSError, ValueError) as err:
            status = "transport_error"
            raise OperationError("Keypad detection transport failed; refresh settings first") from err
        finally:
            self._vision_detection_report = {
                "status": status,
                "field": field,
                "requested": option,
                "write_attempted": attempt.write_attempted,
                "before": attempt.before,
                "after": attempt.after,
            }
            if not preserve:
                self.data = {
                    **self.data,
                    **{f"vision_{key}": values.get(key) if values else None
                       for key in DETECTION_OPTIONS},
                }
            self._vision_reading = False
            self.notify()

    async def read_basic_info(self) -> dict[str, Any]:
        r = await self.command("5702", "reading basic info", min_length=15)
        return {
            "battery": r[1] & 0x7F,
            "firmware": r[2] / 10.0,
            "tamper_alarm_enabled": bool(r[9]),
            "backlight_level": r[11],
            "battery_charging": bool(r[14] & self.charging_mask),
        }

    async def add_password(self, password: str) -> bool:
        """Add a permanent passcode (6-12 digits); False when the keypad refuses."""
        if not PASSCODE_RE.fullmatch(password):
            raise ValueError("Password must be 6-12 digits.")
        digits = bytes(int(ch) for ch in password)
        for packet in packets(f"{PASSCODE}02", bytes((0xFF, 0x00, len(digits))) + digits):
            if (await self.request(packet))[:1] != b"\x01":
                return False
        return True
