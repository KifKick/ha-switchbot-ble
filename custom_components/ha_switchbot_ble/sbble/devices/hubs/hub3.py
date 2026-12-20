"""Hub 3: temperature, humidity, light level 1-10, alerts (hub_base) and motion.

Manufacturer data (17+ bytes): 6 sequence number, 12-15 as hub_base, 16 bit 7 motion.
"""

from __future__ import annotations

from typing import Any

from ...core.advertisement import device
from ...core.const import Model
from ...core.device import Device
from .hub_base import parse_hub_climate

# light level 1-10 -> lux (SwitchBot after-sales chart)
LUX = {1: 0, 2: 50, 3: 90, 4: 205, 5: 317, 6: 510, 7: 610, 8: 707, 9: 801, 10: 1023}


def parse_hub3(service: bytes | None, mfr: bytes | None) -> dict[str, Any]:
    if mfr is None or len(mfr) < 17:
        return {}
    # the app caps the 5-bit level at 10
    level = min(mfr[12] & 0x1F, 10)
    return parse_hub_climate(mfr) | {
        "sequence_number": mfr[6],
        "lightLevel": level,
        "illuminance": LUX.get(level, 0),
        # The SwitchBot app 10.12 reads nothing past byte 15 (?); kept until a
        # real Hub 3 shows whether this bit is motion.
        "motion_detected": bool(mfr[16] & 0x80),
    }


@device("Hub 3", b"\x00\x10\xb9@", b"\x01\x10\xb9@")
class Hub3(Device):
    model = Model.HUB3
    parse = staticmethod(parse_hub3)
