"""Diagnostics: the entry (keys redacted) and the last advertisement."""

from __future__ import annotations

from typing import Any

from homeassistant.components import bluetooth
from homeassistant.components.diagnostics import async_redact_data
from homeassistant.core import HomeAssistant

from .const import CONF_ENCRYPTION_KEY, CONF_KEY_ID
from .coordinator import SwitchbotConfigEntry
from .sbble.devices.keypads.keypad_vision_base import KeypadVisionBase


async def async_get_config_entry_diagnostics(
    hass: HomeAssistant, entry: SwitchbotConfigEntry
) -> dict[str, Any]:
    coordinator = entry.runtime_data
    result = {
        "entry": async_redact_data(entry.as_dict(), [CONF_KEY_ID, CONF_ENCRYPTION_KEY]),
        "service_info": bluetooth.async_last_service_info(
            hass, coordinator.ble_device.address, connectable=coordinator.connectable
        ),
    }
    if isinstance(coordinator.device, KeypadVisionBase):
        result["vision_settings_read"] = coordinator.device.vision_read_report
        result["vision_volume_write"] = coordinator.device.vision_volume_report
        result["vision_detection_write"] = coordinator.device.vision_detection_report
    return result
