"""Hub 2: temperature, humidity, light level 1-21, alerts (hub_base) and its display settings.

Beyond ``SensorHub`` (docs/hubs.md, section 2; SwitchBot app 10.12, no hub tested):

* ``570F5701`` reply bytes 2-5: reading backlight, touch-button light, auto
  brightness, alert tone (1 on); written with ``570F5602 {02..05} {1 on | 2 off}``
* ``570F5781`` reply byte 5: the touch buttons also switch the backlight; ``570F5602 06``
* ``570F5706`` / ``570F5609 {v}``: panel brightness, 1-100 on the app's slider;
  the app reads it only while auto brightness is off
* ``570F5709`` / ``570F560C``: what the screen shows: ``00 00`` its own reading,
  ``00 01 {12 h} {style}`` the clock, else another meter (type + MAC, left to the app)
* ``570F570C`` / ``570F560E {0|1}``: rounded values (Bluetooth firmware 10 and
  Wi-Fi firmware 9 on)
"""

from __future__ import annotations

from typing import Any

from ...core.advertisement import device
from ...core.const import Model
from ...core.errors import OperationError
from .hub_base import SET_LIGHT, SensorHub, parse_encrypted_flag, parse_hub_climate

# light level 1-21 -> lux (SwitchBot after-sales chart)
LUX = {1: 0, 2: 10, 3: 20, 4: 30, 5: 40, 6: 50, 7: 60, 8: 70, 9: 80, 10: 90, 11: 105,
       12: 205, 13: 317, 14: 416, 15: 510, 16: 610, 17: 707, 18: 801, 19: 897, 20: 1023,
       21: 1091}

# 570F5602 option byte of each on / off light setting
LIGHT_OPTIONS = {"reading_backlight": 2, "button_backlight": 3, "auto_brightness": 4,
                 "alarm_sound": 5, "button_backlight_control": 6}
SCREEN_SOURCES = ("own_reading", "clock", "other_meter")
PANEL_BRIGHTNESS_RANGE = (1, 100)

READ_PANEL_BRIGHTNESS = "570f5706"
READ_SCREEN_SOURCE = "570f5709"
READ_ROUNDING = "570f570c"
SET_PANEL_BRIGHTNESS = "570f5609"
SET_SCREEN_SOURCE = "570f560c"
SET_ROUNDING = "570f560e"


def parse_hub2(service: bytes | None, mfr: bytes | None) -> dict[str, Any]:
    if not (data := parse_hub_climate(mfr)):
        return {}
    level = mfr[12] & 0x1F
    return data | {"lightLevel": level, "illuminance": LUX.get(level, 0)} \
        | parse_encrypted_flag(service)


def parse_screen_source(r: bytes) -> dict[str, Any]:
    if r[1:3] == b"\x00\x00":
        return {"screen_source": "own_reading"}
    if r[1:3] == b"\x00\x01" and len(r) >= 5:
        return {"screen_source": "clock", "clock_12h": r[3], "clock_style": r[4]}
    return {"screen_source": "other_meter"}


@device("Hub 2", "v", "V")
class Hub2(SensorHub):
    model = Model.HUB2
    parse = staticmethod(parse_hub2)

    @staticmethod
    def parse_status(r: bytes) -> dict[str, Any]:
        return SensorHub.parse_status(r) | {"button_backlight_control": r[5] == 1}

    @staticmethod
    def parse_lights(r: bytes) -> dict[str, Any]:
        return SensorHub.parse_lights(r) | {
            key: r[option] == 1 for key, option in LIGHT_OPTIONS.items() if option <= 5
        }

    async def read_settings(self) -> dict[str, Any]:
        settings = await super().read_settings()
        extra: dict[str, Any] = {}
        if self.data.get("auto_brightness") is False and (
                r := await self.try_read(READ_PANEL_BRIGHTNESS, "reading the panel brightness", 2)):
            extra["panel_brightness"] = r[1]
        if r := await self.try_read(READ_SCREEN_SOURCE, "reading the screen source", 3):
            extra |= parse_screen_source(r)
        if r := await self.try_read(READ_ROUNDING, "reading rounded values", 2):
            extra["rounded_values"] = r[1] == 1
        self.merge(extra)
        return settings | extra

    async def set_light_option(self, key: str, enabled: bool) -> None:
        """One of the on / off light settings (LIGHT_OPTIONS)."""
        await self.command(f"{SET_LIGHT}{LIGHT_OPTIONS[key]:02x}{1 if enabled else 2:02x}",
                           f"setting {key}")
        self.merge({key: enabled})

    async def set_panel_brightness(self, value: int) -> None:
        lo, hi = PANEL_BRIGHTNESS_RANGE
        if not lo <= value <= hi:
            raise ValueError(f"panel brightness {value} not in {lo}-{hi}")
        await self.command(f"{SET_PANEL_BRIGHTNESS}{value:02x}", "setting the panel brightness")
        self.merge({"panel_brightness": value})

    async def set_screen_source(self, source: str) -> None:
        """Own reading or the clock (12 h flag and style kept from the last read)."""
        if source == "own_reading":
            payload = "0000"
        elif source == "clock":
            payload = f"0001{self.data.get('clock_12h', 0):02x}{self.data.get('clock_style', 0):02x}"
        else:
            raise OperationError(f"{self.name}: another meter's reading is chosen in the"
                                 " SwitchBot app", key="screen_source_in_app")
        await self.command(f"{SET_SCREEN_SOURCE}{payload}", "setting the screen source")
        self.merge({"screen_source": source})

    async def set_rounded_values(self, enabled: bool) -> None:
        await self.command(f"{SET_ROUNDING}{int(enabled):02x}", "setting rounded values")
        self.merge({"rounded_values": enabled})
