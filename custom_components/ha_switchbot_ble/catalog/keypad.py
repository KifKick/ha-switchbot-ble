"""Keypads. Keypad / Keypad Touch: settings, actions, history; protocol in docs/keypad.md.

Passcode and NFC card management is in panel/keypad.py (the panel's Keypad tab).
"""

from __future__ import annotations

from dataclasses import replace
from typing import Any

from homeassistant.components.binary_sensor import BinarySensorDeviceClass as B
from homeassistant.components.sensor import SensorDeviceClass
from homeassistant.const import UnitOfTime

from ..button import refresh_button
from ..entity import ButtonDesc, EventDesc
from ..event import HistoryEvent
from ..sbble import Model as M
from ..sbble.devices.keypads.keypad_base import BACKLIGHT_MODES, LOCK_BUTTON_MODES, KeypadBase
from ..sbble.devices.keypads.keypad_history import KEYPAD_EVENT_TYPES
from ..sbble.devices.keypads.keypad_vision_detection import OPTIONS as DETECTION_OPTIONS
from ..sbble.devices.keypads.keypad_vision_volume import VOLUME_LEVELS
from ..storage import entry_store
from .base import (
    CONFIG,
    ModelSpec,
    always,
    binary,
    charging,
    diag,
    dynamic,
    enum,
    keyed,
    problem,
    setting_number,
    setting_select,
    setting_switch,
)

# --- status from the advertisement, shared with the common set ---------------------

STATUS_BINARY_SENSORS = keyed(
    problem("lockout", cat=None),
    problem("passcode_locked_out", cat=None, on=False),
    problem("nfc_locked_out", cat=None, on=False),
    problem("fingerprint_locked_out", cat=None, on=False),
    binary("tamper_alarm", B.TAMPER, cat=None),
    binary("duress_alarm", B.SAFETY, cat=None),
    charging(),
)

STATUS_SENSORS = keyed(
    diag("event_counter", on=False),
    diag("passcodes_count"),
    diag("nfc_cards_count"),
)


async def read_keypad(device: KeypadBase, first: bool = False) -> dict[str, int]:
    """Settings and credential counts; the first read also sets the clock."""
    if first:
        await device.sync_time()
    await device.get_settings()
    return await device.get_credential_counts()


def _action(key: str, press) -> ButtonDesc:
    return ButtonDesc(key=key, translation_key=key, entity_category=CONFIG,
                      add="always", press_fn=press)


def _credential_name(entity: Any, record: dict[str, Any], attrs: dict[str, Any]) -> None:
    kind = {"passcode": "passcodes", "nfc": "cards"}.get(record["source"])
    if kind and record.get("credential_id") is not None:
        item = entry_store(entity.hass).section(
            entity.coordinator.config_entry.entry_id, kind
        ).get(str(record["credential_id"]), {})
        attrs["credential_name"] = item.get("name", "") if item else None


ENTITIES = (
    *dynamic(*STATUS_SENSORS.values()),
    setting_switch("keypad_enabled", lambda d, v: d.set_keypad_enabled(v)),
    setting_switch("tamper_alarm_enabled", lambda d, v: d.set_tamper_alarm(v)),
    setting_switch("sound_enabled", lambda d, v: d.set_backlight_and_sound(sound=v)),
    setting_select("backlight_mode", BACKLIGHT_MODES.values(),
                   lambda d, v: d.set_backlight_and_sound(mode=v)),
    setting_select("lock_button_mode", LOCK_BUTTON_MODES.values(),
                   lambda d, v: d.set_lock_button(v)),
    setting_number("lock_button_time", 1, 600, lambda d, v: d.set_lock_button("timed", int(v))),
    _action("cancel_passcode_lockout", lambda d: d.cancel_lockout("passcode")),
    _action("cancel_nfc_lockout", lambda d: d.cancel_lockout("nfc")),
    _action("clear_tamper_alarm", lambda d: d.clear_tamper_alarm()),
    _action("cancel_duress_alarm", lambda d: d.cancel_duress_alarm()),
    _action("sync_time", lambda d: d.sync_time()),
    refresh_button("-refresh_settings", read_keypad),
    EventDesc(
        key="keypad_history",
        translation_key="keypad_history",
        event_types=list(KEYPAD_EVENT_TYPES),
        add="always",
        cls=HistoryEvent,
        trigger_fn=lambda d: tuple(
            d.get(k) for k in ("event_counter", "lockout", "tamper_alarm", "duress_alarm")
        ),
        read_fn=lambda dev, after: dev.get_log_records(after_key=after),
        read_delay=3.0,
        enrich_fn=_credential_name,
    ),
)

