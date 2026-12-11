"""Vision settings catalogue: manual-only reads and opt-in controls."""
from __future__ import annotations

import asyncio
import json
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

from homeassistant.const import Platform
import pytest

from custom_components.ha_switchbot_ble import entity as entity_mod
from custom_components.ha_switchbot_ble.catalog import BY_MODEL
from custom_components.ha_switchbot_ble.sbble import Model
from custom_components.ha_switchbot_ble.sbble.devices.keypads.keypad_vision_detection import OPTIONS
from custom_components.ha_switchbot_ble.sbble.devices.keypads.keypad_vision_settings import (
    SETTINGS_KEYS,
)


@pytest.mark.parametrize("model", [Model.KEYPAD_VISION, Model.KEYPAD_VISION_PRO])
def test_vision_catalog(model):
    spec = BY_MODEL[model]
    assert spec.refresh is None
    items = [item for item in spec.entities if item.key.startswith("vision_")
             and item.platform != Platform.SELECT]
    assert {item.key for item in items if item.add == "always" and item.key not in {
        "vision_settings_status", "vision_settings_last_attempt"
    }} == {
        f"vision_{key}" for key in SETTINGS_KEYS
    }
    assert all(item.set_fn is None and item.poll_fn is None for item in items)
    disabled = {item.key for item in items if not item.entity_registry_enabled_default}
    assert disabled == (
        {"vision_backlight_mode", "vision_backlight_level", "vision_key_tone"}
        if model == Model.KEYPAD_VISION else set()
    )
    button = next(item for item in spec.items(Platform.BUTTON) if item.key == "refresh_settings")
    device = SimpleNamespace(read_vision_settings=AsyncMock())
    asyncio.run(button.press_fn(device))
    device.read_vision_settings.assert_awaited_once_with()
    assert not spec.items(Platform.SWITCH)
    assert not spec.items(Platform.NUMBER)
    controls = spec.items(Platform.SELECT)
    assert len(controls) == (5 if model == Model.KEYPAD_VISION else 2)
    for control in controls:
        assert not control.entity_registry_enabled_default
        assert not control.assumed and control.poll_fn is None
        assert control.add == "always"
        assert control.add_when is None
        field = control.dkey.removeprefix("vision_")
        if field in OPTIONS:
            assert model == Model.KEYPAD_VISION
            assert control.options == list(OPTIONS[field])
            target = SimpleNamespace(set_vision_detection=AsyncMock())
            option = control.options[0]
            asyncio.run(control.set_fn(target, option))
            target.set_vision_detection.assert_awaited_once_with(field, option)
        else:
            assert control.dkey in ("vision_voice_volume", "vision_signal_tone_volume")
            assert control.options == ["mute", "low", "medium", "high"]
            target = SimpleNamespace(set_vision_volume=AsyncMock())
            asyncio.run(control.set_fn(target, "low"))
            target.set_vision_volume.assert_awaited_once_with(field, "low")
    assert len({item.uid.format(key=item.key, channel=None)
                for item in (*items, *controls)}) == len(items) + len(controls)
    root = Path(__file__).parents[1] / "custom_components/ha_switchbot_ble/translations"
    for lang in ("en", "en-GB"):
        translations = json.loads((root / f"{lang}.json").read_text())["entity"]
        for item in (*items, *controls):
            translated = translations[item.platform.value][item.translation_key]
            assert translated["name"]
            if getattr(item, "options", None):
                assert set(item.options) == set(translated["state"])