def _volume_control(channel: str):
    async def set_volume(device, value):
        await device.set_vision_volume(channel, value)

    return replace(setting_select(
        f"vision_{channel}_control", VOLUME_LEVELS, set_volume,
        data_key=f"vision_{channel}", entity_registry_enabled_default=False,
    ), add="always")


def _detection_control(field: str):
    async def set_detection(device, value):
        await device.set_vision_detection(field, value)

    def valid_snapshot(data):
        return all(str(data.get(f"vision_{key}")) in options
                   for key, options in DETECTION_OPTIONS.items())

    return replace(setting_select(
        f"vision_{field}_control", DETECTION_OPTIONS[field], set_detection,
        data_key=f"vision_{field}", entity_registry_enabled_default=False,
        value_fn=lambda d, v: str(v) if (
            valid_snapshot(d.data) and str(v) in DETECTION_OPTIONS[field]
        ) else None,
    ), add="always")


VISION_ENTITIES = (
    _volume_control("voice_volume"),
    _volume_control("signal_tone_volume"),
    # These explicit-read settings belong to the model, even before a read.
    # Register them on every load; unknown values remain unknown until read.
    *always(
        enum("vision_backlight_mode", ("off", "auto", "on")),
        diag("vision_backlight_level"),
        binary("vision_key_tone"),
        enum("vision_detection_sensitivity", ("low", "medium", "high")),
        enum("vision_detection_trigger", ("auto", "manual", "schedule")),
        diag("vision_deactivation_interval", device_class=SensorDeviceClass.DURATION,
             native_unit_of_measurement=UnitOfTime.SECONDS),
        enum("vision_voice_volume", ("mute", "low", "medium", "high")),
        enum("vision_signal_tone_volume", ("mute", "low", "medium", "high")),
        enum("vision_voice_language", ("english", "german")),
    ),
    enum("vision_settings_status", ("not_read", "reading", "complete", "partial", "busy",
         "invalid_response", "timeout", "transport_error", "cleanup_failed", "cancelled"),
         add="always", value_fn=lambda _d, v: v or "not_read"),
    diag("vision_settings_last_attempt", device_class=SensorDeviceClass.TIMESTAMP, add="always"),
    refresh_button("-refresh_vision_settings", lambda d: d.read_vision_settings()),
)


# The standard Vision returns these fields, but the official app does not
# expose them. Keep them as opt-in diagnostics, not confirmed capabilities.
VISION_UNVERIFIED = frozenset((
    "vision_backlight_mode", "vision_backlight_level", "vision_key_tone",
))
VISION_STANDARD_ENTITIES = tuple(
    replace(item, entity_registry_enabled_default=False)
    if item.key in VISION_UNVERIFIED else item
    for item in VISION_ENTITIES
) + tuple(_detection_control(field) for field in DETECTION_OPTIONS)


SPECS = (
    *(
        ModelSpec(type_, model, ENTITIES, refresh=read_keypad)
        for model, type_ in ((M.KEYPAD, "keypad"), (M.KEYPAD_TOUCH, "keypad_touch"))
    ),
    ModelSpec("keypad_vision", M.KEYPAD_VISION, VISION_STANDARD_ENTITIES),
    ModelSpec("keypad_vision_pro", M.KEYPAD_VISION_PRO, VISION_ENTITIES),
)