@pytest.mark.parametrize("model", [Model.KEYPAD_VISION, Model.KEYPAD_VISION_PRO])
def test_vision_settings_entities_survive_reload(model):
    """Register the same entities with an empty snapshot on every setup."""
    from bleak.backends.device import BLEDevice

    from custom_components.ha_switchbot_ble.binary_sensor import DescribedBinarySensor
    from custom_components.ha_switchbot_ble.select import DescribedSelect
    from custom_components.ha_switchbot_ble.sensor import DescribedSensor

    spec = BY_MODEL[model]
    expected = {item.key for item in spec.entities if item.key.startswith("vision_")}
    baseline = {
        "vision_backlight_mode": "on", "vision_backlight_level": 5,
        "vision_key_tone": False, "vision_detection_sensitivity": "high",
        "vision_detection_trigger": "auto", "vision_deactivation_interval": 0,
        "vision_voice_volume": "mute", "vision_signal_tone_volume": "medium",
        "vision_voice_language": "english",
    }

    def setup():
        ble = BLEDevice("AA:BB:CC:DD:EE:FF", "test", {})
        device = spec.device_cls(ble, key_id="ab", encryption_key="00" * 16)
        device.data = {}
        coordinator = SimpleNamespace(
            spec=spec, device=device, channels=(None,), ble_device=ble,
            base_unique_id="aabbccddeeff", device_name="Test", model=model,
            data_for=lambda _channel: device.data, available=True,
        )
        added = []
        entry = SimpleNamespace(async_on_unload=lambda _: None)
        for platform, cls in (
            (Platform.SENSOR, DescribedSensor),
            (Platform.BINARY_SENSOR, DescribedBinarySensor),
            (Platform.SELECT, DescribedSelect),
        ):
            entity_mod.async_add_catalog_entities(
                coordinator, entry, platform, cls, lambda ents: added.extend(ents)
            )
        return device, {e.entity_description.key: e for e in added
                        if e.entity_description.key.startswith("vision_")}

    device, entities = setup()
    assert set(entities) == expected
    assert entities["vision_settings_status"].value == "not_read"
    assert all(e.value is None for key, e in entities.items()
               if key != "vision_settings_status")
    assert entities["vision_key_tone"].is_on is None
    device.data.update(baseline)
    assert entities["vision_key_tone"].is_on is False
    assert entities["vision_voice_volume_control"].current_option == "mute"
    assert entities["vision_deactivation_interval"].value == 0
    if model == Model.KEYPAD_VISION:
        assert entities["vision_deactivation_interval_control"].current_option == "0"
        assert entities["vision_detection_trigger_control"].current_option == "auto"
    device.data.clear()
    assert all(e.value is None for key, e in entities.items()
               if key != "vision_settings_status")
    _, reloaded = setup()
    assert set(reloaded) == expected
    assert {key: e.unique_id for key, e in reloaded.items()} == {
        key: e.unique_id for key, e in entities.items()
    }
    assert all(e.value is None for key, e in reloaded.items()
               if key != "vision_settings_status")


@pytest.mark.parametrize("model", [Model.KEYPAD_VISION, Model.KEYPAD_VISION_PRO])
def test_panel_preserves_vision_sensor_classification(model):
    from custom_components.ha_switchbot_ble.panel.devices import _kind

    spec = BY_MODEL[model]
    device = MagicMock(spec=spec.device_cls)
    device.data = {}
    entry = SimpleNamespace(runtime_data=SimpleNamespace(
        model=model, spec=spec, device=device, connectable=True,
    ))
    assert _kind(entry) == "sensor"


def test_vision_diagnostics_is_filtered():
    from unittest.mock import patch

    from bleak.backends.device import BLEDevice

    from custom_components.ha_switchbot_ble import diagnostics

    spec = BY_MODEL[Model.KEYPAD_VISION]
    device = spec.device_cls(BLEDevice("AA:BB:CC:DD:EE:FF", "test", {}), key_id="ab",
                             encryption_key="00" * 16)
    device._vision_read_report = {"status": "complete", "replies": {
        "backlight": {"status": 1, "length": 4, "fields": [2, 3, 2]},
    }, "failed_group": None}
    entry = MagicMock()
    entry.runtime_data = SimpleNamespace(device=device, ble_device=device.ble_device,
                                         connectable=True)
    entry.as_dict.return_value = {"data": {"key_id": "ab", "encryption_key": "test"}}
    with patch.object(diagnostics.bluetooth, "async_last_service_info", return_value=None):
        result = asyncio.run(diagnostics.async_get_config_entry_diagnostics(MagicMock(), entry))
    assert result["vision_settings_read"] == device.vision_read_report
    assert result["vision_volume_write"] is None
    assert result["vision_detection_write"] is None
    assert result["entry"]["data"]["encryption_key"] != "test"
    assert set(result["vision_settings_read"]) == {"status", "replies", "failed_group"}

def test_detection_select_values_and_availability():
    controls = [item for item in BY_MODEL[Model.KEYPAD_VISION].items(Platform.SELECT)
                if item.dkey.removeprefix("vision_") in OPTIONS]
    device = SimpleNamespace(data={
        "vision_detection_sensitivity": "high", "vision_detection_trigger": "auto",
        "vision_deactivation_interval": 0,
    })
    for item in controls:
        assert item.value_fn(device, device.data[item.dkey]) == str(device.data[item.dkey])
    for bad in ("schedule", None):
        device.data["vision_detection_trigger"] = bad
        for item in controls:
            assert item.value_fn(device, device.data[item.dkey]) is None
    device.data["vision_detection_trigger"] = "auto"
    device.data["vision_deactivation_interval"] = 10
    for item in controls:
        assert item.value_fn(device, device.data[item.dkey]) is None
